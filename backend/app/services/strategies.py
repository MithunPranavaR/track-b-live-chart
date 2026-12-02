"""Strategy logic definitions: India ORB + PDH/PDL and Trend Pullback."""
from __future__ import annotations

import inspect
import math
from bisect import bisect_right
from datetime import date, datetime, time, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


class Signal:
    def __init__(
        self,
        candle_index: int,
        candle_time: int,
        symbol: str,
        direction: Literal["LONG", "SHORT"],
        entry_price: float,
        stop_loss: float,
        target: float,
        reason: str,
        session_date: date,
        orb_high: float = 0.0,
        orb_low: float = 0.0,
        breakout_buffer: float = 1.0,
        entry_extension: float = 0.0,
        atr_value: float = 0.0,
        stop_loss_mode: str = "structure",
        setup_candle_time: int | None = None,
        setup_confirmed_time: int | None = None,
        setup_timeframe: str | None = None,
        confirmation_timeframe: str | None = None,
        diagnostics: dict[str, Any] | None = None,
    ):
        self.candle_index = candle_index
        self.candle_time = candle_time
        self.symbol = symbol
        self.direction = direction
        self.entry_price = entry_price
        self.stop_loss = stop_loss
        self.target = target
        self.reason = reason
        self.session_date = session_date
        self.orb_high = orb_high
        self.orb_low = orb_low
        self.breakout_buffer = breakout_buffer
        self.entry_extension = entry_extension
        self.atr_value = atr_value
        self.stop_loss_mode = stop_loss_mode
        self.setup_candle_time = setup_candle_time
        self.setup_confirmed_time = setup_confirmed_time
        self.setup_timeframe = setup_timeframe
        self.confirmation_timeframe = confirmation_timeframe
        self.diagnostics = diagnostics


class SkippedSetup:
    def __init__(
        self,
        candle_index: int,
        candle_time: int,
        symbol: str,
        direction: Literal["LONG", "SHORT"],
        price: float,
        stop_loss: float,
        stop_distance: float,
        reason: str,
        details: str,
        session_date: date,
    ):
        self.candle_index = candle_index
        self.candle_time = candle_time
        self.symbol = symbol
        self.direction = direction
        self.price = price
        self.stop_loss = stop_loss
        self.stop_distance = stop_distance
        self.reason = reason
        self.details = details
        self.session_date = session_date


def calculate_atr(candles: list[dict[str, Any]], period: int = 14) -> list[float]:
    """Calculate Average True Range (ATR) across chronological candles."""
    if not candles:
        return []
    trs: list[float] = []
    for i, c in enumerate(candles):
        h = c["high"]
        l = c["low"]
        if i == 0:
            trs.append(h - l)
        else:
            prev_c = candles[i - 1]["close"]
            tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
            trs.append(tr)

    atrs: list[float] = []
    curr = trs[0]
    for i, tr in enumerate(trs):
        if i < period:
            curr = sum(trs[: i + 1]) / (i + 1)
        else:
            curr = (curr * (period - 1) + tr) / period
        atrs.append(round(curr, 2))
    return atrs


class BaseStrategy:
    def __init__(self, name: str, parameters: dict[str, Any]):
        self.name = name
        self.parameters = parameters
        self.skipped_setups: list[SkippedSetup] = []

    def generate_signals(
        self,
        candles: list[dict[str, Any]],
        symbol: str,
        previous_session_candles: list[dict[str, Any]] | None = None,
        range_candles: list[dict[str, Any]] | None = None,
    ) -> list[Signal]:
        raise NotImplementedError


class OrbVersion1Strategy(BaseStrategy):
    """Systematic Opening Range Breakout Strategy: ORB-version1.

    Opening Range Breakout (ORB): Complete Systematic-Trading Field Guide Implementation
    for Indian Markets (Index Futures and Individual Stocks):

    1. Mathematical Range Definition:
       - Regular session start: t0 = 09:15 IST.
       - Range duration: Delta (e.g. 15 min, 5 min, 30 min).
       - Half-open time interval: [t0, t0 + Delta), strictly excluding the bar starting at t0 + Delta.
       - Opening Range High (ORH) = max_{t in [t0, t0 + Delta)} H_t
       - Opening Range Low  (ORL) = min_{t in [t0, t0 + Delta)} L_t
       - Range width W = ORH - ORL
       - Range midpoint M = (ORH + ORL) / 2.0
       - Freeze levels permanently for session at t0 + Delta (e.g., 09:30 IST).

    2. Breakout Triggers & Buffer B:
       - Long Breakout Trigger: P_t > ORH + B
       - Short Breakdown Trigger: P_t < ORL - B
       - Buffer B: Predefined points (e.g. 1.0 pt) to filter noise.

    3. Confirmation Methods:
       - 'candle_close': Completed candle close outside range (avoids wick-only traps).
       - 'intrabar': Triggers when bar high/low breaches buffer trigger.

    4. Stop-Loss Selection:
       - 'or_opposite': Structural opposite-side stop (ORL for Long, ORH for Short).
       - 'or_midpoint': Opening range midpoint M.
       - 'breakout_candle': Breakout candle low for Long, breakout candle high for Short.
       - 'atr' / 'fixed_points': Dynamic volatility or fixed point distance.

    5. Targets & R-Multiple Framework:
       - Initial Risk R = |Entry - StopLoss|
       - Target = Entry +/- (R * risk_reward_ratio)
       - Evaluated under 1.5R, 2.0R, 3.0R setups.

    6. Execution & Risk Discipline:
       - Trade limit: Default 1 trade per session (isolates initial momentum from re-entry noise).
       - Session window: Scan only within permitted entry window (09:30 - 11:30 IST).
       - Mandatory intraday square-off at 15:15 IST.
       - Directional Asymmetry: Supports 'both', 'long_only', and 'short_only'.
       - Collision protection: Skips ambiguous bars touching both boundaries simultaneously.
    """

    def __init__(self, parameters: dict[str, Any] | None = None):
        params = {
            "orb_window_minutes": 15,
            "risk_reward_ratio": 2.0,
            "breakout_buffer_points": 1.0,
            "stop_loss_type": "structure",
            "stop_loss_mode": "structure",
            "stop_loss_points": 35.0,
            "max_stop_distance_points": 0.0,
            "min_stop_distance_points": 10.0,
            "max_stop_atr_mult": None,
            "atr_period": 14,
            "atr_multiplier": 1.5,
            "structural_stop_buffer": 2.0,
            "entry_mode": "breakout_confirmation",
            "retest_tolerance_points": 5.0,
            "retest_window_bars": 3,
            "max_entry_extension_points": 50.0,
            "max_entry_extension_atr_mult": None,
            "check_opposing_pdh_pdl_room": False,
            "entry_confirmation": "candle_close",
            "permitted_entry_start": "09:30",
            "permitted_entry_end": "11:30",
            "intraday_squareoff_time": "15:15",
            "max_trades_per_day": 1,
            "max_daily_loss": 15000.0,
            "direction": "both",
            "pdh_pdl_filter": False,
            "pdh_pdl_buffer_pct": 0.05,
            "range_filter_enabled": False,
            "min_range_points": 10.0,
            "max_range_points": 300.0,
        }
        if parameters:
            params.update(parameters)
        super().__init__("ORB-version1", params)

    def generate_signals(
        self,
        candles: list[dict[str, Any]],
        symbol: str,
        previous_session_candles: list[dict[str, Any]] | None = None,
        range_candles: list[dict[str, Any]] | None = None,
    ) -> list[Signal]:
        self.skipped_setups = []
        self.raw_breakout_candidates_count = 0
        if not candles:
            return []

        # Parameters parsing
        orb_window_minutes = int(self.parameters.get("orb_window_minutes", 15))
        rr_ratio = float(self.parameters.get("risk_reward_ratio", 2.0))
        buffer_pts = float(self.parameters.get("breakout_buffer_points", 1.0))
        sl_mode = str(self.parameters.get("stop_loss_mode") or self.parameters.get("stop_loss_type") or "structure")
        sl_points = float(self.parameters.get("stop_loss_points", 35.0))
        entry_conf = str(self.parameters.get("entry_confirmation", "candle_close"))
        direction_pref = str(self.parameters.get("direction", "both")).lower()
        max_daily_trades = int(self.parameters.get("max_trades_per_day", 1))

        # Constraints and volatility parameters
        max_stop = float(self.parameters.get("max_stop_distance_points", 75.0))
        min_stop = float(self.parameters.get("min_stop_distance_points", 10.0))
        max_stop_atr_mult = float(self.parameters["max_stop_atr_mult"]) if self.parameters.get("max_stop_atr_mult") is not None else None
        structural_buffer = float(self.parameters.get("structural_stop_buffer", 2.0))
        atr_period = int(self.parameters.get("atr_period", 14))
        atr_multiplier = float(self.parameters.get("atr_multiplier", 1.5))
        entry_mode = str(self.parameters.get("entry_mode", "breakout_confirmation"))
        retest_tolerance = float(self.parameters.get("retest_tolerance_points", 5.0))
        retest_window = int(self.parameters.get("retest_window_bars", 3))
        max_extension = float(self.parameters.get("max_entry_extension_points", 50.0))
        max_extension_atr_mult = float(self.parameters["max_entry_extension_atr_mult"]) if self.parameters.get("max_entry_extension_atr_mult") is not None else None
        check_opposing_room = bool(self.parameters.get("check_opposing_pdh_pdl_room", True))

        pdh_filter = bool(self.parameters.get("pdh_pdl_filter", False))
        pdh_buffer_pct = float(self.parameters.get("pdh_pdl_buffer_pct", 0.05)) / 100.0
        range_filter = bool(self.parameters.get("range_filter_enabled", False))
        min_range_pts = float(self.parameters.get("min_range_points", 10.0))
        max_range_pts = float(self.parameters.get("max_range_points", 300.0))

        # Compute range freeze time using session start 09:15 IST
        open_minutes_total = 9 * 60 + 15 + orb_window_minutes
        range_freeze_time = time(open_minutes_total // 60, open_minutes_total % 60)

        # Parse permitted entry window
        start_parts = [int(p) for p in str(self.parameters.get("permitted_entry_start", "09:30")).split(":")]
        end_parts = [int(p) for p in str(self.parameters.get("permitted_entry_end", "11:30")).split(":")]
        entry_start_time = max(range_freeze_time, time(start_parts[0], start_parts[1]))
        entry_end_time = time(end_parts[0], end_parts[1])

        # Precalculate ATR across all input candles
        atrs = calculate_atr(candles, period=atr_period)

        # Group candles by session date
        by_date: dict[date, list[tuple[int, dict[str, Any]]]] = {}
        for idx, c in enumerate(candles):
            dt = datetime.fromtimestamp(c["time"], tz=ZoneInfo("UTC")).astimezone(IST)
            by_date.setdefault(dt.date(), []).append((idx, c))

        range_by_date: dict[date, list[dict[str, Any]]] = {}
        if range_candles:
            for rc in range_candles:
                rc_dt = datetime.fromtimestamp(rc["time"], tz=ZoneInfo("UTC")).astimezone(IST)
                range_by_date.setdefault(rc_dt.date(), []).append(rc)

        sorted_dates = sorted(by_date.keys())
        signals: list[Signal] = []

        for session_idx, session_date in enumerate(sorted_dates):
            day_candles = by_date[session_date]

            # Dynamically compute Previous Day High (PDH) and Low (PDL) for each session
            if session_idx > 0:
                prev_date = sorted_dates[session_idx - 1]
                prev_candles = [c for _, c in by_date[prev_date]]
                pdh = max(c["high"] for c in prev_candles)
                pdl = min(c["low"] for c in prev_candles)
            elif previous_session_candles:
                pdh = max(c["high"] for c in previous_session_candles)
                pdl = min(c["low"] for c in previous_session_candles)
            else:
                pdh = None
                pdl = None

            # Timeframe Lookahead Safeguard: When candle interval exceeds opening range duration,
            # require sub-15m/15m range_candles to derive [09:15, range_freeze_time) without look-ahead bias.
            step_minutes = orb_window_minutes
            if len(day_candles) >= 2:
                step_minutes = max(1, int(round((day_candles[1][1]["time"] - day_candles[0][1]["time"]) / 60)))

            if step_minutes > orb_window_minutes:
                session_range_source = range_by_date.get(session_date)
                if not session_range_source:
                    self.skipped_setups.append(
                        SkippedSetup(
                            day_candles[0][0],
                            day_candles[0][1]["time"],
                            symbol,
                            "LONG",
                            day_candles[0][1]["open"],
                            0.0,
                            0.0,
                            "TIMEFRAME_EXCEEDS_ORB_WINDOW",
                            f"Candle interval ({step_minutes}m) exceeds configured ORB window ({orb_window_minutes}m). Deriving 15m range from {step_minutes}m candles causes look-ahead bias.",
                            session_date,
                        )
                    )
                    continue
            else:
                session_range_source = [c for _, c in day_candles]

            # 1. Opening Range: Half-open interval [09:15, range_freeze_time)
            or_candles = [
                c for c in session_range_source
                if time(9, 15) <= datetime.fromtimestamp(c["time"], tz=ZoneInfo("UTC")).astimezone(IST).time() < range_freeze_time
            ]
            if not or_candles:
                self.skipped_setups.append(
                    SkippedSetup(
                        day_candles[0][0],
                        day_candles[0][1]["time"],
                        symbol,
                        "LONG",
                        day_candles[0][1]["open"],
                        0.0,
                        0.0,
                        "MISSING_OPENING_RANGE_DATA",
                        f"Opening range candles between 09:15 and {range_freeze_time.strftime('%H:%M')} are missing for session {session_date}. Session skipped.",
                        session_date,
                    )
                )
                continue

            # Mathematical Opening Range Levels
            orh = max(c["high"] for c in or_candles)
            orl = min(c["low"] for c in or_candles)
            range_width = orh - orl
            or_mid = (orh + orl) / 2.0

            # Normalised Range Width Filter
            if range_filter:
                if not (min_range_pts <= range_width <= max_range_pts):
                    self.skipped_setups.append(
                        SkippedSetup(
                            day_candles[0][0],
                            day_candles[0][1]["time"],
                            symbol,
                            "LONG",
                            or_mid,
                            0.0,
                            0.0,
                            "RANGE_WIDTH_OUT_OF_BOUNDS",
                            f"Opening range width {range_width:.2f} pts is outside limits [{min_range_pts:.2f}, {max_range_pts:.2f}]",
                            session_date,
                        )
                    )
                    continue

            upper_trigger = orh + buffer_pts
            lower_trigger = orl - buffer_pts

            trades_today = 0
            state = "WAITING_FOR_BREAKOUT"
            retest_dir: str | None = None
            breakout_bar_idx: int = 0
            pending_stop_loss: float = 0.0
            pending_risk: float = 0.0
            pending_ext: float = 0.0

            for idx, candle in day_candles:
                dt = datetime.fromtimestamp(candle["time"], tz=ZoneInfo("UTC")).astimezone(IST)
                c_time = dt.time()

                if step_minutes > orb_window_minutes:
                    c_close_dt = datetime.fromtimestamp(
                        candle["time"] + (step_minutes * 60), tz=ZoneInfo("UTC")
                    ).astimezone(IST)
                    c_close_time = c_close_dt.time()
                    if c_close_time > entry_end_time:
                        state = "SESSION_COMPLETE"
                        break
                    if trades_today >= max_daily_trades:
                        state = "SESSION_COMPLETE"
                        break
                    if c_close_time <= range_freeze_time or c_close_time < entry_start_time:
                        continue
                    effective_entry_conf = "candle_close" if c_time < range_freeze_time else entry_conf
                else:
                    if c_time > entry_end_time:
                        state = "SESSION_COMPLETE"
                        break
                    if trades_today >= max_daily_trades:
                        state = "SESSION_COMPLETE"
                        break
                    if c_time < entry_start_time:
                        continue
                    effective_entry_conf = entry_conf

                close = candle["close"]
                high = candle["high"]
                low = candle["low"]
                c_open = candle["open"]
                bar_atr = atrs[idx] if idx < len(atrs) else max(10.0, range_width * 0.5)

                # Collision Guard: Skip bars breaking both levels simultaneously
                if high > upper_trigger and low < lower_trigger:
                    continue

                # -------------------------------------------------------------
                # STATE: WAITING_FOR_BREAKOUT
                # -------------------------------------------------------------
                if state == "WAITING_FOR_BREAKOUT":
                    is_long = (close > upper_trigger) if effective_entry_conf == "candle_close" else (high > upper_trigger)
                    if is_long and direction_pref in ("both", "long_only"):
                        self.raw_breakout_candidates_count += 1
                        ext = close - orh
                        if max_extension > 0 and ext > max_extension:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "LONG",
                                    close,
                                    0.0,
                                    0.0,
                                    "OVEREXTENDED_BREAKOUT",
                                    f"Breakout close {close:.2f} is {ext:.2f} pts above ORH, exceeds limit {max_extension:.2f} pts.",
                                    session_date,
                                )
                            )
                            continue

                        if max_extension_atr_mult and ext > (bar_atr * max_extension_atr_mult):
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "LONG",
                                    close,
                                    0.0,
                                    0.0,
                                    "OVEREXTENDED_BREAKOUT",
                                    f"Breakout close {close:.2f} is {ext:.2f} pts above ORH, exceeding {max_extension_atr_mult}x ATR ({bar_atr * max_extension_atr_mult:.2f} pts).",
                                    session_date,
                                )
                            )
                            continue

                        # Stop-loss calculation
                        if sl_mode in ("structure", "or_opposite"):
                            stop_loss = round(orl - structural_buffer, 2)
                        elif sl_mode == "atr":
                            stop_loss = round(close - (bar_atr * atr_multiplier), 2)
                        elif sl_mode == "hybrid":
                            stop_loss = round(orl - max(structural_buffer, bar_atr * 0.2), 2)
                        elif sl_mode == "or_midpoint":
                            stop_loss = round(or_mid, 2)
                        elif sl_mode == "breakout_candle":
                            stop_loss = round(low - structural_buffer, 2)
                        elif sl_mode == "fixed_points":
                            stop_loss = round(close - sl_points, 2)
                        else:
                            stop_loss = round(orl - structural_buffer, 2)

                        if stop_loss >= close:
                            stop_loss = round(close - max(5.0, range_width * 0.5), 2)

                        risk = round(close - stop_loss, 2)

                        # Filter: Max Stop Distance
                        if max_stop > 0 and risk > max_stop:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "LONG",
                                    close,
                                    stop_loss,
                                    risk,
                                    "STOP_DISTANCE_EXCEEDS_MAX",
                                    f"Stop distance {risk:.2f} pts exceeds configured limit of {max_stop:.2f} pts.",
                                    session_date,
                                )
                            )
                            continue

                        # Filter: Max Stop ATR multiple
                        if max_stop_atr_mult and risk > (bar_atr * max_stop_atr_mult):
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "LONG",
                                    close,
                                    stop_loss,
                                    risk,
                                    "STOP_DISTANCE_EXCEEDS_ATR_MULT",
                                    f"Stop distance {risk:.2f} pts exceeds {max_stop_atr_mult}x ATR ({bar_atr * max_stop_atr_mult:.2f} pts).",
                                    session_date,
                                )
                            )
                            continue

                        # Filter: Min Stop Distance
                        if min_stop > 0 and risk < min_stop:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "LONG",
                                    close,
                                    stop_loss,
                                    risk,
                                    "STOP_DISTANCE_BELOW_MIN",
                                    f"Stop distance {risk:.2f} pts is below minimum valid stop {min_stop:.2f} pts.",
                                    session_date,
                                )
                            )
                            continue

                        # Filter: Opposing resistance room (PDH)
                        if check_opposing_room and pdh is not None and close < pdh:
                            target_dist = risk * rr_ratio
                            room = pdh - close
                            if room < (target_dist * 0.6):
                                self.skipped_setups.append(
                                    SkippedSetup(
                                        idx,
                                        candle["time"],
                                        symbol,
                                        "LONG",
                                        close,
                                        stop_loss,
                                        risk,
                                        "INSUFFICIENT_ROOM_TO_PDH",
                                        f"Room to PDH ({room:.2f} pts) is less than 60% of target distance ({target_dist:.2f} pts).",
                                        session_date,
                                    )
                                )
                                continue

                        if entry_mode == "breakout_confirmation":
                            target = round(close + (risk * rr_ratio), 2)
                            signals.append(
                                Signal(
                                    candle_index=idx,
                                    candle_time=candle["time"],
                                    symbol=symbol,
                                    direction="LONG",
                                    entry_price=close,
                                    stop_loss=stop_loss,
                                    target=target,
                                    reason=f"ORB-version1 Long Breakout > {upper_trigger:.2f} (SL: {stop_loss:.2f}, R: {risk:.2f}pts)",
                                    session_date=session_date,
                                    orb_high=orh,
                                    orb_low=orl,
                                    breakout_buffer=buffer_pts,
                                    entry_extension=ext,
                                    atr_value=bar_atr,
                                    stop_loss_mode=sl_mode,
                                )
                            )
                            trades_today += 1
                            continue
                        elif entry_mode == "breakout_retest":
                            state = "WAITING_FOR_RETEST"
                            retest_dir = "LONG"
                            breakout_bar_idx = idx
                            pending_stop_loss = stop_loss
                            pending_risk = risk
                            pending_ext = ext
                            continue

                    # Short Breakdown Check
                    is_short = (close < lower_trigger) if effective_entry_conf == "candle_close" else (low < lower_trigger)
                    if is_short and direction_pref in ("both", "short_only"):
                        self.raw_breakout_candidates_count += 1
                        ext = orl - close
                        if max_extension > 0 and ext > max_extension:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "SHORT",
                                    close,
                                    0.0,
                                    0.0,
                                    "OVEREXTENDED_BREAKOUT",
                                    f"Breakdown close {close:.2f} is {ext:.2f} pts below ORL, exceeds limit {max_extension:.2f} pts.",
                                    session_date,
                                )
                            )
                            continue

                        if max_extension_atr_mult and ext > (bar_atr * max_extension_atr_mult):
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "SHORT",
                                    close,
                                    0.0,
                                    0.0,
                                    "OVEREXTENDED_BREAKOUT",
                                    f"Breakdown close {close:.2f} is {ext:.2f} pts below ORL, exceeding {max_extension_atr_mult}x ATR ({bar_atr * max_extension_atr_mult:.2f} pts).",
                                    session_date,
                                )
                            )
                            continue

                        if sl_mode in ("structure", "or_opposite"):
                            stop_loss = round(orh + structural_buffer, 2)
                        elif sl_mode == "atr":
                            stop_loss = round(close + (bar_atr * atr_multiplier), 2)
                        elif sl_mode == "hybrid":
                            stop_loss = round(orh + max(structural_buffer, bar_atr * 0.2), 2)
                        elif sl_mode == "or_midpoint":
                            stop_loss = round(or_mid, 2)
                        elif sl_mode == "breakout_candle":
                            stop_loss = round(high + structural_buffer, 2)
                        elif sl_mode == "fixed_points":
                            stop_loss = round(close + sl_points, 2)
                        else:
                            stop_loss = round(orh + structural_buffer, 2)

                        if stop_loss <= close:
                            stop_loss = round(close + max(5.0, range_width * 0.5), 2)

                        risk = round(stop_loss - close, 2)

                        if max_stop > 0 and risk > max_stop:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "SHORT",
                                    close,
                                    stop_loss,
                                    risk,
                                    "STOP_DISTANCE_EXCEEDS_MAX",
                                    f"Stop distance {risk:.2f} pts exceeds configured limit of {max_stop:.2f} pts.",
                                    session_date,
                                )
                            )
                            continue

                        if max_stop_atr_mult and risk > (bar_atr * max_stop_atr_mult):
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "SHORT",
                                    close,
                                    stop_loss,
                                    risk,
                                    "STOP_DISTANCE_EXCEEDS_ATR_MULT",
                                    f"Stop distance {risk:.2f} pts exceeds {max_stop_atr_mult}x ATR ({bar_atr * max_stop_atr_mult:.2f} pts).",
                                    session_date,
                                )
                            )
                            continue

                        if min_stop > 0 and risk < min_stop:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "SHORT",
                                    close,
                                    stop_loss,
                                    risk,
                                    "STOP_DISTANCE_BELOW_MIN",
                                    f"Stop distance {risk:.2f} pts is below minimum valid stop {min_stop:.2f} pts.",
                                    session_date,
                                )
                            )
                            continue

                        if check_opposing_room and pdl is not None and close > pdl:
                            target_dist = risk * rr_ratio
                            room = close - pdl
                            if room < (target_dist * 0.6):
                                self.skipped_setups.append(
                                    SkippedSetup(
                                        idx,
                                        candle["time"],
                                        symbol,
                                        "SHORT",
                                        close,
                                        stop_loss,
                                        risk,
                                        "INSUFFICIENT_ROOM_TO_PDL",
                                        f"Room to PDL ({room:.2f} pts) is less than 60% of target distance ({target_dist:.2f} pts).",
                                        session_date,
                                    )
                                )
                                continue

                        if entry_mode == "breakout_confirmation":
                            target = round(close - (risk * rr_ratio), 2)
                            signals.append(
                                Signal(
                                    candle_index=idx,
                                    candle_time=candle["time"],
                                    symbol=symbol,
                                    direction="SHORT",
                                    entry_price=close,
                                    stop_loss=stop_loss,
                                    target=target,
                                    reason=f"ORB-version1 Short Breakdown < {lower_trigger:.2f} (SL: {stop_loss:.2f}, R: {risk:.2f}pts)",
                                    session_date=session_date,
                                    orb_high=orh,
                                    orb_low=orl,
                                    breakout_buffer=buffer_pts,
                                    entry_extension=ext,
                                    atr_value=bar_atr,
                                    stop_loss_mode=sl_mode,
                                )
                            )
                            trades_today += 1
                            continue
                        elif entry_mode == "breakout_retest":
                            state = "WAITING_FOR_RETEST"
                            retest_dir = "SHORT"
                            breakout_bar_idx = idx
                            pending_stop_loss = stop_loss
                            pending_risk = risk
                            pending_ext = ext
                            continue

                # -------------------------------------------------------------
                # STATE: WAITING_FOR_RETEST
                # -------------------------------------------------------------
                elif state == "WAITING_FOR_RETEST":
                    if retest_dir == "LONG":
                        # If candle closes back inside ORB below ORH minus buffer, breakout failed
                        if close < (orh - buffer_pts):
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "LONG",
                                    close,
                                    0.0,
                                    0.0,
                                    "RETEST_INVALIDATED_INSIDE_ORB",
                                    "Price closed back inside Opening Range before retest confirmed.",
                                    session_date,
                                )
                            )
                            state = "WAITING_FOR_BREAKOUT"
                            continue

                        # Check if candle retested broken ORH
                        retest_hit = low <= (orh + retest_tolerance)
                        retest_confirmed = retest_hit and close > c_open and close > orh
                        if retest_confirmed:
                            target = round(close + (pending_risk * rr_ratio), 2)
                            signals.append(
                                Signal(
                                    candle_index=idx,
                                    candle_time=candle["time"],
                                    symbol=symbol,
                                    direction="LONG",
                                    entry_price=close,
                                    stop_loss=pending_stop_loss,
                                    target=target,
                                    reason=f"ORB-version1 Long Retest Confirmed at {orh:.2f} (SL: {pending_stop_loss:.2f})",
                                    session_date=session_date,
                                    orb_high=orh,
                                    orb_low=orl,
                                    breakout_buffer=buffer_pts,
                                    entry_extension=pending_ext,
                                    atr_value=bar_atr,
                                    stop_loss_mode=sl_mode,
                                )
                            )
                            trades_today += 1
                            state = "WAITING_FOR_BREAKOUT"
                            continue
                        elif (idx - breakout_bar_idx) > retest_window:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "LONG",
                                    close,
                                    0.0,
                                    0.0,
                                    "RETEST_WINDOW_EXPIRED",
                                    f"Retest did not confirm within {retest_window} bars.",
                                    session_date,
                                )
                            )
                            state = "WAITING_FOR_BREAKOUT"
                            continue

                    elif retest_dir == "SHORT":
                        if close > (orl + buffer_pts):
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "SHORT",
                                    close,
                                    0.0,
                                    0.0,
                                    "RETEST_INVALIDATED_INSIDE_ORB",
                                    "Price closed back inside Opening Range before retest confirmed.",
                                    session_date,
                                )
                            )
                            state = "WAITING_FOR_BREAKOUT"
                            continue

                        retest_hit = high >= (orl - retest_tolerance)
                        retest_confirmed = retest_hit and close < c_open and close < orl
                        if retest_confirmed:
                            target = round(close - (pending_risk * rr_ratio), 2)
                            signals.append(
                                Signal(
                                    candle_index=idx,
                                    candle_time=candle["time"],
                                    symbol=symbol,
                                    direction="SHORT",
                                    entry_price=close,
                                    stop_loss=pending_stop_loss,
                                    target=target,
                                    reason=f"ORB-version1 Short Retest Confirmed at {orl:.2f} (SL: {pending_stop_loss:.2f})",
                                    session_date=session_date,
                                    orb_high=orh,
                                    orb_low=orl,
                                    breakout_buffer=buffer_pts,
                                    entry_extension=pending_ext,
                                    atr_value=bar_atr,
                                    stop_loss_mode=sl_mode,
                                )
                            )
                            trades_today += 1
                            state = "WAITING_FOR_BREAKOUT"
                            continue
                        elif (idx - breakout_bar_idx) > retest_window:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    idx,
                                    candle["time"],
                                    symbol,
                                    "SHORT",
                                    close,
                                    0.0,
                                    0.0,
                                    "RETEST_WINDOW_EXPIRED",
                                    f"Retest did not confirm within {retest_window} bars.",
                                    session_date,
                                )
                            )
                            state = "WAITING_FOR_BREAKOUT"
                            continue

        return signals

TF_MINUTES: dict[str, int] = {
    "1m": 1,
    "3m": 3,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "1d": 375,
}


VALID_SETUP_TIMEFRAMES: list[str] = ["3m", "5m", "15m", "30m", "1h"]

DEFAULT_CONFIRMATION_MAPPING: dict[str, str] = {
    "3m": "1m",
    "5m": "3m",
    "15m": "5m",
    "30m": "15m",
    "1h": "15m",
}


class OrbVersion2Strategy(BaseStrategy):
    """Systematic Multi-Timeframe Opening Range Breakout Strategy: ORB-version2.

    Conforms to the multi-timeframe quantitative field guide:
    1. Opening Range: Calculated from 1-minute (or sub-period) source candles
       in the half-open interval [09:15, 09:30) IST.
       ORH = max(high), ORL = min(low). Frozen permanently at 09:30 IST.
    2. Higher-Timeframe (HTF) Setup: Dynamically evaluated on completed setup candles
       of the user-selected timeframe (3m, 5m, 15m, 30m, 1h).
       A setup triggers when a completed HTF candle closes beyond ORH + buffer (Long)
       or ORL - buffer (Short). The setup becomes active at the EXACT close timestamp of the HTF bar.
    3. Lower-Timeframe (LTF) Confirmation & Entry: Evaluated on completed confirmation candles (1m, 3m, 5m, 15m).
       Only LTF candles that close strictly after the HTF setup confirmation time are evaluated.
       - Mode 'breakout_confirmation':
         * Long: Completed bullish candle (close > open) closing above upper breakout boundary.
         * Short: Completed bearish candle (close < open) closing below lower breakdown boundary.
       - Mode 'retest_confirmation': Price pulls back within retest_tolerance_points of ORH/ORL,
         then closes back outward within retest_window_bars.
    4. Execution:
       Entry at next bar's open with directional slippage.
       Stop-loss anchored structurally to opposite opening range boundary (or configured sl_mode).
       Target re-anchored to actual fill price: Fill +- (RR * Risk Distance).
    5. Invariants:
       - Entry timeframe must be strictly lower than setup timeframe.
       - 1 trade per session default.
       - Mandatory entry cutoff (11:30) and intraday square-off (15:15).
       - Zero look-ahead bias: HTF OHLC values never inspected before bar close.
    """

    def __init__(self, parameters: dict[str, Any] | None = None):
        params = {
            "orb_window_minutes": 15,
            "range_source_timeframe": "1m",
            "setup_timeframe": "15m",
            "entry_timeframe": "5m",
            "setup_confirmation": "candle_close",
            "entry_confirmation": "candle_close",
            "entry_mode": "breakout_confirmation",
            "retest_tolerance_points": 5.0,
            "retest_window_bars": 6,
            "breakout_buffer_points": 1.0,
            "direction": "both",
            "max_trades_per_day": 1,
            "stop_loss_mode": "or_opposite",
            "structural_stop_buffer": 2.0,
            "risk_reward_ratio": 2.0,
            "permitted_entry_start": "09:30",
            "permitted_entry_end": "11:30",
            "intraday_squareoff_time": "15:15",
            "pdh_pdl_filter": False,
            "check_opposing_pdh_pdl_room": False,
            "range_filter_enabled": False,
            "max_entry_extension_points": 0.0,
            "max_entry_extension_atr_mult": None,
        }
        if parameters:
            params.update(parameters)

        setup_tf = str(params.get("setup_timeframe", "15m")).lower()
        if setup_tf == "1m":
            raise ValueError("Setup timeframe '1m' is not supported — no lower timeframe available.")
        if setup_tf == "1d":
            raise ValueError("Setup timeframe '1d' is not supported in intraday ORB mode.")
        if setup_tf not in VALID_SETUP_TIMEFRAMES:
            raise ValueError(f"Invalid setup_timeframe '{setup_tf}'. Supported setup timeframes: {VALID_SETUP_TIMEFRAMES}")

        entry_tf = params.get("entry_timeframe")
        if not entry_tf:
            entry_tf = DEFAULT_CONFIRMATION_MAPPING.get(setup_tf, "5m")
            params["entry_timeframe"] = entry_tf
        else:
            entry_tf = str(entry_tf).lower()

        setup_min = TF_MINUTES.get(setup_tf, 15)
        entry_min = TF_MINUTES.get(entry_tf, 5)
        if entry_min >= setup_min:
            raise ValueError(
                f"Invalid timeframe combination: confirmation/entry timeframe '{entry_tf}' ({entry_min}m) "
                f"must be strictly lower than setup timeframe '{setup_tf}' ({setup_min}m)."
            )

        super().__init__("ORB-version2", params)
        self.raw_htf_setups_count: int = 0
        self.raw_breakout_candidates_count: int = 0

    def _build_opening_range(self, range_candles: list[dict[str, Any]]) -> dict[str, float] | None:
        """Derive ORH and ORL from source candles in [09:15, 09:30) IST."""
        orb_window_minutes = int(self.parameters.get("orb_window_minutes", 15))
        open_minutes_total = 9 * 60 + 15 + orb_window_minutes
        range_freeze_time = time(open_minutes_total // 60, open_minutes_total % 60)
        or_candles = [
            c for c in range_candles
            if time(9, 15) <= datetime.fromtimestamp(c["time"], tz=ZoneInfo("UTC")).astimezone(IST).time() < range_freeze_time
        ]
        if not or_candles:
            return None
        return {
            "orh": max(c["high"] for c in or_candles),
            "orl": min(c["low"] for c in or_candles),
        }

    def generate_multi_timeframe_signals(
        self,
        setup_candles: list[dict[str, Any]],
        entry_candles: list[dict[str, Any]],
        range_candles: list[dict[str, Any]] | None = None,
        symbol: str = "NIFTY 50",
    ) -> list[Signal]:
        """Direct multi-timeframe signal generation with pre-loaded separate candle streams."""
        return self.generate_signals(
            candles=entry_candles,
            symbol=symbol,
            setup_candles=setup_candles,
            range_candles=range_candles,
        )

    def generate_signals(
        self,
        candles: list[dict[str, Any]],
        symbol: str,
        previous_session_candles: list[dict[str, Any]] | None = None,
        setup_candles: list[dict[str, Any]] | None = None,
        range_candles: list[dict[str, Any]] | None = None,
    ) -> list[Signal]:
        self.skipped_setups = []
        self.raw_htf_setups_count = 0
        self.raw_breakout_candidates_count = 0
        if not candles:
            return []

        # Timeframe parameters
        setup_tf = str(self.parameters.get("setup_timeframe", "15m")).lower()
        entry_tf = str(self.parameters.get("entry_timeframe", "5m")).lower()
        setup_min = TF_MINUTES.get(setup_tf, 15)
        entry_min = TF_MINUTES.get(entry_tf, 5)

        if setup_tf == "1m":
            raise ValueError("Setup timeframe '1m' is not supported — no lower timeframe available.")
        if setup_tf == "1d":
            raise ValueError("Setup timeframe '1d' is not supported in intraday ORB mode.")
        if entry_min >= setup_min:
            raise ValueError(
                f"Invalid timeframe combination: confirmation/entry timeframe '{entry_tf}' ({entry_min}m) "
                f"must be strictly lower than setup_timeframe '{setup_tf}' ({setup_min}m)."
            )

        orb_window_minutes = int(self.parameters.get("orb_window_minutes", 15))
        buffer_pts = float(self.parameters.get("breakout_buffer_points", 1.0))
        rr_ratio = float(self.parameters.get("risk_reward_ratio", 2.0))
        sl_mode = str(self.parameters.get("stop_loss_mode", "or_opposite"))
        structural_buffer = float(self.parameters.get("structural_stop_buffer", 2.0))
        direction_pref = str(self.parameters.get("direction", "both")).lower()
        max_daily_trades = int(self.parameters.get("max_trades_per_day", 1))
        entry_mode = str(self.parameters.get("entry_mode", "breakout_confirmation"))
        retest_tolerance = float(self.parameters.get("retest_tolerance_points", 5.0))
        retest_window_bars = int(self.parameters.get("retest_window_bars", 6))
        max_extension = float(self.parameters.get("max_entry_extension_points", 0.0))

        # Time cutoffs
        open_minutes_total = 9 * 60 + 15 + orb_window_minutes
        range_freeze_time = time(open_minutes_total // 60, open_minutes_total % 60)
        end_parts = [int(p) for p in str(self.parameters.get("permitted_entry_end", "11:30")).split(":")]
        entry_end_time = time(end_parts[0], end_parts[1])

        # Group entry candles by date
        by_date: dict[date, list[tuple[int, dict[str, Any]]]] = {}
        for idx, c in enumerate(candles):
            dt = datetime.fromtimestamp(c["time"], tz=ZoneInfo("UTC")).astimezone(IST)
            by_date.setdefault(dt.date(), []).append((idx, c))

        # Group setup_candles by date if provided
        setup_by_date: dict[date, list[dict[str, Any]]] = {}
        if setup_candles:
            for sc in setup_candles:
                sc_dt = datetime.fromtimestamp(sc["time"], tz=ZoneInfo("UTC")).astimezone(IST)
                setup_by_date.setdefault(sc_dt.date(), []).append(sc)

        # Group range_candles by date if provided
        range_by_date: dict[date, list[dict[str, Any]]] = {}
        if range_candles:
            for rc in range_candles:
                rc_dt = datetime.fromtimestamp(rc["time"], tz=ZoneInfo("UTC")).astimezone(IST)
                range_by_date.setdefault(rc_dt.date(), []).append(rc)

        sorted_dates = sorted(by_date.keys())
        signals: list[Signal] = []

        for session_idx, session_date in enumerate(sorted_dates):
            day_candles = by_date[session_date]
            if not day_candles:
                continue

            # Detect input candle interval
            base_step_min = 1
            if len(day_candles) >= 2:
                step_sec = day_candles[1][1]["time"] - day_candles[0][1]["time"]
                base_step_min = max(1, int(round(step_sec / 60)))

            # 1. Opening Range: Derived from range_candles, or day_candles (if <= orb_window_minutes)
            session_range_candles = range_by_date.get(session_date) or [c for _, c in day_candles]
            if not range_by_date.get(session_date) and base_step_min > orb_window_minutes:
                self.skipped_setups.append(
                    SkippedSetup(
                        day_candles[0][0],
                        day_candles[0][1]["time"],
                        symbol,
                        "LONG",
                        day_candles[0][1]["open"],
                        0.0,
                        0.0,
                        "TIMEFRAME_EXCEEDS_ORB_WINDOW",
                        f"Candle interval ({base_step_min}m) exceeds opening range window ({orb_window_minutes}m). Cannot derive 15m range without look-ahead bias.",
                        session_date,
                    )
                )
                continue

            range_info = self._build_opening_range(session_range_candles)
            if not range_info:
                self.skipped_setups.append(
                    SkippedSetup(
                        day_candles[0][0],
                        day_candles[0][1]["time"],
                        symbol,
                        "LONG",
                        day_candles[0][1]["open"],
                        0.0,
                        0.0,
                        "MISSING_OPENING_RANGE_DATA",
                        f"Opening range candles between 09:15 and {range_freeze_time.strftime('%H:%M')} are missing for session {session_date}. Session skipped.",
                        session_date,
                    )
                )
                continue

            orh = range_info["orh"]
            orl = range_info["orl"]
            upper_trigger = orh + buffer_pts
            lower_trigger = orl - buffer_pts

            # 2. Build Higher-Timeframe Setup Candles
            htf_candles: list[dict[str, Any]] = []
            if session_date in setup_by_date:
                # Use provided completed setup candles for this session.
                # A setup bar is causally eligible once its close timestamp is strictly after range_freeze_time
                # (e.g. 15m 09:15-09:30 closes at 09:30 -> skipped; 30m 09:15-09:45 closes at 09:45 -> eligible;
                #  1h 09:15-10:15 closes at 10:15 -> eligible, with LTF confirmation evaluated strictly after close).
                for sc in setup_by_date[session_date]:
                    sc_close_ts = sc["time"] + (setup_min * 60)
                    sc_close_dt = datetime.fromtimestamp(sc_close_ts, tz=ZoneInfo("UTC")).astimezone(IST)
                    if sc_close_dt.time() <= range_freeze_time:
                        continue
                    htf_candles.append({
                        "start_time": sc["time"],
                        "close_time": sc_close_ts,
                        "open": sc["open"],
                        "high": sc["high"],
                        "low": sc["low"],
                        "close": sc["close"],
                    })
            else:
                # Aggregate entry candles into setup_min buckets starting at 09:30
                post_or_candles = [
                    (idx, c) for idx, c in day_candles
                    if datetime.fromtimestamp(c["time"], tz=ZoneInfo("UTC")).astimezone(IST).time() >= range_freeze_time
                ]
                if not post_or_candles:
                    continue

                htf_buckets: dict[int, list[tuple[int, dict[str, Any]]]] = {}
                for idx, c in post_or_candles:
                    c_dt = datetime.fromtimestamp(c["time"], tz=ZoneInfo("UTC")).astimezone(IST)
                    minutes_from_open = (c_dt.hour * 60 + c_dt.minute) - (9 * 60 + 30)
                    if minutes_from_open < 0:
                        continue
                    bucket_index = minutes_from_open // setup_min
                    htf_buckets.setdefault(bucket_index, []).append((idx, c))

                expected_bars = max(1, setup_min // base_step_min)
                for b_idx in sorted(htf_buckets.keys()):
                    bars = htf_buckets[b_idx]
                    if expected_bars > 1 and len(bars) < expected_bars:
                        # Incomplete HTF candle (e.g. partial session end), do not treat as completed setup
                        continue
                    first_candle = bars[0][1]
                    last_candle = bars[-1][1]
                    b_start_minute = (9 * 60 + 30) + (b_idx * setup_min)
                    b_close_minute = b_start_minute + setup_min
                    first_dt = datetime.fromtimestamp(first_candle["time"], tz=ZoneInfo("UTC")).astimezone(IST)
                    bucket_start_dt = first_dt.replace(
                        hour=b_start_minute // 60,
                        minute=b_start_minute % 60,
                        second=0,
                        microsecond=0,
                    )
                    bucket_close_dt = first_dt.replace(
                        hour=b_close_minute // 60,
                        minute=b_close_minute % 60,
                        second=0,
                        microsecond=0,
                    )
                    htf_candles.append({
                        "bucket_index": b_idx,
                        "start_time": int(bucket_start_dt.astimezone(timezone.utc).timestamp()),
                        "close_time": int(bucket_close_dt.astimezone(timezone.utc).timestamp()),
                        "open": first_candle["open"],
                        "high": max(b[1]["high"] for b in bars),
                        "low": min(b[1]["low"] for b in bars),
                        "close": last_candle["close"],
                        "bars": bars,
                    })

            # 3. State Machine: Process HTF setups & LTF confirmation
            trades_today = 0
            pending_setup: dict[str, Any] | None = None

            for htf in htf_candles:
                if trades_today >= max_daily_trades:
                    break
                htf_dt = datetime.fromtimestamp(htf["close_time"], tz=ZoneInfo("UTC")).astimezone(IST)
                if htf_dt.time() > entry_end_time:
                    break

                is_htf_long = htf["close"] > upper_trigger and direction_pref in ("both", "long_only")
                is_htf_short = htf["close"] < lower_trigger and direction_pref in ("both", "short_only")

                if is_htf_long:
                    self.raw_htf_setups_count += 1
                    pending_setup = {
                        "direction": "LONG",
                        "setup_time": htf["start_time"],
                        "confirmed_time": htf["close_time"],
                        "time_str": htf_dt.strftime("%H:%M"),
                        "htf_close": htf["close"],
                    }
                elif is_htf_short:
                    self.raw_htf_setups_count += 1
                    pending_setup = {
                        "direction": "SHORT",
                        "setup_time": htf["start_time"],
                        "confirmed_time": htf["close_time"],
                        "time_str": htf_dt.strftime("%H:%M"),
                        "htf_close": htf["close"],
                    }
                elif pending_setup is not None:
                    # Invalidation check: Did price close back inside range on HTF bar?
                    if orl <= htf["close"] <= orh:
                        self.skipped_setups.append(
                            SkippedSetup(
                                0,
                                htf["close_time"],
                                symbol,
                                pending_setup["direction"],
                                htf["close"],
                                0.0,
                                0.0,
                                "SETUP_INVALIDATED_RETURNED_TO_RANGE",
                                f"Pending {pending_setup['direction']} setup invalidated: subsequent {setup_tf} candle closed back inside OR [{orl:.2f}, {orh:.2f}].",
                                session_date,
                            )
                        )
                        pending_setup = None
                        continue

                if pending_setup is None:
                    continue

                setup_dir = pending_setup["direction"]
                setup_confirmed_time = pending_setup["confirmed_time"]
                setup_time_str = pending_setup["time_str"]

                # Scan LTF candles completed strictly after setup_confirmed_time
                ltf_candidates = [
                    (idx, c) for idx, c in day_candles
                    if c["time"] >= setup_confirmed_time
                    and datetime.fromtimestamp(c["time"], tz=ZoneInfo("UTC")).astimezone(IST).time() <= entry_end_time
                ]

                confirmed_signal = False
                if entry_mode == "breakout_confirmation":
                    for ltf_idx, ltf_c in ltf_candidates:
                        c_close = ltf_c["close"]
                        c_open = ltf_c["open"]
                        # Confirmation rule:
                        # LONG requires a completed bullish candle (close > open) closing above upper trigger
                        # SHORT requires a completed bearish candle (close < open) closing below lower trigger
                        if setup_dir == "LONG" and c_close > upper_trigger and c_close > c_open:
                            ext = c_close - orh
                            if max_extension > 0 and ext > max_extension:
                                self.skipped_setups.append(
                                    SkippedSetup(
                                        ltf_idx,
                                        ltf_c["time"],
                                        symbol,
                                        "LONG",
                                        c_close,
                                        0.0,
                                        0.0,
                                        "OVEREXTENDED_BREAKOUT",
                                        f"LTF close {c_close:.2f} is {ext:.2f} pts above ORH, exceeds max extension {max_extension:.2f} pts.",
                                        session_date,
                                    )
                                )
                                continue

                            self.raw_breakout_candidates_count += 1
                            initial_sl = orl - structural_buffer if sl_mode in ("or_opposite", "structure") else c_close - 35.0
                            risk_dist = abs(c_close - initial_sl)
                            tgt = round(c_close + (rr_ratio * risk_dist), 2)
                            signals.append(
                                Signal(
                                    candle_index=ltf_idx,
                                    candle_time=ltf_c["time"],
                                    symbol=symbol,
                                    direction="LONG",
                                    entry_price=round(c_close, 2),
                                    stop_loss=round(initial_sl, 2),
                                    target=tgt,
                                    reason=f"ORB-v2 MTF Long ({setup_tf} Setup confirmed at {setup_time_str} / {entry_tf} Confirmation)",
                                    session_date=session_date,
                                    orb_high=round(orh, 2),
                                    orb_low=round(orl, 2),
                                    breakout_buffer=buffer_pts,
                                    setup_candle_time=pending_setup["setup_time"],
                                    setup_confirmed_time=setup_confirmed_time,
                                    setup_timeframe=setup_tf,
                                    confirmation_timeframe=entry_tf,
                                )
                            )
                            trades_today += 1
                            confirmed_signal = True
                            pending_setup = None
                            break

                        elif setup_dir == "SHORT" and c_close < lower_trigger and c_close < c_open:
                            ext = orl - c_close
                            if max_extension > 0 and ext > max_extension:
                                self.skipped_setups.append(
                                    SkippedSetup(
                                        ltf_idx,
                                        ltf_c["time"],
                                        symbol,
                                        "SHORT",
                                        c_close,
                                        0.0,
                                        0.0,
                                        "OVEREXTENDED_BREAKOUT",
                                        f"LTF close {c_close:.2f} is {ext:.2f} pts below ORL, exceeds max extension {max_extension:.2f} pts.",
                                        session_date,
                                    )
                                )
                                continue

                            self.raw_breakout_candidates_count += 1
                            initial_sl = orh + structural_buffer if sl_mode in ("or_opposite", "structure") else c_close + 35.0
                            risk_dist = abs(initial_sl - c_close)
                            tgt = round(c_close - (rr_ratio * risk_dist), 2)
                            signals.append(
                                Signal(
                                    candle_index=ltf_idx,
                                    candle_time=ltf_c["time"],
                                    symbol=symbol,
                                    direction="SHORT",
                                    entry_price=round(c_close, 2),
                                    stop_loss=round(initial_sl, 2),
                                    target=tgt,
                                    reason=f"ORB-v2 MTF Short ({setup_tf} Setup confirmed at {setup_time_str} / {entry_tf} Confirmation)",
                                    session_date=session_date,
                                    orb_high=round(orh, 2),
                                    orb_low=round(orl, 2),
                                    breakout_buffer=buffer_pts,
                                    setup_candle_time=pending_setup["setup_time"],
                                    setup_confirmed_time=setup_confirmed_time,
                                    setup_timeframe=setup_tf,
                                    confirmation_timeframe=entry_tf,
                                )
                            )
                            trades_today += 1
                            confirmed_signal = True
                            pending_setup = None
                            break

                elif entry_mode == "retest_confirmation":
                    retested = False
                    for bar_num, (ltf_idx, ltf_c) in enumerate(ltf_candidates):
                        if bar_num > retest_window_bars:
                            break
                        if setup_dir == "LONG":
                            if not retested:
                                if ltf_c["low"] <= (orh + retest_tolerance):
                                    retested = True
                            else:
                                if ltf_c["close"] > ltf_c["open"] and ltf_c["close"] > upper_trigger:
                                    self.raw_breakout_candidates_count += 1
                                    initial_sl = orl - structural_buffer if sl_mode in ("or_opposite", "structure") else ltf_c["close"] - 35.0
                                    risk_dist = abs(ltf_c["close"] - initial_sl)
                                    tgt = round(ltf_c["close"] + (rr_ratio * risk_dist), 2)
                                    signals.append(
                                        Signal(
                                            candle_index=ltf_idx,
                                            candle_time=ltf_c["time"],
                                            symbol=symbol,
                                            direction="LONG",
                                            entry_price=round(ltf_c["close"], 2),
                                            stop_loss=round(initial_sl, 2),
                                            target=tgt,
                                            reason=f"ORB-v2 MTF Long Retest ({setup_tf} Setup / {entry_tf} Retest Entry)",
                                            session_date=session_date,
                                            orb_high=round(orh, 2),
                                            orb_low=round(orl, 2),
                                            breakout_buffer=buffer_pts,
                                            setup_candle_time=pending_setup["setup_time"],
                                            setup_confirmed_time=setup_confirmed_time,
                                            setup_timeframe=setup_tf,
                                            confirmation_timeframe=entry_tf,
                                        )
                                    )
                                    trades_today += 1
                                    confirmed_signal = True
                                    pending_setup = None
                                    break
                        elif setup_dir == "SHORT":
                            if not retested:
                                if ltf_c["high"] >= (orl - retest_tolerance):
                                    retested = True
                            else:
                                if ltf_c["close"] < ltf_c["open"] and ltf_c["close"] < lower_trigger:
                                    self.raw_breakout_candidates_count += 1
                                    initial_sl = orh + structural_buffer if sl_mode in ("or_opposite", "structure") else ltf_c["close"] + 35.0
                                    risk_dist = abs(initial_sl - ltf_c["close"])
                                    tgt = round(ltf_c["close"] - (rr_ratio * risk_dist), 2)
                                    signals.append(
                                        Signal(
                                            candle_index=ltf_idx,
                                            candle_time=ltf_c["time"],
                                            symbol=symbol,
                                            direction="SHORT",
                                            entry_price=round(ltf_c["close"], 2),
                                            stop_loss=round(initial_sl, 2),
                                            target=tgt,
                                            reason=f"ORB-v2 MTF Short Retest ({setup_tf} Setup / {entry_tf} Retest Entry)",
                                            session_date=session_date,
                                            orb_high=round(orh, 2),
                                            orb_low=round(orl, 2),
                                            breakout_buffer=buffer_pts,
                                            setup_candle_time=pending_setup["setup_time"],
                                            setup_confirmed_time=setup_confirmed_time,
                                            setup_timeframe=setup_tf,
                                            confirmation_timeframe=entry_tf,
                                        )
                                    )
                                    trades_today += 1
                                    confirmed_signal = True
                                    pending_setup = None
                                    break

                if not confirmed_signal and pending_setup is not None:
                    self.skipped_setups.append(
                        SkippedSetup(
                            ltf_candidates[0][0] if ltf_candidates else day_candles[-1][0],
                            ltf_candidates[0][1]["time"] if ltf_candidates else day_candles[-1][1]["time"],
                            symbol,
                            setup_dir,
                            upper_trigger if setup_dir == "LONG" else lower_trigger,
                            0.0,
                            0.0,
                            "NO_LTF_CONFIRMATION",
                            f"HTF {setup_dir} setup confirmed at {setup_time_str} but no bullish/bearish {entry_tf} confirmation occurred before cutoff {entry_end_time.strftime('%H:%M')}.",
                            session_date,
                        )
                    )
                    pending_setup = None

        return signals


class OrbVersion2_2Strategy(BaseStrategy):
    """Systematic Multi-Timeframe Opening Range Breakout v2.2 (Chronological HTF/LTF + Prev-Extreme).

    Timestamp Convention:
    - Every input candle `c["time"]` is the Unix epoch timestamp (in seconds UTC, evaluated in IST
      `Asia/Kolkata` for session boundaries) of the candle **OPEN**.
    - A candle with interval `M` minutes covers `[c["time"], c["time"] + M * 60)` and completes
      strictly at `close_time = c["time"] + M * 60`.

    Fixes all quantitative audit findings from OrbVersion2Strategy while keeping v2.0 untouched:
    1. Post-OR HTF Aggregation Alignment (`09:30` IST Anchor):
       All post-Opening-Range HTF setup candles (`15m`, `30m`, `1h`) are anchored strictly at
       `orb_end_time` (`09:30` IST for a 15m ORB) rather than `09:15` IST:
       - `15m` first post-OR HTF candle: `09:30–09:45` IST (closes `09:45`)
       - `30m` first post-OR HTF candle: `09:30–10:00` IST (closes `10:00`)
       - `1h`  first post-OR HTF candle: `09:30–10:30` IST (closes `10:30`)
       Synthesized HTF buckets require all constituent LTF bars (`setup_min // entry_min`) with exact
       contiguous timestamps; partial HTF buckets are rejected. Explicit `setup_candles` follow the
       same `09:30`-anchored boundaries so explicit and synthesized HTF paths are identical.
    2. Opening-Range Completeness Validation:
       Verifies that all expected bars in `[09:15, orb_end_time)` IST are present and contiguous
       starting at `09:15` IST, rejecting incomplete opening ranges with `MISSING_OPENING_RANGE_DATA`.
    3. Chronological HTF/LTF State Machine:
       Advances HTF candle pointer strictly as each LTF candle opens (`htf.close_time <= ltf.open_time`),
       so any subsequent HTF candle closing back inside `[ORL, ORH]` or reversing immediately invalidates
       pending setups before later LTF candles can trigger on them.
    4. Stricter LTF Price-Action & Retest Confirmation (`require_prev_ltf_extreme_break = True`):
       - LONG:  `ltf.close > ltf.open`, `ltf.close > ORH + buffer`, AND `ltf.close > prev_ltf.high`
       - SHORT: `ltf.close < ltf.open`, `ltf.close < ORL - buffer`, AND `ltf.close < prev_ltf.low`
       - Missing or non-contiguous previous LTF candles never silently pass confirmation (`MISSING_PREV_LTF_CANDLE`).
       - In `retest_confirmation` / `breakout_retest` mode, retest touch within the bounded zone
         `[OR_boundary - tol, OR_boundary + tol]` and subsequent breakout reclaim must occur on
         separate completed LTF candles; deep retracements beyond the zone invalidate the setup
         (`RETEST_BREACHED_BOUNDED_ZONE`).
    5. Explicit Setup Expiry (`max_confirm_bars = 3`) & LTF Directional Invalidation (`ltf_invalidation_mode = "or_midpoint"`).
    6. Input Stream & Timeframe Integrity Verification:
       Validates chronological ordering (`UNSORTED_CANDLE_STREAM`), duplicate timestamps
       (`DUPLICATE_CANDLE_TIMESTAMP`), uniform intervals (`IRREGULAR_CANDLE_INTERVAL`), and exact
       timeframe matching (`ENTRY_TIMEFRAME_DATA_MISMATCH`, `SETUP_TIMEFRAME_DATA_MISMATCH`).
    7. Extension Filter Enabled by Default (`max_entry_extension_points = 50.0`, `max_entry_extension_atr_mult = 2.5`).
    8. Complete Per-Trade Diagnostic Audit Trail attached to every Signal.
    """

    def __init__(self, parameters: dict[str, Any] | None = None):
        params: dict[str, Any] = {
            "orb_window_minutes": 15,
            "setup_timeframe": "15m",
            "entry_timeframe": None,
            "entry_mode": "breakout_confirmation",
            "breakout_buffer_points": 1.0,
            "retest_tolerance_points": 3.0,
            "require_htf_directional_candle": True,
            "require_prev_ltf_extreme_break": True,
            "prev_ltf_break_reference": "high_low",  # "high_low" or "close"
            "max_confirm_bars": 3,
            "max_setup_age_minutes": None,
            "ltf_invalidation_mode": "or_midpoint",  # "or_midpoint", "or_boundary", or "none"
            "stop_loss_mode": "or_opposite",
            "structural_stop_buffer": 2.0,
            "fixed_stop_points": 35.0,
            "min_stop_distance_points": 8.0,
            "max_stop_distance_points": 150.0,
            "max_entry_extension_points": 50.0,
            "max_entry_extension_atr_mult": 2.5,
            "atr_period": 14,
            "min_or_width_points": 0.0,
            "max_or_width_points": 0.0,
            "min_or_atr_ratio": 0.0,
            "max_or_atr_ratio": 0.0,
            "risk_reward_ratio": 2.0,
            "permitted_entry_start": "09:30",
            "permitted_entry_end": "11:30",
            "intraday_squareoff_time": "15:15",
            "max_trades_per_day": 1,
            "max_consecutive_losses": 2,
            "max_daily_loss": 15000.0,
            "direction": "BOTH",
        }
        if parameters:
            params.update(parameters)

        setup_tf, entry_tf = self.validate_mtf_timeframes(
            params.get("setup_timeframe", "15m"),
            params.get("entry_timeframe"),
        )
        params["setup_timeframe"] = setup_tf
        params["entry_timeframe"] = entry_tf

        super().__init__("ORB Multi-Timeframe v2.2 (Chronological HTF/LTF + Prev-Extreme)", params)
        self.raw_htf_setups_count: int = 0
        self.reject_invalid_fill_stop: bool = True

    @staticmethod
    def validate_mtf_timeframes(setup_tf_raw: Any, entry_tf_raw: Any) -> tuple[str, str]:
        setup_tf = str(setup_tf_raw or "15m").lower()
        if setup_tf == "1m":
            raise ValueError("Setup timeframe '1m' is not supported — no lower timeframe available.")
        if setup_tf == "1d":
            raise ValueError("Setup timeframe '1d' is not supported in intraday ORB mode.")
        if setup_tf not in VALID_SETUP_TIMEFRAMES:
            raise ValueError(f"Invalid setup_timeframe '{setup_tf}'. Supported setup timeframes: {VALID_SETUP_TIMEFRAMES}")

        if not entry_tf_raw:
            entry_tf = DEFAULT_CONFIRMATION_MAPPING.get(setup_tf, "5m")
        else:
            entry_tf = str(entry_tf_raw).lower()
            if entry_tf not in TF_MINUTES:
                raise ValueError(
                    f"Invalid entry_timeframe '{entry_tf}'. Supported confirmation timeframes: {list(TF_MINUTES.keys())}"
                )

        setup_min = TF_MINUTES.get(setup_tf, 15)
        entry_min = TF_MINUTES.get(entry_tf, 5)
        if entry_min >= setup_min:
            raise ValueError(
                f"Invalid timeframe combination: confirmation/entry timeframe '{entry_tf}' ({entry_min}m) "
                f"must be strictly lower than setup timeframe '{setup_tf}' ({setup_min}m)."
            )
        return setup_tf, entry_tf

    @staticmethod
    def _infer_stream_interval_minutes(candles: list[dict[str, Any]]) -> int | None:
        """Infers the intraday candle interval in minutes from same-session adjacent bars."""
        if len(candles) < 2:
            return None
        deltas: list[int] = []
        for i in range(1, min(len(candles), 50)):
            t1 = int(candles[i - 1]["time"])
            t2 = int(candles[i]["time"])
            if t2 <= t1:
                continue
            d1 = datetime.fromtimestamp(t1, tz=timezone.utc).astimezone(IST).date()
            d2 = datetime.fromtimestamp(t2, tz=timezone.utc).astimezone(IST).date()
            if d1 == d2:
                diff_min = int(round((t2 - t1) / 60.0))
                if diff_min > 0:
                    deltas.append(diff_min)
        return min(deltas) if deltas else None

    @staticmethod
    def _validate_stream_integrity(
        candles: list[dict[str, Any]],
        expected_min: int,
        stream_kind: str,
        tf_label: str,
        symbol: str,
    ) -> SkippedSetup | None:
        """Validates chronological ordering, duplicate timestamps, interval regularity, and timeframe match."""
        if len(candles) < 2:
            return None

        same_day_deltas: list[int] = []
        for i in range(1, len(candles)):
            t1 = int(candles[i - 1]["time"])
            t2 = int(candles[i]["time"])
            c2 = candles[i]
            dt2 = datetime.fromtimestamp(t2, tz=timezone.utc).astimezone(IST)

            if t2 == t1:
                return SkippedSetup(
                    i,
                    t2,
                    symbol,
                    "LONG",
                    float(c2["open"]),
                    0.0,
                    0.0,
                    "DUPLICATE_CANDLE_TIMESTAMP",
                    f"Duplicate {stream_kind.lower()} candle timestamp detected at {dt2.strftime('%Y-%m-%d %H:%M:%S')} IST.",
                    dt2.date(),
                )
            if t2 < t1:
                return SkippedSetup(
                    i,
                    t2,
                    symbol,
                    "LONG",
                    float(c2["open"]),
                    0.0,
                    0.0,
                    "UNSORTED_CANDLE_STREAM",
                    f"Out-of-order {stream_kind.lower()} candle timestamp at index {i} ({t2} < {t1}).",
                    dt2.date(),
                )

            d1 = datetime.fromtimestamp(t1, tz=timezone.utc).astimezone(IST).date()
            d2 = dt2.date()
            if d1 == d2:
                diff_sec = t2 - t1
                if diff_sec % 60 != 0:
                    return SkippedSetup(
                        i,
                        t2,
                        symbol,
                        "LONG",
                        float(c2["open"]),
                        0.0,
                        0.0,
                        "IRREGULAR_CANDLE_INTERVAL",
                        f"Non-minute-aligned {stream_kind.lower()} candle spacing ({diff_sec}s) at {dt2.strftime('%H:%M:%S')} IST.",
                        d2,
                    )
                diff_min = diff_sec // 60
                same_day_deltas.append(diff_min)

        if not same_day_deltas:
            return None

        min_delta = min(same_day_deltas)
        first_dt = datetime.fromtimestamp(int(candles[0]["time"]), tz=timezone.utc).astimezone(IST)

        # Check for irregular / non-multiple intervals (e.g., 3m or 7m step in a 5m stream)
        if any(d % min_delta != 0 for d in same_day_deltas):
            return SkippedSetup(
                0,
                int(candles[0]["time"]),
                symbol,
                "LONG",
                float(candles[0]["open"]),
                0.0,
                0.0,
                "IRREGULAR_CANDLE_INTERVAL",
                f"Irregular {stream_kind.lower()} candle intervals detected ({sorted(set(same_day_deltas))}m) for configured '{tf_label}' ({expected_min}m).",
                first_dt.date(),
            )

        if min_delta != expected_min:
            # If the stream is uniformly a different valid timeframe (or clean multiples of it), report timeframe mismatch;
            # otherwise report irregular candle interval.
            if min_delta in TF_MINUTES.values():
                return SkippedSetup(
                    0,
                    int(candles[0]["time"]),
                    symbol,
                    "LONG",
                    float(candles[0]["open"]),
                    0.0,
                    0.0,
                    f"{stream_kind}_TIMEFRAME_DATA_MISMATCH",
                    f"Configured {stream_kind.lower()}_timeframe is '{tf_label}' ({expected_min}m), but supplied {stream_kind.lower()} candle stream has {min_delta}m bar intervals.",
                    first_dt.date(),
                )
            return SkippedSetup(
                0,
                int(candles[0]["time"]),
                symbol,
                "LONG",
                float(candles[0]["open"]),
                0.0,
                0.0,
                "IRREGULAR_CANDLE_INTERVAL",
                f"Unsupported or irregular {stream_kind.lower()} candle interval ({min_delta}m) for configured '{tf_label}' ({expected_min}m).",
                first_dt.date(),
            )

        return None

    def _build_opening_range(
        self,
        session_candles: list[dict[str, Any]],
        orb_window_minutes: int = 15,
        expected_step_minutes: int | None = None,
    ) -> dict[str, Any] | None:
        """Builds the Opening Range from [09:15, orb_end_time) IST and verifies bar completeness."""
        open_minutes_total = 9 * 60 + 15 + orb_window_minutes
        orb_end_time = time(open_minutes_total // 60, open_minutes_total % 60)

        or_bars: list[dict[str, Any]] = []
        for c in session_candles:
            dt = datetime.fromtimestamp(c["time"], tz=timezone.utc).astimezone(IST)
            t = dt.time()
            if time(9, 15) <= t < orb_end_time:
                or_bars.append(c)

        if not or_bars:
            return None

        or_bars.sort(key=lambda x: int(x["time"]))

        # Determine expected bar interval within the Opening Range
        if expected_step_minutes is not None and expected_step_minutes > 0:
            step_min = expected_step_minutes
        elif len(or_bars) >= 2:
            deltas = [
                (int(or_bars[k]["time"]) - int(or_bars[k - 1]["time"])) // 60
                for k in range(1, len(or_bars))
                if int(or_bars[k]["time"]) > int(or_bars[k - 1]["time"])
            ]
            step_min = min(deltas) if deltas else orb_window_minutes
        else:
            step_min = orb_window_minutes

        if step_min <= 0 or orb_window_minutes % step_min != 0:
            return None

        expected_count = orb_window_minutes // step_min
        if len(or_bars) != expected_count:
            return None

        first_dt = datetime.fromtimestamp(int(or_bars[0]["time"]), tz=timezone.utc).astimezone(IST)
        session_open_dt = datetime(first_dt.year, first_dt.month, first_dt.day, 9, 15, tzinfo=IST)
        session_open_ts = int(session_open_dt.timestamp())

        # Verify contiguous timestamps starting strictly at 09:15:00 IST with no missing bars
        for k, bar in enumerate(or_bars):
            if int(bar["time"]) != session_open_ts + k * step_min * 60:
                return None

        orh = max(float(c["high"]) for c in or_bars)
        orl = min(float(c["low"]) for c in or_bars)
        or_width = orh - orl
        if or_width <= 0:
            return None

        return {
            "orh": orh,
            "orl": orl,
            "or_mid": (orh + orl) / 2.0,
            "or_width": or_width,
            "bars_count": len(or_bars),
            "orb_end_time": orb_end_time,
        }

    @staticmethod
    def _synthesize_htf_from_ltf(
        day_ltf_candles: list[tuple[int, dict[str, Any]]],
        setup_min: int,
        entry_min: int,
        orb_end_time: time,
    ) -> list[dict[str, Any]]:
        """Synthesizes completed post-OR HTF candles anchored strictly at `orb_end_time` (09:30 IST).

        - Bucket 0 covers `[orb_end_time, orb_end_time + setup_min)`:
          - 15m setup: `09:30–09:45` IST
          - 30m setup: `09:30–10:00` IST
          - 1h  setup: `09:30–10:30` IST
        - Requires all `expected_bars = setup_min // entry_min` constituent LTF bars with contiguous
          timestamps before emitting a completed HTF bar. Partial HTF buckets are rejected.
        """
        if setup_min <= 0 or entry_min <= 0 or setup_min % entry_min != 0:
            return []

        buckets: dict[int, list[dict[str, Any]]] = {}
        expected_bars = setup_min // entry_min
        orb_end_mins = orb_end_time.hour * 60 + orb_end_time.minute

        for _, c in day_ltf_candles:
            dt = datetime.fromtimestamp(c["time"], tz=timezone.utc).astimezone(IST)
            t = dt.time()
            if t < orb_end_time:
                continue
            mins_from_orb_end = (t.hour * 60 + t.minute) - orb_end_mins
            if mins_from_orb_end < 0:
                continue
            bucket_idx = mins_from_orb_end // setup_min
            buckets.setdefault(bucket_idx, []).append(c)

        htf_bars: list[dict[str, Any]] = []
        for b_idx in sorted(buckets.keys()):
            b_bars = sorted(buckets[b_idx], key=lambda x: int(x["time"]))
            if len(b_bars) != expected_bars:
                continue

            first_c = b_bars[0]
            last_c = b_bars[-1]
            bucket_open_mins = orb_end_mins + b_idx * setup_min
            if bucket_open_mins >= 24 * 60:
                continue
            first_dt = datetime.fromtimestamp(first_c["time"], tz=timezone.utc).astimezone(IST)
            bucket_open_dt = datetime(
                first_dt.year,
                first_dt.month,
                first_dt.day,
                bucket_open_mins // 60,
                bucket_open_mins % 60,
                tzinfo=IST,
            )
            bucket_open_ts = int(bucket_open_dt.timestamp())
            bucket_close_ts = bucket_open_ts + setup_min * 60

            # Verify every constituent LTF bar is contiguous and aligned to the bucket
            is_contiguous = all(
                int(b_bars[k]["time"]) == bucket_open_ts + k * entry_min * 60
                for k in range(expected_bars)
            )
            if not is_contiguous:
                continue

            htf_bars.append({
                "time": bucket_open_ts,
                "close_time": bucket_close_ts,
                "open": float(first_c["open"]),
                "high": max(float(x["high"]) for x in b_bars),
                "low": min(float(x["low"]) for x in b_bars),
                "close": float(last_c["close"]),
                "volume": sum(float(x.get("volume") or 0.0) for x in b_bars),
            })
        return htf_bars

    def generate_signals(
        self,
        candles: list[dict[str, Any]],
        symbol: str,
        previous_session_candles: list[dict[str, Any]] | None = None,
        range_candles: list[dict[str, Any]] | None = None,
    ) -> list[Signal]:
        return self._run_chronological_mtf(
            setup_candles=None,
            entry_candles=candles,
            range_candles=range_candles,
            symbol=symbol,
            previous_session_candles=previous_session_candles,
        )

    def generate_multi_timeframe_signals(
        self,
        setup_candles: list[dict[str, Any]],
        entry_candles: list[dict[str, Any]],
        range_candles: list[dict[str, Any]] | None = None,
        symbol: str = "NIFTY 50",
        previous_session_candles: list[dict[str, Any]] | None = None,
    ) -> list[Signal]:
        return self._run_chronological_mtf(
            setup_candles=setup_candles,
            entry_candles=entry_candles,
            range_candles=range_candles,
            symbol=symbol,
            previous_session_candles=previous_session_candles,
        )

    def _run_chronological_mtf(
        self,
        setup_candles: list[dict[str, Any]] | None,
        entry_candles: list[dict[str, Any]],
        range_candles: list[dict[str, Any]] | None,
        symbol: str,
        previous_session_candles: list[dict[str, Any]] | None = None,
    ) -> list[Signal]:
        self.skipped_setups = []
        self.raw_breakout_candidates_count = 0
        self.raw_htf_setups_count = 0

        if not entry_candles:
            return []

        setup_tf, entry_tf = self.validate_mtf_timeframes(
            self.parameters.get("setup_timeframe", "15m"),
            self.parameters.get("entry_timeframe"),
        )
        setup_min = TF_MINUTES[setup_tf]
        entry_min = TF_MINUTES[entry_tf]
        orb_window_minutes = int(self.parameters.get("orb_window_minutes", 15))

        # 1. Input Stream & Timeframe Integrity Verification
        entry_stream_err = self._validate_stream_integrity(
            entry_candles,
            expected_min=entry_min,
            stream_kind="ENTRY",
            tf_label=entry_tf,
            symbol=symbol,
        )
        if entry_stream_err is not None:
            self.skipped_setups.append(entry_stream_err)
            return []

        if setup_candles is not None:
            if not setup_candles:
                return []
            setup_stream_err = self._validate_stream_integrity(
                setup_candles,
                expected_min=setup_min,
                stream_kind="SETUP",
                tf_label=setup_tf,
                symbol=symbol,
            )
            if setup_stream_err is not None:
                self.skipped_setups.append(setup_stream_err)
                return []

        open_minutes_total = 9 * 60 + 15 + orb_window_minutes
        orb_end_time = time(open_minutes_total // 60, open_minutes_total % 60)
        orb_end_mins = orb_end_time.hour * 60 + orb_end_time.minute

        start_parts = [int(p) for p in str(self.parameters.get("permitted_entry_start", "09:30")).split(":")]
        entry_start_time = time(start_parts[0], start_parts[1])
        effective_entry_start = max(orb_end_time, entry_start_time)

        end_parts = [int(p) for p in str(self.parameters.get("permitted_entry_end", "11:30")).split(":")]
        entry_end_time = time(end_parts[0], end_parts[1])

        def _fparam(key: str, default: float) -> float:
            v = self.parameters.get(key, default)
            return float(v) if v is not None else default

        def _iparam(key: str, default: int) -> int:
            v = self.parameters.get(key, default)
            return int(v) if v is not None else default

        buffer_pts = _fparam("breakout_buffer_points", 1.0)
        entry_mode = str(self.parameters.get("entry_mode") or "breakout_confirmation").lower()
        is_retest_mode = entry_mode in ("retest_confirmation", "breakout_retest")
        retest_tol = _fparam("retest_tolerance_points", 3.0)
        req_htf_dir = bool(self.parameters.get("require_htf_directional_candle", True))
        req_prev_extreme = bool(self.parameters.get("require_prev_ltf_extreme_break", True))
        prev_break_ref = str(self.parameters.get("prev_ltf_break_reference") or "high_low").lower()
        max_confirm_bars = _iparam("max_confirm_bars", 3)
        max_setup_age_param = self.parameters.get("max_setup_age_minutes")
        max_setup_age_minutes = float(max_setup_age_param) if max_setup_age_param is not None else None
        ltf_invalidation_mode = str(self.parameters.get("ltf_invalidation_mode") or "or_midpoint").lower()

        sl_mode = str(self.parameters.get("stop_loss_mode") or "or_opposite").lower()
        stop_buffer = _fparam("structural_stop_buffer", 2.0)
        fixed_stop_pts = _fparam("fixed_stop_points", 35.0)
        min_stop_pts = _fparam("min_stop_distance_points", 8.0)
        max_stop_pts = _fparam("max_stop_distance_points", 150.0)
        max_ext_pts = _fparam("max_entry_extension_points", 50.0)
        max_ext_atr_mult = _fparam("max_entry_extension_atr_mult", 0.0 if "max_entry_extension_atr_mult" in self.parameters and self.parameters["max_entry_extension_atr_mult"] is None else 2.5)
        atr_period = _iparam("atr_period", 14)
        min_or_width = _fparam("min_or_width_points", 0.0)
        max_or_width = _fparam("max_or_width_points", 0.0)
        min_or_atr = _fparam("min_or_atr_ratio", 0.0)
        max_or_atr = _fparam("max_or_atr_ratio", 0.0)
        rr_ratio = _fparam("risk_reward_ratio", 2.0)
        max_trades = _iparam("max_trades_per_day", 1)
        direction_mode = str(self.parameters.get("direction") or "BOTH").upper()

        atr_vals = calculate_atr(entry_candles, atr_period)

        entry_by_date: dict[date, list[tuple[int, dict[str, Any]]]] = {}
        for idx, c in enumerate(entry_candles):
            dt = datetime.fromtimestamp(c["time"], tz=timezone.utc).astimezone(IST)
            entry_by_date.setdefault(dt.date(), []).append((idx, c))

        setup_by_date: dict[date, list[dict[str, Any]]] = {}
        if setup_candles is not None:
            for sc in setup_candles:
                dt = datetime.fromtimestamp(sc["time"], tz=timezone.utc).astimezone(IST)
                setup_by_date.setdefault(dt.date(), []).append(sc)

        range_by_date: dict[date, list[dict[str, Any]]] = {}
        inferred_range_min: int | None = None
        if range_candles:
            inferred_range_min = self._infer_stream_interval_minutes(range_candles)
            for rc in range_candles:
                dt = datetime.fromtimestamp(rc["time"], tz=timezone.utc).astimezone(IST)
                range_by_date.setdefault(dt.date(), []).append(rc)

        signals: list[Signal] = []

        for session_date in sorted(entry_by_date.keys()):
            day_entry = entry_by_date[session_date]
            if not day_entry:
                continue

            # Resolve Opening Range source and expected step interval
            if session_date in range_by_date:
                session_range_source = range_by_date[session_date]
                expected_or_step = inferred_range_min
            elif entry_min <= orb_window_minutes:
                session_range_source = [c for _, c in day_entry]
                expected_or_step = entry_min
            else:
                self.skipped_setups.append(
                    SkippedSetup(
                        day_entry[0][0],
                        int(day_entry[0][1]["time"]),
                        symbol,
                        "LONG",
                        float(day_entry[0][1]["open"]),
                        0.0,
                        0.0,
                        "TIMEFRAME_EXCEEDS_ORB_WINDOW",
                        f"Entry candle interval ({entry_min}m) exceeds ORB window ({orb_window_minutes}m) and no range_candles provided.",
                        session_date,
                    )
                )
                continue

            or_info = self._build_opening_range(
                session_range_source,
                orb_window_minutes=orb_window_minutes,
                expected_step_minutes=expected_or_step,
            )
            if or_info is None:
                self.skipped_setups.append(
                    SkippedSetup(
                        day_entry[0][0],
                        int(day_entry[0][1]["time"]),
                        symbol,
                        "LONG",
                        float(day_entry[0][1]["open"]),
                        0.0,
                        0.0,
                        "MISSING_OPENING_RANGE_DATA",
                        f"Session {session_date} has missing or incomplete opening range candles in [09:15, {orb_end_time.strftime('%H:%M')}) IST.",
                        session_date,
                    )
                )
                continue

            orh = or_info["orh"]
            orl = or_info["orl"]
            or_mid = or_info["or_mid"]
            or_width = or_info["or_width"]

            # Optional OR width filters
            first_idx = day_entry[0][0]
            first_atr = atr_vals[first_idx] if first_idx < len(atr_vals) else 0.0
            if min_or_width > 0 and or_width < min_or_width:
                self.skipped_setups.append(
                    SkippedSetup(
                        first_idx, int(day_entry[0][1]["time"]), symbol, "LONG", orh, orl, or_width,
                        "OR_TOO_NARROW",
                        f"Opening range width {or_width:.2f} pts < min_or_width_points {min_or_width:.2f}.",
                        session_date,
                    )
                )
                continue
            if max_or_width > 0 and or_width > max_or_width:
                self.skipped_setups.append(
                    SkippedSetup(
                        first_idx, int(day_entry[0][1]["time"]), symbol, "LONG", orh, orl, or_width,
                        "OR_TOO_WIDE",
                        f"Opening range width {or_width:.2f} pts > max_or_width_points {max_or_width:.2f}.",
                        session_date,
                    )
                )
                continue
            if first_atr > 0:
                or_atr_ratio = or_width / first_atr
                if min_or_atr > 0 and or_atr_ratio < min_or_atr:
                    self.skipped_setups.append(
                        SkippedSetup(
                            first_idx, int(day_entry[0][1]["time"]), symbol, "LONG", orh, orl, or_width,
                            "OR_TOO_NARROW",
                            f"OR/ATR ratio {or_atr_ratio:.2f} < min_or_atr_ratio {min_or_atr:.2f}.",
                            session_date,
                        )
                    )
                    continue
                if max_or_atr > 0 and or_atr_ratio > max_or_atr:
                    self.skipped_setups.append(
                        SkippedSetup(
                            first_idx, int(day_entry[0][1]["time"]), symbol, "LONG", orh, orl, or_width,
                            "OR_TOO_WIDE",
                            f"OR/ATR ratio {or_atr_ratio:.2f} > max_or_atr_ratio {max_or_atr:.2f}.",
                            session_date,
                        )
                    )
                    continue

            # Build session HTF bars anchored strictly at orb_end_time (09:30 IST)
            session_htf_bars: list[dict[str, Any]] = []
            if setup_candles is not None:
                explicit_candidates: list[dict[str, Any]] = []
                all_aligned_to_orb_end = True
                for sc in setup_by_date.get(session_date, []):
                    sc_open_ts = int(sc["time"])
                    sc_open_dt = datetime.fromtimestamp(sc_open_ts, tz=timezone.utc).astimezone(IST)
                    if sc_open_dt.time() < orb_end_time:
                        continue
                    sc_open_mins = sc_open_dt.hour * 60 + sc_open_dt.minute
                    if (sc_open_mins - orb_end_mins) % setup_min != 0:
                        all_aligned_to_orb_end = False
                    sc_close_ts = sc_open_ts + setup_min * 60
                    sc_close_dt = datetime.fromtimestamp(sc_close_ts, tz=timezone.utc).astimezone(IST)
                    if sc_close_dt.time() > entry_end_time:
                        continue
                    explicit_candidates.append({
                        "time": sc_open_ts,
                        "close_time": sc_close_ts,
                        "open": float(sc["open"]),
                        "high": float(sc["high"]),
                        "low": float(sc["low"]),
                        "close": float(sc["close"]),
                        "volume": float(sc.get("volume") or 0.0),
                    })
                if all_aligned_to_orb_end and explicit_candidates:
                    session_htf_bars = sorted(explicit_candidates, key=lambda x: x["close_time"])
                else:
                    # Resample 09:30-anchored HTF buckets from LTF stream when explicit setup bars
                    # are 09:15-anchored (e.g., raw 1h exchange bars starting at 09:15 / 10:15)
                    raw_htf = self._synthesize_htf_from_ltf(day_entry, setup_min, entry_min, orb_end_time)
                    for hc in raw_htf:
                        hc_close_dt = datetime.fromtimestamp(hc["close_time"], tz=timezone.utc).astimezone(IST)
                        if hc_close_dt.time() <= entry_end_time:
                            session_htf_bars.append(hc)
            else:
                raw_htf = self._synthesize_htf_from_ltf(day_entry, setup_min, entry_min, orb_end_time)
                for hc in raw_htf:
                    hc_close_dt = datetime.fromtimestamp(hc["close_time"], tz=timezone.utc).astimezone(IST)
                    if hc_close_dt.time() <= entry_end_time:
                        session_htf_bars.append(hc)

            upper_trigger = orh + buffer_pts
            lower_trigger = orl - buffer_pts

            htf_ptr = 0
            active_setup: dict[str, Any] | None = None
            trades_today = 0

            def _process_htf_bar(hc: dict[str, Any], ref_idx: int) -> None:
                nonlocal active_setup
                hc_open = float(hc["open"])
                hc_close = float(hc["close"])
                hc_open_ts = int(hc["time"])
                hc_close_ts = int(hc["close_time"])
                hc_close_str = datetime.fromtimestamp(hc_close_ts, tz=timezone.utc).astimezone(IST).strftime("%H:%M")

                # First check if an existing pending setup is invalidated by this newly completed HTF bar
                if active_setup is not None:
                    cur_dir = active_setup["direction"]
                    setup_conf_str = datetime.fromtimestamp(
                        active_setup["setup_confirmed_time"], tz=timezone.utc
                    ).astimezone(IST).strftime("%H:%M")
                    if cur_dir == "LONG":
                        if hc_close < lower_trigger:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    ref_idx,
                                    hc_close_ts,
                                    symbol,
                                    "LONG",
                                    hc_close,
                                    orl,
                                    abs(hc_close - orl),
                                    "SETUP_INVALIDATED_REVERSED",
                                    f"HTF LONG setup from {setup_conf_str} invalidated at {hc_close_str}: subsequent {setup_tf} candle closed at {hc_close:.2f} below lower trigger {lower_trigger:.2f}.",
                                    session_date,
                                )
                            )
                            active_setup = None
                        elif hc_close <= orh:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    ref_idx,
                                    hc_close_ts,
                                    symbol,
                                    "LONG",
                                    hc_close,
                                    orl,
                                    abs(hc_close - orl),
                                    "SETUP_INVALIDATED_RETURNED_TO_RANGE",
                                    f"HTF LONG setup from {setup_conf_str} invalidated at {hc_close_str}: subsequent {setup_tf} candle closed at {hc_close:.2f} back inside/below ORH {orh:.2f}.",
                                    session_date,
                                )
                            )
                            active_setup = None
                    else:  # SHORT
                        if hc_close > upper_trigger:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    ref_idx,
                                    hc_close_ts,
                                    symbol,
                                    "SHORT",
                                    hc_close,
                                    orh,
                                    abs(orh - hc_close),
                                    "SETUP_INVALIDATED_REVERSED",
                                    f"HTF SHORT setup from {setup_conf_str} invalidated at {hc_close_str}: subsequent {setup_tf} candle closed at {hc_close:.2f} above upper trigger {upper_trigger:.2f}.",
                                    session_date,
                                )
                            )
                            active_setup = None
                        elif hc_close >= orl:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    ref_idx,
                                    hc_close_ts,
                                    symbol,
                                    "SHORT",
                                    hc_close,
                                    orh,
                                    abs(orh - hc_close),
                                    "SETUP_INVALIDATED_RETURNED_TO_RANGE",
                                    f"HTF SHORT setup from {setup_conf_str} invalidated at {hc_close_str}: subsequent {setup_tf} candle closed at {hc_close:.2f} back inside/above ORL {orl:.2f}.",
                                    session_date,
                                )
                            )
                            active_setup = None

                # If no active setup is pending, check if this completed HTF candle creates a new setup
                if active_setup is None:
                    is_long_htf = (
                        hc_close > upper_trigger
                        and (not req_htf_dir or hc_close > hc_open)
                        and direction_mode in ("BOTH", "LONG")
                    )
                    is_short_htf = (
                        hc_close < lower_trigger
                        and (not req_htf_dir or hc_close < hc_open)
                        and direction_mode in ("BOTH", "SHORT")
                    )
                    if is_long_htf:
                        self.raw_htf_setups_count += 1
                        active_setup = {
                            "direction": "LONG",
                            "setup_open_time": hc_open_ts,
                            "setup_confirmed_time": hc_close_ts,
                            "setup_candle": hc,
                            "ltf_bars_elapsed": 0,
                            "retest_touched": False,
                            "retest_bar_time": None,
                            "missing_prev_ltf_candle": False,
                            "failed_prev_extreme_note": None,
                        }
                    elif is_short_htf:
                        self.raw_htf_setups_count += 1
                        active_setup = {
                            "direction": "SHORT",
                            "setup_open_time": hc_open_ts,
                            "setup_confirmed_time": hc_close_ts,
                            "setup_candle": hc,
                            "ltf_bars_elapsed": 0,
                            "retest_touched": False,
                            "retest_bar_time": None,
                            "missing_prev_ltf_candle": False,
                            "failed_prev_extreme_note": None,
                        }

            # Step chronologically bar-by-bar through the LTF stream
            for day_pos, (global_idx, lc) in enumerate(day_entry):
                if trades_today >= max_trades:
                    break

                ltf_open_ts = int(lc["time"])
                ltf_open_dt = datetime.fromtimestamp(ltf_open_ts, tz=timezone.utc).astimezone(IST)
                if ltf_open_dt.time() < orb_end_time:
                    continue

                ltf_close_ts = ltf_open_ts + entry_min * 60
                ltf_close_dt = datetime.fromtimestamp(ltf_close_ts, tz=timezone.utc).astimezone(IST)
                ltf_close_tod = ltf_close_dt.time()

                # 1. Advance HTF pointer for all HTF bars that completed at or before this LTF bar opened
                while htf_ptr < len(session_htf_bars) and session_htf_bars[htf_ptr]["close_time"] <= ltf_open_ts:
                    _process_htf_bar(session_htf_bars[htf_ptr], global_idx)
                    htf_ptr += 1

                if active_setup is None:
                    continue

                # Ensure LTF bar started at or after HTF setup confirmation and permitted_entry_start
                if ltf_open_ts < active_setup["setup_confirmed_time"]:
                    continue
                if ltf_open_dt.time() < effective_entry_start:
                    continue

                setup_dir = active_setup["direction"]
                setup_conf_ts = active_setup["setup_confirmed_time"]
                setup_conf_str = datetime.fromtimestamp(setup_conf_ts, tz=timezone.utc).astimezone(IST).strftime("%H:%M")

                # Check entry window cutoff
                if ltf_close_tod > entry_end_time:
                    self.skipped_setups.append(
                        SkippedSetup(
                            global_idx,
                            ltf_open_ts,
                            symbol,
                            setup_dir,
                            float(lc["close"]),
                            orl if setup_dir == "LONG" else orh,
                            0.0,
                            "PAST_ENTRY_CUTOFF",
                            f"HTF {setup_dir} setup from {setup_conf_str} did not confirm before permitted entry cutoff {entry_end_time.strftime('%H:%M')}.",
                            session_date,
                        )
                    )
                    active_setup = None
                    break

                active_setup["ltf_bars_elapsed"] += 1
                bars_elapsed = active_setup["ltf_bars_elapsed"]

                # Check optional max_setup_age_minutes
                if max_setup_age_minutes is not None and max_setup_age_minutes > 0:
                    age_mins = (ltf_close_ts - setup_conf_ts) / 60.0
                    if age_mins > max_setup_age_minutes:
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx,
                                ltf_open_ts,
                                symbol,
                                setup_dir,
                                float(lc["close"]),
                                orl if setup_dir == "LONG" else orh,
                                0.0,
                                "SETUP_EXPIRED_STALE",
                                f"HTF {setup_dir} setup from {setup_conf_str} expired: age {age_mins:.1f}m > max_setup_age_minutes {max_setup_age_minutes:.1f}m.",
                                session_date,
                            )
                        )
                        active_setup = None
                        continue

                lc_open = float(lc["open"])
                lc_high = float(lc["high"])
                lc_low = float(lc["low"])
                lc_close = float(lc["close"])

                # 2. Check LTF directional invalidation before confirmation
                if ltf_invalidation_mode == "or_midpoint":
                    if setup_dir == "LONG" and lc_close < or_mid:
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx,
                                ltf_open_ts,
                                symbol,
                                "LONG",
                                lc_close,
                                orl,
                                abs(lc_close - orl),
                                "LTF_INVALIDATED_DEEP_RETURN_TO_RANGE",
                                f"HTF LONG setup from {setup_conf_str} invalidated: {entry_tf} candle closed at {lc_close:.2f} below OR midpoint {or_mid:.2f}.",
                                session_date,
                            )
                        )
                        active_setup = None
                        continue
                    elif setup_dir == "SHORT" and lc_close > or_mid:
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx,
                                ltf_open_ts,
                                symbol,
                                "SHORT",
                                lc_close,
                                orh,
                                abs(orh - lc_close),
                                "LTF_INVALIDATED_DEEP_RETURN_TO_RANGE",
                                f"HTF SHORT setup from {setup_conf_str} invalidated: {entry_tf} candle closed at {lc_close:.2f} above OR midpoint {or_mid:.2f}.",
                                session_date,
                            )
                        )
                        active_setup = None
                        continue
                elif ltf_invalidation_mode == "or_boundary":
                    if setup_dir == "LONG" and lc_close <= orh:
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx,
                                ltf_open_ts,
                                symbol,
                                "LONG",
                                lc_close,
                                orl,
                                abs(lc_close - orl),
                                "LTF_INVALIDATED_RETURNED_TO_RANGE",
                                f"HTF LONG setup from {setup_conf_str} invalidated: {entry_tf} candle closed at {lc_close:.2f} back inside/below ORH {orh:.2f}.",
                                session_date,
                            )
                        )
                        active_setup = None
                        continue
                    elif setup_dir == "SHORT" and lc_close >= orl:
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx,
                                ltf_open_ts,
                                symbol,
                                "SHORT",
                                lc_close,
                                orh,
                                abs(orh - lc_close),
                                "LTF_INVALIDATED_RETURNED_TO_RANGE",
                                f"HTF SHORT setup from {setup_conf_str} invalidated: {entry_tf} candle closed at {lc_close:.2f} back inside/above ORL {orl:.2f}.",
                                session_date,
                            )
                        )
                        active_setup = None
                        continue

                # 2b. Bounded Retest Zone & Separate-Candle Retest Validation
                if is_retest_mode:
                    if setup_dir == "LONG":
                        # Bounded retest zone around ORH: [orh - retest_tol, orh + retest_tol]
                        if lc_low < orh - retest_tol or lc_close < orh - retest_tol:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    global_idx,
                                    ltf_open_ts,
                                    symbol,
                                    "LONG",
                                    lc_close,
                                    orl,
                                    abs(lc_close - orl),
                                    "RETEST_BREACHED_BOUNDED_ZONE",
                                    f"HTF LONG setup from {setup_conf_str} invalidated: {entry_tf} low {lc_low:.2f} breached bounded retest zone floor {orh - retest_tol:.2f} (ORH {orh:.2f} - {retest_tol:.2f}).",
                                    session_date,
                                )
                            )
                            active_setup = None
                            continue
                        if not active_setup["retest_touched"] and lc_low <= orh + retest_tol:
                            active_setup["retest_touched"] = True
                            active_setup["retest_bar_time"] = ltf_open_ts
                    else:  # SHORT
                        # Bounded retest zone around ORL: [orl - retest_tol, orl + retest_tol]
                        if lc_high > orl + retest_tol or lc_close > orl + retest_tol:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    global_idx,
                                    ltf_open_ts,
                                    symbol,
                                    "SHORT",
                                    lc_close,
                                    orh,
                                    abs(orh - lc_close),
                                    "RETEST_BREACHED_BOUNDED_ZONE",
                                    f"HTF SHORT setup from {setup_conf_str} invalidated: {entry_tf} high {lc_high:.2f} breached bounded retest zone ceiling {orl + retest_tol:.2f} (ORL {orl:.2f} + {retest_tol:.2f}).",
                                    session_date,
                                )
                            )
                            active_setup = None
                            continue
                        if not active_setup["retest_touched"] and lc_high >= orl - retest_tol:
                            active_setup["retest_touched"] = True
                            active_setup["retest_bar_time"] = ltf_open_ts

                # 3. Evaluate LTF Confirmation (including Contiguous Previous LTF Extreme Break)
                prev_lc = day_entry[day_pos - 1][1] if day_pos > 0 else None
                has_contiguous_prev_ltf = (
                    prev_lc is not None
                    and (ltf_open_ts - int(prev_lc["time"])) == entry_min * 60
                )
                prev_ltf_high = float(prev_lc["high"]) if has_contiguous_prev_ltf and prev_lc is not None else None
                prev_ltf_low = float(prev_lc["low"]) if has_contiguous_prev_ltf and prev_lc is not None else None
                prev_ltf_close = float(prev_lc["close"]) if has_contiguous_prev_ltf and prev_lc is not None else None

                # Retest touch and breakout reclaim must occur on separate completed LTF candles
                retest_ok = (
                    True
                    if not is_retest_mode
                    else (
                        bool(active_setup["retest_touched"])
                        and active_setup["retest_bar_time"] is not None
                        and ltf_open_ts > int(active_setup["retest_bar_time"])
                    )
                )

                is_confirmed = False
                if setup_dir == "LONG":
                    base_bullish = retest_ok and lc_close > upper_trigger and lc_close > lc_open
                    if base_bullish:
                        if req_prev_extreme:
                            if not has_contiguous_prev_ltf:
                                active_setup["missing_prev_ltf_candle"] = True
                                active_setup["failed_prev_extreme_note"] = (
                                    f"Missing or non-contiguous previous {entry_tf} candle prior to {ltf_open_dt.strftime('%H:%M')} IST."
                                )
                                self.skipped_setups.append(
                                    SkippedSetup(
                                        global_idx,
                                        ltf_open_ts,
                                        symbol,
                                        "LONG",
                                        lc_close,
                                        orl,
                                        0.0,
                                        "MISSING_PREV_LTF_CANDLE",
                                        active_setup["failed_prev_extreme_note"],
                                        session_date,
                                    )
                                )
                            else:
                                ref_val = prev_ltf_close if prev_break_ref == "close" else prev_ltf_high
                                if ref_val is not None and lc_close > ref_val:
                                    is_confirmed = True
                                else:
                                    active_setup["failed_prev_extreme_note"] = (
                                        f"LTF close {lc_close:.2f} did not break previous {entry_tf} "
                                        f"{'close' if prev_break_ref == 'close' else 'high'} ({ref_val:.2f})."
                                    )
                        else:
                            is_confirmed = True
                else:  # SHORT
                    base_bearish = retest_ok and lc_close < lower_trigger and lc_close < lc_open
                    if base_bearish:
                        if req_prev_extreme:
                            if not has_contiguous_prev_ltf:
                                active_setup["missing_prev_ltf_candle"] = True
                                active_setup["failed_prev_extreme_note"] = (
                                    f"Missing or non-contiguous previous {entry_tf} candle prior to {ltf_open_dt.strftime('%H:%M')} IST."
                                )
                                self.skipped_setups.append(
                                    SkippedSetup(
                                        global_idx,
                                        ltf_open_ts,
                                        symbol,
                                        "SHORT",
                                        lc_close,
                                        orh,
                                        0.0,
                                        "MISSING_PREV_LTF_CANDLE",
                                        active_setup["failed_prev_extreme_note"],
                                        session_date,
                                    )
                                )
                            else:
                                ref_val = prev_ltf_close if prev_break_ref == "close" else prev_ltf_low
                                if ref_val is not None and lc_close < ref_val:
                                    is_confirmed = True
                                else:
                                    active_setup["failed_prev_extreme_note"] = (
                                        f"LTF close {lc_close:.2f} did not break below previous {entry_tf} "
                                        f"{'close' if prev_break_ref == 'close' else 'low'} ({ref_val:.2f})."
                                    )
                        else:
                            is_confirmed = True

                if not is_confirmed:
                    # Check setup expiry after max_confirm_bars LTF candles
                    if max_confirm_bars > 0 and bars_elapsed >= max_confirm_bars:
                        extra_note = f" ({active_setup['failed_prev_extreme_note']})" if active_setup.get("failed_prev_extreme_note") else ""
                        if active_setup.get("missing_prev_ltf_candle"):
                            reason_code = "MISSING_PREV_LTF_CANDLE"
                        elif active_setup.get("failed_prev_extreme_note"):
                            reason_code = "LTF_CONFIRMATION_FAILED_PREV_EXTREME"
                        else:
                            reason_code = "SETUP_EXPIRED_STALE"
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx,
                                ltf_open_ts,
                                symbol,
                                setup_dir,
                                lc_close,
                                orl if setup_dir == "LONG" else orh,
                                0.0,
                                reason_code,
                                f"HTF {setup_dir} setup from {setup_conf_str} expired after {bars_elapsed} {entry_tf} bars (max_confirm_bars={max_confirm_bars}) without valid confirmation.{extra_note}",
                                session_date,
                            )
                        )
                        active_setup = None
                    continue

                # Confirmed LTF breakout candidate!
                self.raw_breakout_candidates_count += 1
                ext_dist = (lc_close - orh) if setup_dir == "LONG" else (orl - lc_close)
                cur_atr = atr_vals[global_idx] if global_idx < len(atr_vals) else 0.0

                # 4. Extension Protection (Points + ATR Multiplier)
                if max_ext_pts > 0 and ext_dist > max_ext_pts:
                    self.skipped_setups.append(
                        SkippedSetup(
                            global_idx,
                            ltf_open_ts,
                            symbol,
                            setup_dir,
                            lc_close,
                            orl if setup_dir == "LONG" else orh,
                            ext_dist,
                            "OVEREXTENDED_BREAKOUT",
                            f"Confirmation close {lc_close:.2f} is {ext_dist:.2f} pts beyond OR boundary, exceeding limit {max_ext_pts:.2f} pts.",
                            session_date,
                        )
                    )
                    active_setup = None
                    continue

                if max_ext_atr_mult > 0 and cur_atr > 0:
                    max_atr_dist = max_ext_atr_mult * cur_atr
                    if ext_dist > max_atr_dist:
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx,
                                ltf_open_ts,
                                symbol,
                                setup_dir,
                                lc_close,
                                orl if setup_dir == "LONG" else orh,
                                ext_dist,
                                "OVEREXTENDED_BREAKOUT",
                                f"Confirmation close {lc_close:.2f} is {ext_dist:.2f} pts beyond OR boundary, exceeding {max_ext_atr_mult:.2f}x ATR ({max_atr_dist:.2f} pts, ATR={cur_atr:.2f}).",
                                session_date,
                            )
                        )
                        active_setup = None
                        continue

                # 5. Structural Stop Loss Calculation & Stop Distance Validation
                sc = active_setup["setup_candle"]
                if setup_dir == "LONG":
                    if sl_mode == "or_midpoint":
                        initial_sl = or_mid - stop_buffer
                    elif sl_mode == "htf_setup_candle_low_high":
                        initial_sl = float(sc["low"]) - stop_buffer
                    elif sl_mode == "fixed_points":
                        initial_sl = lc_close - fixed_stop_pts
                    else:  # "or_opposite"
                        initial_sl = orl - stop_buffer
                    stop_dist = lc_close - initial_sl
                else:
                    if sl_mode == "or_midpoint":
                        initial_sl = or_mid + stop_buffer
                    elif sl_mode == "htf_setup_candle_low_high":
                        initial_sl = float(sc["high"]) + stop_buffer
                    elif sl_mode == "fixed_points":
                        initial_sl = lc_close + fixed_stop_pts
                    else:  # "or_opposite"
                        initial_sl = orh + stop_buffer
                    stop_dist = initial_sl - lc_close

                if stop_dist < min_stop_pts:
                    self.skipped_setups.append(
                        SkippedSetup(
                            global_idx,
                            ltf_open_ts,
                            symbol,
                            setup_dir,
                            lc_close,
                            initial_sl,
                            stop_dist,
                            "STOP_TOO_TIGHT",
                            f"Stop distance {stop_dist:.2f} pts < min_stop_distance_points {min_stop_pts:.2f} pts.",
                            session_date,
                        )
                    )
                    active_setup = None
                    continue

                if max_stop_pts > 0 and stop_dist > max_stop_pts:
                    self.skipped_setups.append(
                        SkippedSetup(
                            global_idx,
                            ltf_open_ts,
                            symbol,
                            setup_dir,
                            lc_close,
                            initial_sl,
                            stop_dist,
                            "EXCEEDS_MAX_STOP_DISTANCE",
                            f"Structural stop distance {stop_dist:.2f} pts exceeds maximum allowed {max_stop_pts:.2f} pts.",
                            session_date,
                        )
                    )
                    active_setup = None
                    continue

                tgt = (
                    round(lc_close + stop_dist * rr_ratio, 2)
                    if setup_dir == "LONG"
                    else round(lc_close - stop_dist * rr_ratio, 2)
                )

                diagnostics = {
                    "strategy_version": "orb_version2.2",
                    "setup_timeframe": setup_tf,
                    "entry_timeframe": entry_tf,
                    "htf_candle_open_time": active_setup["setup_open_time"],
                    "htf_candle_close_time": setup_conf_ts,
                    "htf_candle_ohlc": {
                        "open": round(float(sc["open"]), 2),
                        "high": round(float(sc["high"]), 2),
                        "low": round(float(sc["low"]), 2),
                        "close": round(float(sc["close"]), 2),
                    },
                    "orb_high": round(orh, 2),
                    "orb_low": round(orl, 2),
                    "orb_mid": round(or_mid, 2),
                    "orb_width": round(or_width, 2),
                    "breakout_buffer_points": round(buffer_pts, 2),
                    "ltf_confirmation_candle_open_time": ltf_open_ts,
                    "ltf_confirmation_candle_close_time": ltf_close_ts,
                    "ltf_confirmation_candle_ohlc": {
                        "open": round(lc_open, 2),
                        "high": round(lc_high, 2),
                        "low": round(lc_low, 2),
                        "close": round(lc_close, 2),
                    },
                    "prev_ltf_high": round(prev_ltf_high, 2) if prev_ltf_high is not None else None,
                    "prev_ltf_low": round(prev_ltf_low, 2) if prev_ltf_low is not None else None,
                    "prev_ltf_close": round(prev_ltf_close, 2) if prev_ltf_close is not None else None,
                    "prev_ltf_extreme_cleared": True,
                    "setup_to_entry_delay_bars": bars_elapsed,
                    "setup_to_entry_delay_minutes": round((ltf_close_ts - setup_conf_ts) / 60.0, 1),
                    "extension_points": round(ext_dist, 2),
                    "atr_at_confirmation": round(cur_atr, 2),
                    "invalidation_status": "VALID_CHRONOLOGICAL_CONFIRMATION",
                }

                prev_ref_str = (
                    f", > prev {entry_tf} high {prev_ltf_high:.2f}"
                    if setup_dir == "LONG" and prev_ltf_high is not None
                    else (
                        f", < prev {entry_tf} low {prev_ltf_low:.2f}"
                        if setup_dir == "SHORT" and prev_ltf_low is not None
                        else ""
                    )
                )

                signals.append(
                    Signal(
                        candle_index=global_idx,
                        candle_time=ltf_open_ts,
                        symbol=symbol,
                        direction=setup_dir,
                        entry_price=round(lc_close, 2),
                        stop_loss=round(initial_sl, 2),
                        target=tgt,
                        reason=f"ORB-v2.2 MTF {setup_dir} ({setup_tf} Setup @ {setup_conf_str} / {entry_tf} Confirm{prev_ref_str})",
                        session_date=session_date,
                        orb_high=round(orh, 2),
                        orb_low=round(orl, 2),
                        breakout_buffer=buffer_pts,
                        entry_extension=round(ext_dist, 2),
                        atr_value=round(cur_atr, 2),
                        stop_loss_mode=sl_mode,
                        setup_candle_time=active_setup["setup_open_time"],
                        setup_confirmed_time=setup_conf_ts,
                        setup_timeframe=setup_tf,
                        confirmation_timeframe=entry_tf,
                        diagnostics=diagnostics,
                    )
                )
                trades_today += 1
                active_setup = None

            # If a setup remained pending at the end of the session's LTF stream without confirming
            if active_setup is not None and trades_today < max_trades:
                last_idx, last_c = day_entry[-1]
                setup_dir = active_setup["direction"]
                setup_conf_str = datetime.fromtimestamp(
                    active_setup["setup_confirmed_time"], tz=timezone.utc
                ).astimezone(IST).strftime("%H:%M")
                extra_note = f" ({active_setup['failed_prev_extreme_note']})" if active_setup.get("failed_prev_extreme_note") else ""
                self.skipped_setups.append(
                    SkippedSetup(
                        last_idx,
                        int(last_c["time"]),
                        symbol,
                        setup_dir,
                        float(last_c["close"]),
                        orl if setup_dir == "LONG" else orh,
                        0.0,
                        "NO_LTF_CONFIRMATION",
                        f"HTF {setup_dir} setup confirmed at {setup_conf_str} but no valid {entry_tf} confirmation occurred before cutoff.{extra_note}",
                        session_date,
                    )
                )
                active_setup = None

        return signals


OrbVersion2Dot2Strategy = OrbVersion2_2Strategy


class _OrbVersion2ResearchBase(OrbVersion2Strategy):
    """Modular research & profit-optimization base built on OrbVersion2Strategy.

    Preserves OrbVersion2Strategy (v0.2) and OrbVersion2_2Strategy (v2.2) untouched as immutable
    baselines while adding configurable quantitative modules for:
    - Volatility-adjusted breakout buffer: B = max(B_min, k * ATR_LTF)
    - Breakout acceptance validation (Version A next-bar open check & Version B hold-candle check)
    - Breakout candle quality (body-to-range ratio & close position within bar range)
    - Price-based Higher-Timeframe / Session EMA trend & slope agreement (zero index volume dependency)
    - Prime session entry-time window filtering (avoiding empirical mid-morning chop zones)
    - Separate-candle bounded Retest-and-Reclaim entry mode
    - Multi-stage MFE profit protection (0.4R protection, BE lock, swing trail, 1R lock via backtester)
    - Full 13-point Trade-Quality Analytics diagnostic trail on every generated signal.
    """

    STRATEGY_VERSION_TAG: str = "orb_version2_research"
    DEFAULT_STRATEGY_LABEL: str = "ORB-v2 Research"

    def __init__(
        self,
        parameters: dict[str, Any] | None = None,
        *,
        strategy_label: str | None = None,
        version_tag: str | None = None,
        preset_overrides: dict[str, Any] | None = None,
    ):
        params: dict[str, Any] = {
            "orb_window_minutes": 15,
            "range_source_timeframe": "1m",
            "setup_timeframe": "15m",
            "entry_timeframe": None,
            "entry_mode": "breakout_confirmation",
            "acceptance_mode": "version_a",  # "version_a" (next-open check) or "version_b" (2nd LTF hold bar)
            "hold_candle_require_buffer": False,
            "hold_max_wick_inside_or_points": None,
            "atr_causality_mode": "strict_completed",  # "strict_completed" (zero look-ahead) or "legacy_open_bar"
            "breakout_buffer_points": 3.0,
            "min_breakout_buffer_points": 3.0,
            "volatility_buffer_atr_mult": 0.0,
            "retest_tolerance_points": 3.0,
            "require_htf_directional_candle": True,
            "require_prev_ltf_extreme_break": True,
            "prev_ltf_break_reference": "high_low",
            "prev_ltf_break_atr_mult": 0.0,
            "min_body_to_range_ratio": 0.0,
            "min_close_position_pct": 0.0,
            "max_confirm_bars": 3,
            "max_setup_age_minutes": None,
            "ltf_invalidation_mode": "or_midpoint",
            "require_next_open_outside_or": True,
            "next_open_check_with_buffer": False,
            "enforce_fill_extension_limit": False,
            "max_entry_gap_points": 0.0,
            "max_entry_gap_atr_mult": 0.0,
            "require_htf_trend_agreement": False,
            "trend_filter_mode": "none",  # "none", "ltf_ema", "completed_htf_ema"
            "htf_ema_alignment": "exchange_clock",  # "exchange_clock" (09:15 NSE 30m) or "orb_anchored" (09:30 setup buckets)
            "ema_fast_period": 9,
            "ema_slow_period": 21,
            "blocked_entry_windows": [],
            "allowed_entry_windows": [],
            "stop_loss_mode": "or_opposite",
            "structural_stop_buffer": 2.0,
            "fixed_stop_points": 35.0,
            "atr_stop_mult": 1.5,
            "hybrid_min_atr_mult": 1.0,
            "hybrid_max_atr_mult": 1.75,
            "min_stop_distance_points": 8.0,
            "max_stop_distance_points": 150.0,
            "max_entry_extension_points": 50.0,
            "max_entry_extension_atr_mult": 2.5,
            "atr_period": 14,
            "min_or_width_points": 0.0,
            "max_or_width_points": 0.0,
            "min_or_atr_ratio": 0.0,
            "max_or_atr_ratio": 0.0,
            "risk_reward_ratio": 2.0,
            "permitted_entry_start": "09:30",
            "permitted_entry_end": "11:30",
            "intraday_squareoff_time": "15:15",
            "max_trades_per_day": 1,
            "max_consecutive_losses": 2,
            "max_daily_loss": 15000.0,
            "direction": "BOTH",
            "continuation_mode": "none",  # "none", "mfe_only", "structural_hold", "hold_protects_consolidation", "require_both_mfe_and_hold", "require_mfe_and_new_extreme"
            "continuation_window_bars": 2,
            "continuation_min_mfe_r": 0.20,
            "continuation_hold_buffer_points": 0.0,
            "enable_profit_protection": False,
            "enable_protect_stage_risk_cut": True,
            "enable_protect_stage_breakeven": True,
            "enable_protect_stage_swing_trail": True,
            "enable_protect_stage_profit_lock": True,
            "profit_protect_activation_r": 0.40,
            "profit_protect_stop_r": -0.45,
            "profit_protect_breakeven_r": 0.75,
            "profit_protect_be_offset_points": 2.0,
            "swing_trail_activation_r": 0.90,
            "swing_trail_floor_r": 0.25,
            "profit_lock_1r_trigger": 1.00,
            "profit_lock_1r_floor": 0.50,
            "enable_ltf_swing_trail": False,
        }
        if preset_overrides:
            params.update(preset_overrides)
        if parameters:
            params.update(parameters)

        setup_tf, entry_tf = OrbVersion2_2Strategy.validate_mtf_timeframes(
            params.get("setup_timeframe", "15m"),
            params.get("entry_timeframe"),
        )
        params["setup_timeframe"] = setup_tf
        params["entry_timeframe"] = entry_tf

        super().__init__(params)
        self.name = strategy_label or self.DEFAULT_STRATEGY_LABEL
        self.version_tag = version_tag or self.STRATEGY_VERSION_TAG
        self.raw_htf_setups_count = 0
        self.raw_breakout_candidates_count = 0
        self.rejected_candidates: list[dict[str, Any]] = []
        self.reject_invalid_fill_stop = True

    @staticmethod
    def _calc_causal_ema(closes: list[float], period: int) -> list[float]:
        if not closes:
            return []
        p = max(1, int(period))
        ema = [0.0] * len(closes)
        mult = 2.0 / (p + 1.0)
        running_sum = 0.0
        for i, val in enumerate(closes):
            if i < p:
                running_sum += val
                ema[i] = running_sum / (i + 1)
            else:
                ema[i] = (val - ema[i - 1]) * mult + ema[i - 1]
        return ema

    @staticmethod
    def _parse_blocked_windows(raw_windows: Any) -> list[tuple[time, time]]:
        parsed: list[tuple[time, time]] = []
        if not raw_windows or not isinstance(raw_windows, (list, tuple)):
            return parsed
        for item in raw_windows:
            if isinstance(item, str) and "-" in item:
                parts = item.split("-", 1)
                try:
                    s_h, s_m = [int(x.strip()) for x in parts[0].split(":")]
                    e_h, e_m = [int(x.strip()) for x in parts[1].split(":")]
                    parsed.append((time(s_h, s_m), time(e_h, e_m)))
                except Exception:
                    continue
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                try:
                    s_h, s_m = [int(x.strip()) for x in str(item[0]).split(":")]
                    e_h, e_m = [int(x.strip()) for x in str(item[1]).split(":")]
                    parsed.append((time(s_h, s_m), time(e_h, e_m)))
                except Exception:
                    continue
        return parsed

    def generate_signals(
        self,
        candles: list[dict[str, Any]],
        symbol: str,
        previous_session_candles: list[dict[str, Any]] | None = None,
        setup_candles: list[dict[str, Any]] | None = None,
        range_candles: list[dict[str, Any]] | None = None,
    ) -> list[Signal]:
        return self._run_research_mtf(
            setup_candles=setup_candles,
            entry_candles=candles,
            range_candles=range_candles,
            symbol=symbol,
            previous_session_candles=previous_session_candles,
        )

    def generate_multi_timeframe_signals(
        self,
        setup_candles: list[dict[str, Any]],
        entry_candles: list[dict[str, Any]],
        range_candles: list[dict[str, Any]] | None = None,
        symbol: str = "NIFTY 50",
        previous_session_candles: list[dict[str, Any]] | None = None,
    ) -> list[Signal]:
        return self._run_research_mtf(
            setup_candles=setup_candles,
            entry_candles=entry_candles,
            range_candles=range_candles,
            symbol=symbol,
            previous_session_candles=previous_session_candles,
        )

    def _run_research_mtf(
        self,
        setup_candles: list[dict[str, Any]] | None,
        entry_candles: list[dict[str, Any]],
        range_candles: list[dict[str, Any]] | None,
        symbol: str,
        previous_session_candles: list[dict[str, Any]] | None = None,
    ) -> list[Signal]:
        self.skipped_setups = []
        self.rejected_candidates = []
        self.raw_breakout_candidates_count = 0
        self.raw_htf_setups_count = 0

        if not entry_candles:
            return []

        setup_tf, entry_tf = OrbVersion2_2Strategy.validate_mtf_timeframes(
            self.parameters.get("setup_timeframe", "15m"),
            self.parameters.get("entry_timeframe"),
        )
        setup_min = TF_MINUTES[setup_tf]
        entry_min = TF_MINUTES[entry_tf]
        orb_window_minutes = int(self.parameters.get("orb_window_minutes", 15))

        # 1. Complete Stream & Timeframe Integrity Verification
        entry_stream_err = OrbVersion2_2Strategy._validate_stream_integrity(
            entry_candles,
            expected_min=entry_min,
            stream_kind="ENTRY",
            tf_label=entry_tf,
            symbol=symbol,
        )
        if entry_stream_err is not None:
            self.skipped_setups.append(entry_stream_err)
            return []

        if setup_candles is not None:
            if not setup_candles:
                return []
            setup_stream_err = OrbVersion2_2Strategy._validate_stream_integrity(
                setup_candles,
                expected_min=setup_min,
                stream_kind="SETUP",
                tf_label=setup_tf,
                symbol=symbol,
            )
            if setup_stream_err is not None:
                self.skipped_setups.append(setup_stream_err)
                return []

        if range_candles:
            inferred_r_min = OrbVersion2_2Strategy._infer_stream_interval_minutes(range_candles) or 1
            range_stream_err = OrbVersion2_2Strategy._validate_stream_integrity(
                range_candles,
                expected_min=inferred_r_min,
                stream_kind="RANGE",
                tf_label=f"{inferred_r_min}m",
                symbol=symbol,
            )
            if range_stream_err is not None:
                self.skipped_setups.append(range_stream_err)
                return []

        open_minutes_total = 9 * 60 + 15 + orb_window_minutes
        orb_end_time = time(open_minutes_total // 60, open_minutes_total % 60)
        orb_end_mins = orb_end_time.hour * 60 + orb_end_time.minute

        start_parts = [int(p) for p in str(self.parameters.get("permitted_entry_start", "09:30")).split(":")]
        entry_start_time = time(start_parts[0], start_parts[1])
        effective_entry_start = max(orb_end_time, entry_start_time)

        end_parts = [int(p) for p in str(self.parameters.get("permitted_entry_end", "11:30")).split(":")]
        entry_end_time = time(end_parts[0], end_parts[1])

        def _fparam(key: str, default: float) -> float:
            v = self.parameters.get(key, default)
            return float(v) if v is not None else default

        def _iparam(key: str, default: int) -> int:
            v = self.parameters.get(key, default)
            return int(v) if v is not None else default

        base_buffer_pts = _fparam("breakout_buffer_points", 3.0)
        min_buffer_pts = _fparam("min_breakout_buffer_points", base_buffer_pts)
        vol_buffer_mult = _fparam("volatility_buffer_atr_mult", 0.0)
        atr_causality_mode = str(self.parameters.get("atr_causality_mode") or "strict_completed").lower()

        entry_mode = str(self.parameters.get("entry_mode") or "breakout_confirmation").lower()
        is_retest_mode = entry_mode in ("retest_confirmation", "breakout_retest", "retest_and_reclaim")
        acceptance_mode = str(self.parameters.get("acceptance_mode") or "version_a").lower()
        require_hold_candle = acceptance_mode in ("version_b", "version_b_hold_candle", "two_bar_acceptance")
        hold_require_buf = bool(self.parameters.get("hold_candle_require_buffer", False))

        retest_tol = _fparam("retest_tolerance_points", 3.0)
        raw_hold_wick_tol = self.parameters.get("hold_max_wick_inside_or_points")
        hold_wick_tol = float(raw_hold_wick_tol) if raw_hold_wick_tol is not None else retest_tol
        retest_win_bars = _iparam("retest_window_bars", 6)
        req_htf_dir = bool(self.parameters.get("require_htf_directional_candle", True))
        req_prev_extreme = bool(self.parameters.get("require_prev_ltf_extreme_break", True))
        prev_break_ref = str(self.parameters.get("prev_ltf_break_reference") or "high_low").lower()
        prev_break_atr_mult = _fparam("prev_ltf_break_atr_mult", 0.0)
        min_body_ratio = _fparam("min_body_to_range_ratio", 0.0)
        min_close_pos = _fparam("min_close_position_pct", 0.0)

        max_confirm_bars = _iparam("max_confirm_bars", 3)
        max_setup_age_param = self.parameters.get("max_setup_age_minutes")
        max_setup_age_minutes = float(max_setup_age_param) if max_setup_age_param is not None else None
        ltf_invalidation_mode = str(self.parameters.get("ltf_invalidation_mode") or "or_midpoint").lower()

        req_htf_trend = bool(self.parameters.get("require_htf_trend_agreement", False))
        raw_trend_mode = str(self.parameters.get("trend_filter_mode") or "none").lower()
        if raw_trend_mode in ("ltf_ema", "completed_htf_ema"):
            trend_filter_mode = raw_trend_mode
        elif req_htf_trend:
            trend_filter_mode = "ltf_ema"
        else:
            trend_filter_mode = "none"

        raw_htf_ema_align = str(self.parameters.get("htf_ema_alignment") or "exchange_clock").lower()
        htf_ema_alignment = (
            "orb_anchored"
            if raw_htf_ema_align in ("orb_anchored", "orb_end", "09:30", "setup_aligned")
            else "exchange_clock"
        )

        ema_fast_period = _iparam("ema_fast_period", 9)
        ema_slow_period = _iparam("ema_slow_period", 21)
        blocked_windows = self._parse_blocked_windows(self.parameters.get("blocked_entry_windows"))
        allowed_windows = self._parse_blocked_windows(self.parameters.get("allowed_entry_windows"))

        sl_mode = str(self.parameters.get("stop_loss_mode") or "or_opposite").lower()
        stop_buffer = _fparam("structural_stop_buffer", 2.0)
        fixed_stop_pts = _fparam("fixed_stop_points", 35.0)
        atr_stop_mult = _fparam("atr_stop_mult", 1.5)
        hybrid_min_atr_mult = _fparam("hybrid_min_atr_mult", 1.0)
        hybrid_max_atr_mult = _fparam("hybrid_max_atr_mult", 1.75)
        min_stop_pts = _fparam("min_stop_distance_points", 8.0)
        max_stop_pts = _fparam("max_stop_distance_points", 150.0)
        max_ext_pts = _fparam("max_entry_extension_points", 50.0)
        max_ext_atr_mult = _fparam(
            "max_entry_extension_atr_mult",
            0.0 if ("max_entry_extension_atr_mult" in self.parameters and self.parameters["max_entry_extension_atr_mult"] is None) else 2.5,
        )
        atr_period = _iparam("atr_period", 14)
        min_or_width = _fparam("min_or_width_points", 0.0)
        max_or_width = _fparam("max_or_width_points", 0.0)
        min_or_atr = _fparam("min_or_atr_ratio", 0.0)
        max_or_atr = _fparam("max_or_atr_ratio", 0.0)
        rr_ratio = _fparam("risk_reward_ratio", 2.0)
        max_trades = _iparam("max_trades_per_day", 1)
        direction_mode = str(self.parameters.get("direction") or "BOTH").upper()

        atr_vals = calculate_atr(entry_candles, atr_period)
        ltf_close_times = [int(c["time"]) + entry_min * 60 for c in entry_candles]

        def _causal_atr_at(decision_ts: int, legacy_idx: int | None = None) -> tuple[float, int | None]:
            if atr_causality_mode == "legacy_open_bar" and legacy_idx is not None and 0 <= legacy_idx < len(atr_vals):
                return float(atr_vals[legacy_idx]), ltf_close_times[legacy_idx]
            k = bisect_right(ltf_close_times, decision_ts) - 1
            if k >= 0:
                return float(atr_vals[k]), ltf_close_times[k]
            return 0.0, None

        closes_list = [float(c["close"]) for c in entry_candles]
        ema_fast_vals = self._calc_causal_ema(closes_list, ema_fast_period)
        ema_slow_vals = self._calc_causal_ema(closes_list, ema_slow_period)

        entry_by_date: dict[date, list[tuple[int, dict[str, Any]]]] = {}
        for idx, c in enumerate(entry_candles):
            dt = datetime.fromtimestamp(c["time"], tz=timezone.utc).astimezone(IST)
            entry_by_date.setdefault(dt.date(), []).append((idx, c))

        setup_by_date: dict[date, list[dict[str, Any]]] = {}
        if setup_candles is not None:
            for sc in setup_candles:
                dt = datetime.fromtimestamp(sc["time"], tz=timezone.utc).astimezone(IST)
                setup_by_date.setdefault(dt.date(), []).append(sc)

        # Build completed-HTF EMA stream (strictly causal: evaluated only where close_time <= ltf_close_ts).
        # Supports two explicit, deterministic alignments:
        # 1. "exchange_clock" (default): NSE 09:15-anchored HTF buckets (09:15-09:45, 09:45-10:15, ..., 15:15-15:30),
        #    synthesizing identical buckets + 15:15-15:30 close stub when setup_candles is None.
        # 2. "orb_anchored": 09:30-anchored HTF setup buckets (09:30-10:00, 10:00-10:30, ..., 15:00-15:30),
        #    matching session_htf_bars 1:1 whether setup_candles is passed or synthesized from entry_candles.
        htf_ema_bars: list[dict[str, Any]] = []
        all_ema_dates = sorted(set(entry_by_date.keys()) | set(setup_by_date.keys()))
        for s_date in all_ema_dates:
            day_sc = sorted(setup_by_date.get(s_date, []), key=lambda x: int(x["time"]))
            day_lc = entry_by_date.get(s_date, [])
            close_1530_ts = int(datetime.combine(s_date, time(15, 30), tzinfo=IST).timestamp())
            if htf_ema_alignment == "orb_anchored":
                if day_lc:
                    post_or_sc: list[dict[str, Any]] = []
                    sc_aligned = bool(day_sc)
                    for sc in day_sc:
                        sc_open_ts = int(sc["time"])
                        sc_open_dt = datetime.fromtimestamp(sc_open_ts, tz=timezone.utc).astimezone(IST)
                        if sc_open_dt.time() < orb_end_time:
                            continue
                        sc_open_mins = sc_open_dt.hour * 60 + sc_open_dt.minute
                        if (sc_open_mins - orb_end_mins) % setup_min != 0:
                            sc_aligned = False
                            break
                        post_or_sc.append({
                            "time": sc_open_ts,
                            "close_time": sc_open_ts + setup_min * 60,
                            "close": float(sc["close"]),
                        })
                    if sc_aligned and post_or_sc:
                        htf_ema_bars.extend(post_or_sc)
                    else:
                        synth_bars = OrbVersion2_2Strategy._synthesize_htf_from_ltf(
                            day_lc, setup_min, entry_min, orb_end_time
                        )
                        for sb in synth_bars:
                            htf_ema_bars.append({
                                "time": int(sb["time"]),
                                "close_time": int(sb["close_time"]),
                                "close": float(sb["close"]),
                            })
                elif day_sc:
                    for sc in day_sc:
                        sc_open_ts = int(sc["time"])
                        sc_open_dt = datetime.fromtimestamp(sc_open_ts, tz=timezone.utc).astimezone(IST)
                        sc_close_ts = (
                            min(sc_open_ts + setup_min * 60, close_1530_ts)
                            if time(9, 15) <= sc_open_dt.time() < time(15, 30)
                            else sc_open_ts + setup_min * 60
                        )
                        htf_ema_bars.append({
                            "time": sc_open_ts,
                            "close_time": sc_close_ts,
                            "close": float(sc["close"]),
                        })
            else:
                if day_sc:
                    for sc in day_sc:
                        sc_open_ts = int(sc["time"])
                        sc_open_dt = datetime.fromtimestamp(sc_open_ts, tz=timezone.utc).astimezone(IST)
                        sc_close_ts = (
                            min(sc_open_ts + setup_min * 60, close_1530_ts)
                            if time(9, 15) <= sc_open_dt.time() < time(15, 30)
                            else sc_open_ts + setup_min * 60
                        )
                        htf_ema_bars.append({
                            "time": sc_open_ts,
                            "close_time": sc_close_ts,
                            "close": float(sc["close"]),
                        })
                elif day_lc and setup_min % entry_min == 0:
                    open_0915_mins = 9 * 60 + 15
                    ex_buckets: dict[int, list[dict[str, Any]]] = {}
                    for _, lc_item in day_lc:
                        lc_dt = datetime.fromtimestamp(int(lc_item["time"]), tz=timezone.utc).astimezone(IST)
                        lc_mins = lc_dt.hour * 60 + lc_dt.minute
                        if lc_mins < open_0915_mins or (15 * 60 + 30 <= lc_mins < 18 * 60):
                            continue
                        b_idx = (lc_mins - open_0915_mins) // setup_min
                        ex_buckets.setdefault(b_idx, []).append(lc_item)
                    for b_idx in sorted(ex_buckets.keys()):
                        b_bars = sorted(ex_buckets[b_idx], key=lambda x: int(x["time"]))
                        b_open_mins = open_0915_mins + b_idx * setup_min
                        if b_open_mins >= 24 * 60 or not b_bars:
                            continue
                        b_open_dt = datetime(
                            s_date.year, s_date.month, s_date.day,
                            b_open_mins // 60, b_open_mins % 60, tzinfo=IST,
                        )
                        b_open_ts = int(b_open_dt.timestamp())
                        b_close_ts = (
                            min(b_open_ts + setup_min * 60, close_1530_ts)
                            if b_open_mins < 15 * 60 + 30
                            else b_open_ts + setup_min * 60
                        )
                        htf_ema_bars.append({
                            "time": b_open_ts,
                            "close_time": b_close_ts,
                            "close": float(b_bars[-1]["close"]),
                        })
        htf_ema_close_times = [b["close_time"] for b in htf_ema_bars]
        htf_ema_closes = [b["close"] for b in htf_ema_bars]
        htf_ema_fast_vals = self._calc_causal_ema(htf_ema_closes, ema_fast_period)
        htf_ema_slow_vals = self._calc_causal_ema(htf_ema_closes, ema_slow_period)

        range_by_date: dict[date, list[dict[str, Any]]] = {}
        inferred_range_min: int | None = None
        if range_candles:
            inferred_range_min = OrbVersion2_2Strategy._infer_stream_interval_minutes(range_candles)
            for rc in range_candles:
                dt = datetime.fromtimestamp(rc["time"], tz=timezone.utc).astimezone(IST)
                range_by_date.setdefault(dt.date(), []).append(rc)

        v22_helper = OrbVersion2_2Strategy(
            {"orb_window_minutes": orb_window_minutes, "setup_timeframe": setup_tf, "entry_timeframe": entry_tf}
        )
        signals: list[Signal] = []

        for session_date in sorted(entry_by_date.keys()):
            day_entry = entry_by_date[session_date]
            if not day_entry:
                continue

            if session_date in range_by_date:
                session_range_source = range_by_date[session_date]
                expected_or_step = inferred_range_min
            elif entry_min <= orb_window_minutes:
                session_range_source = [c for _, c in day_entry]
                expected_or_step = entry_min
            else:
                self.skipped_setups.append(
                    SkippedSetup(
                        day_entry[0][0],
                        int(day_entry[0][1]["time"]),
                        symbol,
                        "LONG",
                        float(day_entry[0][1]["open"]),
                        0.0,
                        0.0,
                        "TIMEFRAME_EXCEEDS_ORB_WINDOW",
                        f"Entry candle interval ({entry_min}m) exceeds ORB window ({orb_window_minutes}m) and no range_candles provided.",
                        session_date,
                    )
                )
                continue

            or_info = v22_helper._build_opening_range(
                session_range_source,
                orb_window_minutes=orb_window_minutes,
                expected_step_minutes=expected_or_step,
            )
            if or_info is None:
                self.skipped_setups.append(
                    SkippedSetup(
                        day_entry[0][0],
                        int(day_entry[0][1]["time"]),
                        symbol,
                        "LONG",
                        float(day_entry[0][1]["open"]),
                        0.0,
                        0.0,
                        "MISSING_OPENING_RANGE_DATA",
                        f"Session {session_date} has missing or incomplete opening range candles in [09:15, {orb_end_time.strftime('%H:%M')}) IST.",
                        session_date,
                    )
                )
                continue

            orh = or_info["orh"]
            orl = or_info["orl"]
            or_mid = or_info["or_mid"]
            or_width = or_info["or_width"]

            first_idx = day_entry[0][0]
            orb_end_utc_ts = int(datetime.combine(session_date, orb_end_time, tzinfo=IST).timestamp())
            first_atr, _ = _causal_atr_at(orb_end_utc_ts, legacy_idx=first_idx)

            def _compute_stop_loss(
                dir_str: str,
                ref_close: float,
                cur_atr_val: float,
                setup_candle_dict: dict[str, Any] | None,
            ) -> tuple[float, float]:
                eff_atr = cur_atr_val if cur_atr_val > 0 else fixed_stop_pts
                if dir_str == "LONG":
                    if sl_mode == "or_midpoint":
                        sl_val = or_mid - stop_buffer
                    elif sl_mode == "htf_setup_candle_low_high" and setup_candle_dict is not None:
                        sl_val = float(setup_candle_dict["low"]) - stop_buffer
                    elif sl_mode == "atr":
                        sl_val = ref_close - atr_stop_mult * eff_atr
                    elif sl_mode == "hybrid":
                        d_mid = max(0.0, ref_close - (or_mid - stop_buffer))
                        d_opp = max(d_mid, ref_close - (orl - stop_buffer))
                        atr_floor = hybrid_min_atr_mult * eff_atr
                        atr_cap = hybrid_max_atr_mult * eff_atr if hybrid_max_atr_mult > 0 else d_opp
                        h_dist = min(d_opp, max(d_mid, atr_floor))
                        if hybrid_max_atr_mult > 0:
                            h_dist = min(h_dist, atr_cap)
                        sl_val = ref_close - h_dist
                    elif sl_mode == "fixed_points":
                        sl_val = ref_close - fixed_stop_pts
                    else:
                        sl_val = orl - stop_buffer
                    return sl_val, ref_close - sl_val
                else:
                    if sl_mode == "or_midpoint":
                        sl_val = or_mid + stop_buffer
                    elif sl_mode == "htf_setup_candle_low_high" and setup_candle_dict is not None:
                        sl_val = float(setup_candle_dict["high"]) + stop_buffer
                    elif sl_mode == "atr":
                        sl_val = ref_close + atr_stop_mult * eff_atr
                    elif sl_mode == "hybrid":
                        d_mid = max(0.0, (or_mid + stop_buffer) - ref_close)
                        d_opp = max(d_mid, (orh + stop_buffer) - ref_close)
                        atr_floor = hybrid_min_atr_mult * eff_atr
                        atr_cap = hybrid_max_atr_mult * eff_atr if hybrid_max_atr_mult > 0 else d_opp
                        h_dist = min(d_opp, max(d_mid, atr_floor))
                        if hybrid_max_atr_mult > 0:
                            h_dist = min(h_dist, atr_cap)
                        sl_val = ref_close + h_dist
                    elif sl_mode == "fixed_points":
                        sl_val = ref_close + fixed_stop_pts
                    else:
                        sl_val = orh + stop_buffer
                    return sl_val, sl_val - ref_close

            def _record_rejected_candidate(
                c_idx: int,
                c_open_ts: int,
                c_close_ts: int,
                dir_str: str,
                c_close_val: float,
                reason_str: str,
                cur_atr_val: float,
                eff_buf_val: float,
                b_ratio: float,
                c_pos: float,
                setup_dict: dict[str, Any] | None = None,
                extra_diag: dict[str, Any] | None = None,
            ) -> None:
                sc_dict = setup_dict["setup_candle"] if setup_dict and "setup_candle" in setup_dict else None
                sl_val, s_dist = _compute_stop_loss(dir_str, c_close_val, cur_atr_val, sc_dict)
                c_close_ist = datetime.fromtimestamp(c_close_ts, tz=timezone.utc).astimezone(IST).strftime("%H:%M")
                rec: dict[str, Any] = {
                    "strategy": self.name,
                    "strategy_version": self.version_tag,
                    "stage": "strategy_signal",
                    "rejection_reason": reason_str,
                    "session_date": session_date,
                    "candle_index": c_idx,
                    "candle_time": c_open_ts,
                    "confirmation_close_time": c_close_ts,
                    "confirmation_time_ist": c_close_ist,
                    "symbol": symbol,
                    "direction": dir_str,
                    "confirmation_close": round(c_close_val, 2),
                    "stop_loss": round(sl_val, 2),
                    "stop_distance": round(s_dist, 2),
                    "stop_loss_mode": sl_mode,
                    "risk_reward_ratio": rr_ratio,
                    "orb_high": round(orh, 2),
                    "orb_low": round(orl, 2),
                    "orb_mid": round(or_mid, 2),
                    "orb_width": round(or_width, 2),
                    "breakout_buffer": round(eff_buf_val, 2),
                    "body_to_range_ratio": round(b_ratio, 3),
                    "close_position": round(c_pos, 3),
                    "atr_value": round(cur_atr_val, 2),
                    "setup_confirmed_time": setup_dict["setup_confirmed_time"] if setup_dict else None,
                }
                if extra_diag:
                    rec.update(extra_diag)
                self.rejected_candidates.append(rec)

            if min_or_width > 0 and or_width < min_or_width:
                self.skipped_setups.append(
                    SkippedSetup(
                        first_idx, int(day_entry[0][1]["time"]), symbol, "LONG", orh, orl, or_width,
                        "OR_TOO_NARROW",
                        f"Opening range width {or_width:.2f} pts < min_or_width_points {min_or_width:.2f}.",
                        session_date,
                    )
                )
                continue
            if max_or_width > 0 and or_width > max_or_width:
                self.skipped_setups.append(
                    SkippedSetup(
                        first_idx, int(day_entry[0][1]["time"]), symbol, "LONG", orh, orl, or_width,
                        "OR_TOO_WIDE",
                        f"Opening range width {or_width:.2f} pts > max_or_width_points {max_or_width:.2f}.",
                        session_date,
                    )
                )
                continue
            if first_atr > 0:
                or_atr_ratio = or_width / first_atr
                if min_or_atr > 0 and or_atr_ratio < min_or_atr:
                    self.skipped_setups.append(
                        SkippedSetup(
                            first_idx, int(day_entry[0][1]["time"]), symbol, "LONG", orh, orl, or_width,
                            "OR_TOO_NARROW",
                            f"OR/ATR ratio {or_atr_ratio:.2f} < min_or_atr_ratio {min_or_atr:.2f}.",
                            session_date,
                        )
                    )
                    continue
                if max_or_atr > 0 and or_atr_ratio > max_or_atr:
                    self.skipped_setups.append(
                        SkippedSetup(
                            first_idx, int(day_entry[0][1]["time"]), symbol, "LONG", orh, orl, or_width,
                            "OR_TOO_WIDE",
                            f"OR/ATR ratio {or_atr_ratio:.2f} > max_or_atr_ratio {max_or_atr:.2f}.",
                            session_date,
                        )
                    )
                    continue

            # Build session HTF bars anchored strictly at orb_end_time (09:30 IST) with full bucket validation
            session_htf_bars: list[dict[str, Any]] = []
            if setup_candles is not None:
                explicit_candidates: list[dict[str, Any]] = []
                all_aligned_to_orb_end = True
                for sc in setup_by_date.get(session_date, []):
                    sc_open_ts = int(sc["time"])
                    sc_open_dt = datetime.fromtimestamp(sc_open_ts, tz=timezone.utc).astimezone(IST)
                    if sc_open_dt.time() < orb_end_time:
                        continue
                    sc_open_mins = sc_open_dt.hour * 60 + sc_open_dt.minute
                    if (sc_open_mins - orb_end_mins) % setup_min != 0:
                        all_aligned_to_orb_end = False
                    sc_close_ts = sc_open_ts + setup_min * 60
                    sc_close_dt = datetime.fromtimestamp(sc_close_ts, tz=timezone.utc).astimezone(IST)
                    if sc_close_dt.time() > entry_end_time:
                        continue
                    explicit_candidates.append({
                        "time": sc_open_ts,
                        "close_time": sc_close_ts,
                        "open": float(sc["open"]),
                        "high": float(sc["high"]),
                        "low": float(sc["low"]),
                        "close": float(sc["close"]),
                        "volume": float(sc.get("volume") or 0.0),
                    })
                if all_aligned_to_orb_end and explicit_candidates:
                    session_htf_bars = sorted(explicit_candidates, key=lambda x: x["close_time"])
                else:
                    raw_htf = OrbVersion2_2Strategy._synthesize_htf_from_ltf(day_entry, setup_min, entry_min, orb_end_time)
                    for hc in raw_htf:
                        hc_close_dt = datetime.fromtimestamp(hc["close_time"], tz=timezone.utc).astimezone(IST)
                        if hc_close_dt.time() <= entry_end_time:
                            session_htf_bars.append(hc)
            else:
                raw_htf = OrbVersion2_2Strategy._synthesize_htf_from_ltf(day_entry, setup_min, entry_min, orb_end_time)
                for hc in raw_htf:
                    hc_close_dt = datetime.fromtimestamp(hc["close_time"], tz=timezone.utc).astimezone(IST)
                    if hc_close_dt.time() <= entry_end_time:
                        session_htf_bars.append(hc)

            # Volatility-adjusted session setup buffer: B = max(B_min, k * ATR_LTF)
            session_buffer_pts = (
                max(min_buffer_pts, round(vol_buffer_mult * first_atr, 2))
                if (vol_buffer_mult > 0 and first_atr > 0)
                else base_buffer_pts
            )

            htf_ptr = 0
            active_setup: dict[str, Any] | None = None
            trades_today = 0

            def _process_htf_bar(hc: dict[str, Any], ref_idx: int) -> None:
                nonlocal active_setup
                hc_open = float(hc["open"])
                hc_close = float(hc["close"])
                hc_open_ts = int(hc["time"])
                hc_close_ts = int(hc["close_time"])
                hc_close_str = datetime.fromtimestamp(hc_close_ts, tz=timezone.utc).astimezone(IST).strftime("%H:%M")

                ref_atr, ref_atr_close_ts = _causal_atr_at(hc_close_ts, legacy_idx=ref_idx)
                if ref_atr <= 0 and first_atr > 0:
                    ref_atr = first_atr
                cur_htf_buf = (
                    max(min_buffer_pts, round(vol_buffer_mult * ref_atr, 2))
                    if (vol_buffer_mult > 0 and ref_atr > 0)
                    else session_buffer_pts
                )
                u_trig = orh + cur_htf_buf
                l_trig = orl - cur_htf_buf

                if active_setup is not None:
                    cur_dir = active_setup["direction"]
                    setup_conf_str = datetime.fromtimestamp(
                        active_setup["setup_confirmed_time"], tz=timezone.utc
                    ).astimezone(IST).strftime("%H:%M")
                    if cur_dir == "LONG":
                        if hc_close < l_trig:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    ref_idx, hc_close_ts, symbol, "LONG", hc_close, orl, abs(hc_close - orl),
                                    "SETUP_INVALIDATED_REVERSED",
                                    f"HTF LONG setup from {setup_conf_str} invalidated at {hc_close_str}: subsequent {setup_tf} candle closed below lower trigger {l_trig:.2f}.",
                                    session_date,
                                )
                            )
                            active_setup = None
                        elif hc_close <= orh:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    ref_idx, hc_close_ts, symbol, "LONG", hc_close, orl, abs(hc_close - orl),
                                    "SETUP_INVALIDATED_RETURNED_TO_RANGE",
                                    f"HTF LONG setup from {setup_conf_str} invalidated at {hc_close_str}: subsequent {setup_tf} candle closed back inside/below ORH {orh:.2f}.",
                                    session_date,
                                )
                            )
                            active_setup = None
                    else:
                        if hc_close > u_trig:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    ref_idx, hc_close_ts, symbol, "SHORT", hc_close, orh, abs(orh - hc_close),
                                    "SETUP_INVALIDATED_REVERSED",
                                    f"HTF SHORT setup from {setup_conf_str} invalidated at {hc_close_str}: subsequent {setup_tf} candle closed above upper trigger {u_trig:.2f}.",
                                    session_date,
                                )
                            )
                            active_setup = None
                        elif hc_close >= orl:
                            self.skipped_setups.append(
                                SkippedSetup(
                                    ref_idx, hc_close_ts, symbol, "SHORT", hc_close, orh, abs(orh - hc_close),
                                    "SETUP_INVALIDATED_RETURNED_TO_RANGE",
                                    f"HTF SHORT setup from {setup_conf_str} invalidated at {hc_close_str}: subsequent {setup_tf} candle closed back inside/above ORL {orl:.2f}.",
                                    session_date,
                                )
                            )
                            active_setup = None

                if active_setup is None:
                    is_long_htf = (
                        hc_close > u_trig
                        and (not req_htf_dir or hc_close > hc_open)
                        and direction_mode in ("BOTH", "LONG", "LONG_ONLY")
                    )
                    is_short_htf = (
                        hc_close < l_trig
                        and (not req_htf_dir or hc_close < hc_open)
                        and direction_mode in ("BOTH", "SHORT", "SHORT_ONLY")
                    )
                    if is_long_htf or is_short_htf:
                        self.raw_htf_setups_count += 1
                        active_setup = {
                            "direction": "LONG" if is_long_htf else "SHORT",
                            "setup_open_time": hc_open_ts,
                            "setup_confirmed_time": hc_close_ts,
                            "setup_candle": hc,
                            "atr_at_htf_setup": round(ref_atr, 2),
                            "htf_atr_causal_bar_close_time": ref_atr_close_ts,
                            "htf_buffer_points": round(cur_htf_buf, 2),
                            "ltf_bars_elapsed": 0,
                            "retest_touched": False,
                            "retest_bar_time": None,
                            "acceptance_first_bar_done": False,
                            "acceptance_first_bar_time": None,
                            "acceptance_first_bar_body_ratio": None,
                            "acceptance_first_bar_close_pos": None,
                            "missing_prev_ltf_candle": False,
                            "failed_prev_extreme_note": None,
                            "quality_rejection_reason": None,
                        }

            # Step chronologically bar-by-bar through LTF stream
            for day_pos, (global_idx, lc) in enumerate(day_entry):
                if trades_today >= max_trades:
                    break

                ltf_open_ts = int(lc["time"])
                ltf_open_dt = datetime.fromtimestamp(ltf_open_ts, tz=timezone.utc).astimezone(IST)
                if ltf_open_dt.time() < orb_end_time:
                    continue

                ltf_close_ts = ltf_open_ts + entry_min * 60
                ltf_close_dt = datetime.fromtimestamp(ltf_close_ts, tz=timezone.utc).astimezone(IST)
                ltf_close_tod = ltf_close_dt.time()

                while htf_ptr < len(session_htf_bars) and session_htf_bars[htf_ptr]["close_time"] <= ltf_open_ts:
                    _process_htf_bar(session_htf_bars[htf_ptr], global_idx)
                    htf_ptr += 1

                if active_setup is None:
                    continue

                if ltf_open_ts < active_setup["setup_confirmed_time"]:
                    continue
                if ltf_open_dt.time() < effective_entry_start:
                    continue

                setup_dir = active_setup["direction"]
                setup_conf_ts = active_setup["setup_confirmed_time"]
                setup_conf_str = datetime.fromtimestamp(setup_conf_ts, tz=timezone.utc).astimezone(IST).strftime("%H:%M")

                if ltf_close_tod > entry_end_time:
                    self.skipped_setups.append(
                        SkippedSetup(
                            global_idx, ltf_open_ts, symbol, setup_dir, float(lc["close"]),
                            orl if setup_dir == "LONG" else orh, 0.0,
                            "PAST_ENTRY_CUTOFF",
                            f"HTF {setup_dir} setup from {setup_conf_str} did not confirm before cutoff {entry_end_time.strftime('%H:%M')}.",
                            session_date,
                        )
                    )
                    active_setup = None
                    break

                active_setup["ltf_bars_elapsed"] += 1
                bars_elapsed = active_setup["ltf_bars_elapsed"]

                if max_setup_age_minutes is not None and max_setup_age_minutes > 0:
                    age_mins = (ltf_close_ts - setup_conf_ts) / 60.0
                    if age_mins > max_setup_age_minutes:
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx, ltf_open_ts, symbol, setup_dir, float(lc["close"]),
                                orl if setup_dir == "LONG" else orh, 0.0,
                                "SETUP_EXPIRED_STALE",
                                f"HTF {setup_dir} setup from {setup_conf_str} expired: age {age_mins:.1f}m > {max_setup_age_minutes:.1f}m.",
                                session_date,
                            )
                        )
                        active_setup = None
                        continue

                lc_open = float(lc["open"])
                lc_high = float(lc["high"])
                lc_low = float(lc["low"])
                lc_close = float(lc["close"])
                cur_atr = atr_vals[global_idx] if global_idx < len(atr_vals) else 0.0

                effective_buf = (
                    max(min_buffer_pts, round(vol_buffer_mult * cur_atr, 2))
                    if (vol_buffer_mult > 0 and cur_atr > 0)
                    else base_buffer_pts
                )
                upper_trigger = orh + effective_buf
                lower_trigger = orl - effective_buf
                lc_range = max(0.01, lc_high - lc_low)
                lc_body = abs(lc_close - lc_open)
                body_ratio = lc_body / lc_range
                close_pos = ((lc_close - lc_low) / lc_range) if setup_dir == "LONG" else ((lc_high - lc_close) / lc_range)

                # LTF directional invalidation check
                if ltf_invalidation_mode == "or_midpoint":
                    if setup_dir == "LONG" and lc_close < or_mid:
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx, ltf_open_ts, symbol, "LONG", lc_close, orl, abs(lc_close - orl),
                                "LTF_INVALIDATED_DEEP_RETURN_TO_RANGE",
                                f"HTF LONG setup invalidated: {entry_tf} close {lc_close:.2f} fell below OR midpoint {or_mid:.2f}.",
                                session_date,
                            )
                        )
                        active_setup = None
                        continue
                    elif setup_dir == "SHORT" and lc_close > or_mid:
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx, ltf_open_ts, symbol, "SHORT", lc_close, orh, abs(orh - lc_close),
                                "LTF_INVALIDATED_DEEP_RETURN_TO_RANGE",
                                f"HTF SHORT setup invalidated: {entry_tf} close {lc_close:.2f} rose above OR midpoint {or_mid:.2f}.",
                                session_date,
                            )
                        )
                        active_setup = None
                        continue
                elif ltf_invalidation_mode == "or_boundary":
                    if setup_dir == "LONG" and lc_close <= orh:
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx, ltf_open_ts, symbol, "LONG", lc_close, orl, abs(lc_close - orl),
                                "LTF_INVALIDATED_RETURNED_TO_RANGE",
                                f"HTF LONG setup invalidated: {entry_tf} close {lc_close:.2f} returned inside ORH {orh:.2f}.",
                                session_date,
                            )
                        )
                        active_setup = None
                        continue
                    elif setup_dir == "SHORT" and lc_close >= orl:
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx, ltf_open_ts, symbol, "SHORT", lc_close, orh, abs(orh - lc_close),
                                "LTF_INVALIDATED_RETURNED_TO_RANGE",
                                f"HTF SHORT setup invalidated: {entry_tf} close {lc_close:.2f} returned inside ORL {orl:.2f}.",
                                session_date,
                            )
                        )
                        active_setup = None
                        continue

                # Separate-candle bounded Retest-and-Reclaim handling
                if is_retest_mode:
                    if setup_dir == "LONG":
                        if lc_low < orh - retest_tol or lc_close < orh - retest_tol:
                            _record_rejected_candidate(
                                global_idx, ltf_open_ts, ltf_close_ts, "LONG", lc_close,
                                "RETEST_BREACHED_BOUNDED_ZONE", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                            )
                            self.skipped_setups.append(
                                SkippedSetup(
                                    global_idx, ltf_open_ts, symbol, "LONG", lc_close, orl, abs(lc_close - orl),
                                    "RETEST_BREACHED_BOUNDED_ZONE",
                                    f"LONG retest breached floor {orh - retest_tol:.2f}.",
                                    session_date,
                                )
                            )
                            active_setup = None
                            continue
                        if not active_setup["retest_touched"] and lc_low <= orh + retest_tol:
                            active_setup["retest_touched"] = True
                            active_setup["retest_bar_time"] = ltf_open_ts
                    else:
                        if lc_high > orl + retest_tol or lc_close > orl + retest_tol:
                            _record_rejected_candidate(
                                global_idx, ltf_open_ts, ltf_close_ts, "SHORT", lc_close,
                                "RETEST_BREACHED_BOUNDED_ZONE", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                            )
                            self.skipped_setups.append(
                                SkippedSetup(
                                    global_idx, ltf_open_ts, symbol, "SHORT", lc_close, orh, abs(orh - lc_close),
                                    "RETEST_BREACHED_BOUNDED_ZONE",
                                    f"SHORT retest breached ceiling {orl + retest_tol:.2f}.",
                                    session_date,
                                )
                            )
                            active_setup = None
                            continue
                        if not active_setup["retest_touched"] and lc_high >= orl - retest_tol:
                            active_setup["retest_touched"] = True
                            active_setup["retest_bar_time"] = ltf_open_ts

                # Contiguous previous LTF candle extreme check (never silently bypassed)
                prev_lc = day_entry[day_pos - 1][1] if day_pos > 0 else None
                has_contiguous_prev_ltf = (
                    prev_lc is not None
                    and (ltf_open_ts - int(prev_lc["time"])) == entry_min * 60
                )
                prev_ltf_high = float(prev_lc["high"]) if has_contiguous_prev_ltf and prev_lc is not None else None
                prev_ltf_low = float(prev_lc["low"]) if has_contiguous_prev_ltf and prev_lc is not None else None
                prev_ltf_close = float(prev_lc["close"]) if has_contiguous_prev_ltf and prev_lc is not None else None

                retest_ok = (
                    True
                    if not is_retest_mode
                    else (
                        bool(active_setup["retest_touched"])
                        and active_setup["retest_bar_time"] is not None
                        and ltf_open_ts > int(active_setup["retest_bar_time"])
                    )
                )

                # Cleanly separate Version B second-bar hold validation from Bar 1 confirmation
                if require_hold_candle and active_setup["acceptance_first_bar_done"]:
                    hold_bound_long = upper_trigger if hold_require_buf else orh
                    hold_bound_short = lower_trigger if hold_require_buf else orl
                    held_outside = (
                        (lc_close > hold_bound_long and lc_low >= orh - hold_wick_tol)
                        if setup_dir == "LONG"
                        else (lc_close < hold_bound_short and lc_high <= orl + hold_wick_tol)
                    )
                    is_confirmed = held_outside and ltf_open_ts > int(active_setup["acceptance_first_bar_time"] or 0)
                    if not held_outside:
                        _record_rejected_candidate(
                            global_idx, ltf_open_ts, ltf_close_ts, setup_dir, lc_close,
                            "BREAKOUT_ACCEPTANCE_HOLD_FAILED", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                        )
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx, ltf_open_ts, symbol, setup_dir, lc_close,
                                orl if setup_dir == "LONG" else orh, 0.0,
                                "BREAKOUT_ACCEPTANCE_HOLD_FAILED",
                                f"Version B acceptance candle failed to hold outside OR boundary at {ltf_close_dt.strftime('%H:%M')} IST.",
                                session_date,
                            )
                        )
                        active_setup = None
                        continue
                else:
                    is_confirmed = False
                    prev_atr_pad = (prev_break_atr_mult * cur_atr) if (prev_break_atr_mult > 0 and cur_atr > 0) else 0.0
                    if setup_dir == "LONG":
                        base_bullish = retest_ok and lc_close > upper_trigger and lc_close > lc_open
                        if base_bullish:
                            if req_prev_extreme:
                                if not has_contiguous_prev_ltf:
                                    active_setup["missing_prev_ltf_candle"] = True
                                    active_setup["failed_prev_extreme_note"] = (
                                        f"Missing or non-contiguous previous {entry_tf} candle prior to {ltf_open_dt.strftime('%H:%M')} IST."
                                    )
                                    _record_rejected_candidate(
                                        global_idx, ltf_open_ts, ltf_close_ts, "LONG", lc_close,
                                        "MISSING_PREV_LTF_CANDLE", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                                    )
                                    self.skipped_setups.append(
                                        SkippedSetup(
                                            global_idx, ltf_open_ts, symbol, "LONG", lc_close, orl, 0.0,
                                            "MISSING_PREV_LTF_CANDLE",
                                            active_setup["failed_prev_extreme_note"],
                                            session_date,
                                        )
                                    )
                                else:
                                    raw_ref = prev_ltf_close if prev_break_ref == "close" else prev_ltf_high
                                    ref_val = (raw_ref + prev_atr_pad) if raw_ref is not None else None
                                    if ref_val is not None and lc_close > ref_val:
                                        is_confirmed = True
                                    else:
                                        active_setup["failed_prev_extreme_note"] = (
                                            f"LTF close {lc_close:.2f} did not clear previous {entry_tf} extreme ({ref_val:.2f})."
                                        )
                                        _record_rejected_candidate(
                                            global_idx, ltf_open_ts, ltf_close_ts, "LONG", lc_close,
                                            "LTF_CONFIRMATION_FAILED_PREV_EXTREME", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                                        )
                            else:
                                is_confirmed = True
                    else:
                        base_bearish = retest_ok and lc_close < lower_trigger and lc_close < lc_open
                        if base_bearish:
                            if req_prev_extreme:
                                if not has_contiguous_prev_ltf:
                                    active_setup["missing_prev_ltf_candle"] = True
                                    active_setup["failed_prev_extreme_note"] = (
                                        f"Missing or non-contiguous previous {entry_tf} candle prior to {ltf_open_dt.strftime('%H:%M')} IST."
                                    )
                                    _record_rejected_candidate(
                                        global_idx, ltf_open_ts, ltf_close_ts, "SHORT", lc_close,
                                        "MISSING_PREV_LTF_CANDLE", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                                    )
                                    self.skipped_setups.append(
                                        SkippedSetup(
                                            global_idx, ltf_open_ts, symbol, "SHORT", lc_close, orh, 0.0,
                                            "MISSING_PREV_LTF_CANDLE",
                                            active_setup["failed_prev_extreme_note"],
                                            session_date,
                                        )
                                    )
                                else:
                                    raw_ref = prev_ltf_close if prev_break_ref == "close" else prev_ltf_low
                                    ref_val = (raw_ref - prev_atr_pad) if raw_ref is not None else None
                                    if ref_val is not None and lc_close < ref_val:
                                        is_confirmed = True
                                    else:
                                        active_setup["failed_prev_extreme_note"] = (
                                            f"LTF close {lc_close:.2f} did not break previous {entry_tf} extreme ({ref_val:.2f})."
                                        )
                                        _record_rejected_candidate(
                                            global_idx, ltf_open_ts, ltf_close_ts, "SHORT", lc_close,
                                            "LTF_CONFIRMATION_FAILED_PREV_EXTREME", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                                        )
                            else:
                                is_confirmed = True

                    # Candle Quality Filter (Body-to-Range & Close Position)
                    if is_confirmed:
                        if min_body_ratio > 0 and body_ratio < min_body_ratio:
                            is_confirmed = False
                            active_setup["quality_rejection_reason"] = "WEAK_BREAKOUT_CANDLE_BODY"
                            active_setup["failed_prev_extreme_note"] = (
                                f"Candle body/range ratio {body_ratio:.2f} < min_body_to_range_ratio {min_body_ratio:.2f}."
                            )
                            _record_rejected_candidate(
                                global_idx, ltf_open_ts, ltf_close_ts, setup_dir, lc_close,
                                "WEAK_BREAKOUT_CANDLE_BODY", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                            )
                        elif min_close_pos > 0 and close_pos < min_close_pos:
                            is_confirmed = False
                            active_setup["quality_rejection_reason"] = "WEAK_CLOSE_POSITION_WICK_REJECTION"
                            active_setup["failed_prev_extreme_note"] = (
                                f"Candle close position {close_pos:.2f} < min_close_position_pct {min_close_pos:.2f}."
                            )
                            _record_rejected_candidate(
                                global_idx, ltf_open_ts, ltf_close_ts, setup_dir, lc_close,
                                "WEAK_CLOSE_POSITION_WICK_REJECTION", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                            )

                    # Version B Bar-1 Acceptance Latch
                    if require_hold_candle and is_confirmed:
                        active_setup["acceptance_first_bar_done"] = True
                        active_setup["acceptance_first_bar_time"] = ltf_open_ts
                        active_setup["acceptance_first_bar_body_ratio"] = body_ratio
                        active_setup["acceptance_first_bar_close_pos"] = close_pos
                        is_confirmed = False

                if not is_confirmed:
                    effective_max_bars = (
                        retest_win_bars
                        if is_retest_mode
                        else (max_confirm_bars + (1 if require_hold_candle and max_confirm_bars > 0 else 0))
                    )
                    if effective_max_bars > 0 and bars_elapsed >= effective_max_bars:
                        extra_note = f" ({active_setup['failed_prev_extreme_note']})" if active_setup.get("failed_prev_extreme_note") else ""
                        if active_setup.get("missing_prev_ltf_candle"):
                            reason_code = "MISSING_PREV_LTF_CANDLE"
                        elif active_setup.get("quality_rejection_reason"):
                            reason_code = str(active_setup["quality_rejection_reason"])
                        elif active_setup.get("failed_prev_extreme_note"):
                            reason_code = "LTF_CONFIRMATION_FAILED_PREV_EXTREME"
                        else:
                            reason_code = "SETUP_EXPIRED_STALE"
                        self.skipped_setups.append(
                            SkippedSetup(
                                global_idx, ltf_open_ts, symbol, setup_dir, lc_close,
                                orl if setup_dir == "LONG" else orh, 0.0,
                                reason_code,
                                f"HTF {setup_dir} setup from {setup_conf_str} expired after {bars_elapsed} {entry_tf} bars.{extra_note}",
                                session_date,
                            )
                        )
                        active_setup = None
                    continue

                # Blocked / Allowed Entry-Time Window Filters
                if blocked_windows and any(w_start <= ltf_close_tod <= w_end for w_start, w_end in blocked_windows):
                    _record_rejected_candidate(
                        global_idx, ltf_open_ts, ltf_close_ts, setup_dir, lc_close,
                        "BLOCKED_WEAK_ENTRY_TIME_WINDOW", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                    )
                    self.skipped_setups.append(
                        SkippedSetup(
                            global_idx, ltf_open_ts, symbol, setup_dir, lc_close,
                            orl if setup_dir == "LONG" else orh, 0.0,
                            "BLOCKED_WEAK_ENTRY_TIME_WINDOW",
                            f"Signal completion at {ltf_close_dt.strftime('%H:%M')} IST falls inside blocked low-expectancy entry window.",
                            session_date,
                        )
                    )
                    active_setup = None
                    continue

                if allowed_windows and not any(w_start <= ltf_close_tod <= w_end for w_start, w_end in allowed_windows):
                    _record_rejected_candidate(
                        global_idx, ltf_open_ts, ltf_close_ts, setup_dir, lc_close,
                        "OUTSIDE_ALLOWED_ENTRY_TIME_WINDOW", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                    )
                    self.skipped_setups.append(
                        SkippedSetup(
                            global_idx, ltf_open_ts, symbol, setup_dir, lc_close,
                            orl if setup_dir == "LONG" else orh, 0.0,
                            "BLOCKED_WEAK_ENTRY_TIME_WINDOW",
                            f"Signal completion at {ltf_close_dt.strftime('%H:%M')} IST falls outside allowed entry windows.",
                            session_date,
                        )
                    )
                    active_setup = None
                    continue

                # LTF EMA & Causal Completed-HTF EMA Trend Context + Optional Filter
                cur_ema_fast = ema_fast_vals[global_idx]
                cur_ema_slow = ema_slow_vals[global_idx]
                prev_ema_slow = ema_slow_vals[global_idx - 1] if global_idx > 0 else cur_ema_slow
                ema_slope = cur_ema_slow - prev_ema_slow
                if setup_dir == "LONG":
                    ltf_trend_aligned = (lc_close >= cur_ema_slow) and (cur_ema_fast >= cur_ema_slow or ema_slope >= 0)
                    ema_context = "BULLISH_ALIGNED" if ltf_trend_aligned else "COUNTER_TREND"
                else:
                    ltf_trend_aligned = (lc_close <= cur_ema_slow) and (cur_ema_fast <= cur_ema_slow or ema_slope <= 0)
                    ema_context = "BEARISH_ALIGNED" if ltf_trend_aligned else "COUNTER_TREND"

                h_idx = bisect_right(htf_ema_close_times, ltf_close_ts) - 1
                if h_idx >= 0:
                    cur_htf_fast = htf_ema_fast_vals[h_idx]
                    cur_htf_slow = htf_ema_slow_vals[h_idx]
                    prev_htf_slow = htf_ema_slow_vals[h_idx - 1] if h_idx > 0 else cur_htf_slow
                    htf_ema_slope = cur_htf_slow - prev_htf_slow
                    htf_ema_bar_open_ts = htf_ema_bars[h_idx]["time"]
                    htf_ema_bar_close_ts = htf_ema_close_times[h_idx]
                    if setup_dir == "LONG":
                        htf_trend_aligned = (
                            (cur_htf_fast > cur_htf_slow)
                            and (htf_ema_slope > 0)
                            and (lc_close > max(cur_htf_fast, cur_htf_slow))
                        )
                        htf_ema_context = "BULLISH_ALIGNED" if htf_trend_aligned else "COUNTER_TREND"
                    else:
                        htf_trend_aligned = (
                            (cur_htf_fast < cur_htf_slow)
                            and (htf_ema_slope < 0)
                            and (lc_close < min(cur_htf_fast, cur_htf_slow))
                        )
                        htf_ema_context = "BEARISH_ALIGNED" if htf_trend_aligned else "COUNTER_TREND"
                else:
                    cur_htf_fast = cur_ema_fast
                    cur_htf_slow = cur_ema_slow
                    htf_ema_slope = 0.0
                    htf_ema_bar_open_ts = None
                    htf_ema_bar_close_ts = None
                    htf_trend_aligned = False
                    htf_ema_context = "INSUFFICIENT_COMPLETED_HTF_BARS"

                if trend_filter_mode == "completed_htf_ema" and not htf_trend_aligned:
                    _record_rejected_candidate(
                        global_idx, ltf_open_ts, ltf_close_ts, setup_dir, lc_close,
                        "HTF_TREND_DISAGREEMENT", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                        extra_diag={"htf_ema_context": htf_ema_context},
                    )
                    self.skipped_setups.append(
                        SkippedSetup(
                            global_idx, ltf_open_ts, symbol, setup_dir, lc_close,
                            orl if setup_dir == "LONG" else orh, 0.0,
                            "HTF_TREND_DISAGREEMENT",
                            f"{setup_dir} breakout opposed by completed {setup_tf} EMA structure (close={lc_close:.2f}, HTF_EMA{ema_fast_period}={cur_htf_fast:.2f}, HTF_EMA{ema_slow_period}={cur_htf_slow:.2f}, slope={htf_ema_slope:.2f}).",
                            session_date,
                        )
                    )
                    active_setup = None
                    continue
                elif trend_filter_mode == "ltf_ema" and not ltf_trend_aligned:
                    _record_rejected_candidate(
                        global_idx, ltf_open_ts, ltf_close_ts, setup_dir, lc_close,
                        "HTF_TREND_DISAGREEMENT", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                        extra_diag={"ema_trend_context": ema_context},
                    )
                    self.skipped_setups.append(
                        SkippedSetup(
                            global_idx, ltf_open_ts, symbol, setup_dir, lc_close,
                            orl if setup_dir == "LONG" else orh, 0.0,
                            "HTF_TREND_DISAGREEMENT",
                            f"{setup_dir} breakout opposed by EMA trend structure (close={lc_close:.2f}, EMA{ema_fast_period}={cur_ema_fast:.2f}, EMA{ema_slow_period}={cur_ema_slow:.2f}, slope={ema_slope:.2f}).",
                            session_date,
                        )
                    )
                    active_setup = None
                    continue

                self.raw_breakout_candidates_count += 1
                ext_dist = (lc_close - orh) if setup_dir == "LONG" else (orl - lc_close)

                # Extension Protection (Points + ATR Multiplier)
                if max_ext_pts > 0 and ext_dist > max_ext_pts:
                    _record_rejected_candidate(
                        global_idx, ltf_open_ts, ltf_close_ts, setup_dir, lc_close,
                        "OVEREXTENDED_BREAKOUT", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                        extra_diag={"extension_points": round(ext_dist, 2)},
                    )
                    self.skipped_setups.append(
                        SkippedSetup(
                            global_idx, ltf_open_ts, symbol, setup_dir, lc_close,
                            orl if setup_dir == "LONG" else orh, ext_dist,
                            "OVEREXTENDED_BREAKOUT",
                            f"Confirmation close {lc_close:.2f} is {ext_dist:.2f} pts beyond OR boundary > {max_ext_pts:.2f} pts.",
                            session_date,
                        )
                    )
                    active_setup = None
                    continue

                if max_ext_atr_mult > 0 and cur_atr > 0 and ext_dist > max_ext_atr_mult * cur_atr:
                    _record_rejected_candidate(
                        global_idx, ltf_open_ts, ltf_close_ts, setup_dir, lc_close,
                        "OVEREXTENDED_BREAKOUT", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                        extra_diag={"extension_points": round(ext_dist, 2)},
                    )
                    self.skipped_setups.append(
                        SkippedSetup(
                            global_idx, ltf_open_ts, symbol, setup_dir, lc_close,
                            orl if setup_dir == "LONG" else orh, ext_dist,
                            "OVEREXTENDED_BREAKOUT",
                            f"Confirmation close {lc_close:.2f} is {ext_dist:.2f} pts beyond OR boundary > {max_ext_atr_mult:.2f}x ATR ({max_ext_atr_mult * cur_atr:.2f} pts).",
                            session_date,
                        )
                    )
                    active_setup = None
                    continue

                # Structural / Volatility / Hybrid Stop Loss Calculation
                sc = active_setup["setup_candle"]
                initial_sl, stop_dist = _compute_stop_loss(setup_dir, lc_close, cur_atr, sc)

                if stop_dist < min_stop_pts:
                    _record_rejected_candidate(
                        global_idx, ltf_open_ts, ltf_close_ts, setup_dir, lc_close,
                        "STOP_TOO_TIGHT", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                    )
                    self.skipped_setups.append(
                        SkippedSetup(
                            global_idx, ltf_open_ts, symbol, setup_dir, lc_close, initial_sl, stop_dist,
                            "STOP_TOO_TIGHT",
                            f"Stop distance {stop_dist:.2f} pts < min_stop_distance_points {min_stop_pts:.2f} pts.",
                            session_date,
                        )
                    )
                    active_setup = None
                    continue

                if max_stop_pts > 0 and stop_dist > max_stop_pts:
                    _record_rejected_candidate(
                        global_idx, ltf_open_ts, ltf_close_ts, setup_dir, lc_close,
                        "EXCEEDS_MAX_STOP_DISTANCE", cur_atr, effective_buf, body_ratio, close_pos, active_setup,
                    )
                    self.skipped_setups.append(
                        SkippedSetup(
                            global_idx, ltf_open_ts, symbol, setup_dir, lc_close, initial_sl, stop_dist,
                            "EXCEEDS_MAX_STOP_DISTANCE",
                            f"Stop distance {stop_dist:.2f} pts > max_stop_distance_points {max_stop_pts:.2f} pts.",
                            session_date,
                        )
                    )
                    active_setup = None
                    continue

                tgt = (
                    round(lc_close + stop_dist * rr_ratio, 2)
                    if setup_dir == "LONG"
                    else round(lc_close - stop_dist * rr_ratio, 2)
                )

                sc_range = max(0.01, float(sc["high"]) - float(sc["low"]))
                sc_body_ratio = abs(float(sc["close"]) - float(sc["open"])) / sc_range
                diag_body_ratio = (
                    active_setup["acceptance_first_bar_body_ratio"]
                    if (require_hold_candle and active_setup.get("acceptance_first_bar_body_ratio") is not None)
                    else body_ratio
                )
                diag_close_pos = (
                    active_setup["acceptance_first_bar_close_pos"]
                    if (require_hold_candle and active_setup.get("acceptance_first_bar_close_pos") is not None)
                    else close_pos
                )

                # Full Trade-Quality Analytics Diagnostic Record (Section 10 + ORB Research Programme)
                diagnostics = {
                    "strategy_version": self.version_tag,
                    "setup_timeframe": setup_tf,
                    "entry_timeframe": entry_tf,
                    "acceptance_mode": acceptance_mode,
                    "atr_causality_mode": atr_causality_mode,
                    "htf_candle_open_time": active_setup["setup_open_time"],
                    "htf_candle_close_time": setup_conf_ts,
                    "atr_at_htf_setup": active_setup.get("atr_at_htf_setup"),
                    "htf_atr_causal_bar_close_time": active_setup.get("htf_atr_causal_bar_close_time"),
                    "htf_candle_ohlc": {
                        "open": round(float(sc["open"]), 2),
                        "high": round(float(sc["high"]), 2),
                        "low": round(float(sc["low"]), 2),
                        "close": round(float(sc["close"]), 2),
                    },
                    "htf_body_to_range_ratio": round(sc_body_ratio, 3),
                    "orb_high": round(orh, 2),
                    "orb_low": round(orl, 2),
                    "orb_mid": round(or_mid, 2),
                    "orb_width": round(or_width, 2),
                    "orb_atr_ratio": round(or_width / first_atr, 3) if first_atr > 0 else None,
                    "breakout_buffer_points": round(effective_buf, 2),
                    "ltf_confirmation_candle_open_time": ltf_open_ts,
                    "ltf_confirmation_candle_close_time": ltf_close_ts,
                    "ltf_confirmation_candle_ohlc": {
                        "open": round(lc_open, 2),
                        "high": round(lc_high, 2),
                        "low": round(lc_low, 2),
                        "close": round(lc_close, 2),
                    },
                    "candle_body_to_range_ratio": round(diag_body_ratio, 3),
                    "candle_close_position": round(diag_close_pos, 3),
                    "prev_ltf_high": round(prev_ltf_high, 2) if prev_ltf_high is not None else None,
                    "prev_ltf_low": round(prev_ltf_low, 2) if prev_ltf_low is not None else None,
                    "prev_ltf_close": round(prev_ltf_close, 2) if prev_ltf_close is not None else None,
                    "prev_ltf_extreme_cleared": True,
                    "setup_to_entry_delay_bars": bars_elapsed,
                    "setup_to_entry_delay_minutes": round((ltf_close_ts - setup_conf_ts) / 60.0, 1),
                    "extension_points": round(ext_dist, 2),
                    "atr_at_confirmation": round(cur_atr, 2),
                    "ema_trend_context": ema_context,
                    "ema_fast_value": round(cur_ema_fast, 2),
                    "ema_slow_value": round(cur_ema_slow, 2),
                    "ema_slope": round(ema_slope, 2),
                    "htf_ema_trend_context": htf_ema_context,
                    "htf_ema_alignment": htf_ema_alignment,
                    "htf_ema_fast_value": round(cur_htf_fast, 2),
                    "htf_ema_slow_value": round(cur_htf_slow, 2),
                    "htf_ema_slope": round(htf_ema_slope, 2),
                    "htf_ema_completed_bar_open_time": htf_ema_bar_open_ts,
                    "htf_ema_completed_bar_close_time": htf_ema_bar_close_ts,
                    "entry_time_window_ist": ltf_close_dt.strftime("%H:%M"),
                    "invalidation_status": "VALID_ACCEPTANCE_AND_CONFIRMATION",
                }

                signals.append(
                    Signal(
                        candle_index=global_idx,
                        candle_time=ltf_open_ts,
                        symbol=symbol,
                        direction=setup_dir,
                        entry_price=round(lc_close, 2),
                        stop_loss=round(initial_sl, 2),
                        target=tgt,
                        reason=(
                            f"{self.name} {setup_dir} ({setup_tf} Setup @ {setup_conf_str} / "
                            f"{entry_tf} Confirm @ {ltf_close_dt.strftime('%H:%M')}, buf={effective_buf:.1f}pt)"
                        ),
                        session_date=session_date,
                        orb_high=round(orh, 2),
                        orb_low=round(orl, 2),
                        breakout_buffer=effective_buf,
                        entry_extension=round(ext_dist, 2),
                        atr_value=round(cur_atr, 2),
                        stop_loss_mode=sl_mode,
                        setup_candle_time=active_setup["setup_open_time"],
                        setup_confirmed_time=setup_conf_ts,
                        setup_timeframe=setup_tf,
                        confirmation_timeframe=entry_tf,
                        diagnostics=diagnostics,
                    )
                )
                trades_today += 1
                active_setup = None

            if active_setup is not None and trades_today < max_trades:
                last_idx, last_c = day_entry[-1]
                setup_dir = active_setup["direction"]
                setup_conf_str = datetime.fromtimestamp(
                    active_setup["setup_confirmed_time"], tz=timezone.utc
                ).astimezone(IST).strftime("%H:%M")
                extra_note = f" ({active_setup['failed_prev_extreme_note']})" if active_setup.get("failed_prev_extreme_note") else ""
                self.skipped_setups.append(
                    SkippedSetup(
                        last_idx, int(last_c["time"]), symbol, setup_dir, float(last_c["close"]),
                        orl if setup_dir == "LONG" else orh, 0.0,
                        "NO_LTF_CONFIRMATION",
                        f"HTF {setup_dir} setup confirmed at {setup_conf_str} but no valid {entry_tf} confirmation occurred before cutoff.{extra_note}",
                        session_date,
                    )
                )
                active_setup = None

        return signals


class OrbVersion2Strategy_FailedBreakouts(_OrbVersion2ResearchBase):
    """Strategy 1 — Optimised for Section 2 & 3: 'The biggest problem: Failed breakouts'.

    Directly eliminates immediate 1-to-3 bar failed breakouts (which caused ₹3.18L of losses
    across 89 trades) via:
    1. Immediate first-bar LTF momentum follow-through (`max_confirm_bars = 1`).
    2. Anti-exhaustion extension cap (`max_entry_extension_points = 35.0`) preventing late spike-chasing.
    3. Breakout candle body strength (`min_body_to_range_ratio = 0.30`) & 3-pt breakout clearance.
    4. Next-bar opening price validation outside OR (`require_next_open_outside_or = True`).
    """

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(
            parameters=parameters,
            strategy_label="OrbVersion2Strategy_FailedBreakouts",
            version_tag="orb_v2_failed_breakouts",
            preset_overrides={
                "breakout_buffer_points": 3.0,
                "min_breakout_buffer_points": 3.0,
                "max_confirm_bars": 1,
                "min_body_to_range_ratio": 0.30,
                "max_entry_extension_points": 35.0,
                "max_entry_extension_atr_mult": 2.0,
                "require_next_open_outside_or": True,
                "stop_loss_mode": "or_opposite",
            },
        )


class OrbVersion2Strategy_ChartReveals(_OrbVersion2ResearchBase):
    """Strategy 2 — Optimised for Section 4: 'What the individual charts reveal'.

    Addresses both chart failure archetypes:
    - Pattern A (Breakout without acceptance, MFE <= 0.15R): Configurable Version A / Version B
      breakout acceptance + 3-pt buffer + anti-chase 35-pt extension limit + OR Midpoint structural stop.
    - Pattern B (Initial profit +0.41R/+0.44R followed by reversal, e.g., Trades #24 & #49):
      Multi-stage MFE profit-protection state machine (0.40R downside risk cut, 0.75R breakeven lock,
      0.90R swing protection, 1.00R +0.50R gain lock).
    """

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(
            parameters=parameters,
            strategy_label="OrbVersion2Strategy_ChartReveals",
            version_tag="orb_v2_chart_reveals",
            preset_overrides={
                "acceptance_mode": "version_a",
                "breakout_buffer_points": 3.0,
                "min_breakout_buffer_points": 3.0,
                "max_entry_extension_points": 35.0,
                "stop_loss_mode": "or_midpoint",
                "require_next_open_outside_or": True,
                "enable_profit_protection": True,
                "profit_protect_activation_r": 0.40,
                "profit_protect_stop_r": -0.45,
                "profit_protect_breakeven_r": 0.75,
                "profit_protect_be_offset_points": 2.0,
                "swing_trail_activation_r": 0.90,
                "profit_lock_1r_trigger": 1.00,
                "profit_lock_1r_floor": 0.50,
            },
        )


class OrbVersion2Strategy_DirectionalTiming(_OrbVersion2ResearchBase):
    """Strategy 3 — Optimised for Section 5: 'Does the strategy have a directional or timing problem?'.

    - Preserves both LONG and SHORT directions (both are net positive).
    - Surgically blocks the empirical mid-morning chop & late-cutoff windows (`10:25–11:05` and
      `11:25–11:35` IST, which lost ₹60.4k across 132 trades) while isolating the high-conviction
      `10:15` and `11:15` IST institutional expansion waves (+₹2.16L).
    - Enforces Opening Range width regime bounds (`min_or_width_points = 25.0`, `max_or_width_points = 120.0`)
      and causal EMA trend context to protect capital in choppy market regimes (2022 / 2026).
    """

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(
            parameters=parameters,
            strategy_label="OrbVersion2Strategy_DirectionalTiming",
            version_tag="orb_v2_directional_timing",
            preset_overrides={
                "direction": "BOTH",
                "blocked_entry_windows": ["10:25-11:05", "11:25-11:35"],
                "permitted_entry_end": "11:20",
                "min_or_width_points": 25.0,
                "max_or_width_points": 120.0,
                "breakout_buffer_points": 2.5,
                "max_entry_extension_points": 40.0,
                "require_htf_trend_agreement": False,
                "stop_loss_mode": "or_opposite",
            },
        )


class OrbVersion2Strategy_CodeFixes(_OrbVersion2ResearchBase):
    """Strategy 4 — Optimised for Section 6: 'What is actually going wrong in the code?'.

    Implements all four code-level structural fixes:
    - Fix A: Volatility-adjusted breakout buffer B = max(3.0, 0.12 * ATR_LTF).
    - Fix B: Next-bar opening price checked against breakout boundary + max entry gap (0.75x ATR)
      and anti-chase extension cap (35 pts).
    - Fix C: Strict non-bypassable contiguous previous-candle extreme confirmation.
    - Fix D: Complete stream interval validation, complete OR bar count verification, and complete
      09:30-anchored HTF bucket validation.
    """

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(
            parameters=parameters,
            strategy_label="OrbVersion2Strategy_CodeFixes",
            version_tag="orb_v2_code_fixes",
            preset_overrides={
                "breakout_buffer_points": 3.0,
                "min_breakout_buffer_points": 3.0,
                "volatility_buffer_atr_mult": 0.12,
                "require_next_open_outside_or": True,
                "next_open_check_with_buffer": True,
                "max_entry_gap_atr_mult": 0.75,
                "require_prev_ltf_extreme_break": True,
                "max_entry_extension_points": 35.0,
                "max_entry_extension_atr_mult": 2.0,
                "stop_loss_mode": "or_opposite",
            },
        )


class OrbVersion2Strategy_v2_3(_OrbVersion2ResearchBase):
    """Strategy 5 — ORB Multi-Timeframe v2.3 (OrbVersion2Strategy_v2_3).

    Full quantitative synthesis of Sections 8, 9 & 10:
    - Priority 0: Breakout acceptance validation (next-bar open boundary hold, 0.75x ATR gap guard,
      volatility-adjusted buffer B = max(3.0, 0.12 * ATR_LTF), Version A/B acceptance support).
    - Priority 1: Breakout candle quality (body/range >= 0.30, immediate LTF confirmation,
      35-pt extension cap), prime session expansion windows, OR regime bounds, EMA trend diagnostics,
      and separate-candle bounded Retest-and-Reclaim support.
    - Priority 2: Multi-stage MFE profit protection + OR Midpoint structural risk efficiency.
    - Section 10: Full 13-point Trade-Quality Analytics & automated Trade Failure Classifier.
    """

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(
            parameters=parameters,
            strategy_label="ORB Multi-Timeframe v2.3 (OrbVersion2Strategy_v2_3)",
            version_tag="orb_version2.3",
            preset_overrides={
                "acceptance_mode": "version_a",
                "breakout_buffer_points": 3.0,
                "min_breakout_buffer_points": 3.0,
                "volatility_buffer_atr_mult": 0.12,
                "max_confirm_bars": 3,
                "min_body_to_range_ratio": 0.20,
                "max_entry_extension_points": 35.0,
                "max_entry_extension_atr_mult": 2.0,
                "require_next_open_outside_or": True,
                "next_open_check_with_buffer": False,
                "max_entry_gap_atr_mult": 0.75,
                "blocked_entry_windows": ["10:25-11:05", "11:25-11:35"],
                "permitted_entry_end": "11:20",
                "min_or_width_points": 20.0,
                "max_or_width_points": 130.0,
                "stop_loss_mode": "or_midpoint",
                "enable_profit_protection": True,
                "profit_protect_activation_r": 0.75,
                "profit_protect_stop_r": -0.60,
                "profit_protect_breakeven_r": 1.00,
                "profit_protect_be_offset_points": 2.0,
                "swing_trail_activation_r": 1.20,
                "profit_lock_1r_trigger": 1.35,
                "profit_lock_1r_floor": 0.50,
            },
        )


OrbVersion2_3Strategy = OrbVersion2Strategy_v2_3
OrbVersion2Dot3Strategy = OrbVersion2Strategy_v2_3
OrbVersion2Strategy_IndividualCharts = OrbVersion2Strategy_ChartReveals


class OrbVersion2Strategy_FailedBreakouts_WF1(_OrbVersion2ResearchBase):
    """Walk-Forward Research Candidate S1 (`strat_orb_v2_failed_wf1` — Research / Paper Preset).

    Selected strictly on 2022–2025 discovery & validation without consulting 2026 holdout:
    - Secondary specialised breakout-quality candidate based on `OrbVersion2Strategy_FailedBreakouts`.
    - Enforces `max_confirm_bars = 1`, `min_body_to_range_ratio = 0.35` (`FB-G`), volatility-adjusted
      buffer `B = max(3.0, 0.08 * ATR_LTF)` (`BUF-C`), and `max_entry_extension_points = 35.0` (`2.0x ATR`).
    - Research / paper-trading preset only; live automated execution is not enabled.
    """

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(
            parameters=parameters,
            strategy_label="ORB FailedBreakouts WF v1",
            version_tag="orb_v2_failed_wf1",
            preset_overrides={
                "setup_timeframe": "30m",
                "entry_timeframe": "15m",
                "acceptance_mode": "version_a",
                "breakout_buffer_points": 3.0,
                "min_breakout_buffer_points": 3.0,
                "volatility_buffer_atr_mult": 0.08,
                "max_confirm_bars": 1,
                "min_body_to_range_ratio": 0.35,
                "max_entry_extension_points": 35.0,
                "max_entry_extension_atr_mult": 2.0,
                "require_next_open_outside_or": True,
                "stop_loss_mode": "or_opposite",
                "risk_reward_ratio": 1.5,
            },
        )


class OrbVersion2Strategy_DirectionalTiming_WF1(_OrbVersion2ResearchBase):
    """Walk-Forward Research Candidate S3 (`strat_orb_v2_timing_wf1` — Leading Research / Paper Preset).

    Selected strictly on 2022–2025 discovery & validation without consulting 2026 holdout:
    - Leading candidate combining `OrbVersion2Strategy_DirectionalTiming` (`10:15`/`11:15` IST prime
      expansion focus, `25–120` pt OR width regime bounds, balanced LONG & SHORT participation) with
      strictly causal completed-HTF (`30m`) EMA9/EMA21 + slope directional agreement (`completed_htf_ema`).
    - Supports both `exchange_clock` (`09:15`-anchored `30m` stream, default `PF 3.30` / `1.38%` MaxDD)
      and `orb_anchored` (`09:30`-anchored setup buckets, `PF 3.00` / `1.38%` MaxDD) via `htf_ema_alignment`.
    - Research / paper-trading preset only; live automated execution is not enabled.
    """

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(
            parameters=parameters,
            strategy_label="ORB DirectionalTiming WF v1",
            version_tag="orb_v2_timing_wf1",
            preset_overrides={
                "setup_timeframe": "30m",
                "entry_timeframe": "15m",
                "direction": "BOTH",
                "blocked_entry_windows": ["10:25-11:05", "11:25-11:35"],
                "permitted_entry_end": "11:20",
                "min_or_width_points": 25.0,
                "max_or_width_points": 120.0,
                "breakout_buffer_points": 2.5,
                "max_entry_extension_points": 40.0,
                "require_htf_trend_agreement": True,
                "trend_filter_mode": "completed_htf_ema",
                "htf_ema_alignment": "exchange_clock",
                "ema_fast_period": 9,
                "ema_slow_period": 21,
                "stop_loss_mode": "or_opposite",
                "risk_reward_ratio": 1.5,
            },
        )


class OrbVersion2Strategy_v2_3_Pruned_WF1(_OrbVersion2ResearchBase):
    """Walk-Forward Research Candidate S5 (`strat_orb_v2_3_pruned_wf1` — Parallel Challenger Preset).

    Selected strictly on 2022–2025 leave-one-out validation without consulting 2026 holdout:
    - Simplifies `OrbVersion2Strategy_v2_3` by removing two components that degraded 2024–2025 validation:
      1. `volatility_buffer_atr_mult = 0.0` (retains clean `3.0`-pt breakout buffer),
      2. `enable_profit_protection = False` (avoids premature MFE stop tightening before `1.5R`).
    - Retains `stop_loss_mode = "or_midpoint"` (the stop structure validated on 2022–2025; does NOT
      prematurely promote `hybrid` ATR stop).
    - Research / paper-trading preset only; live automated execution is not enabled.
    """

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(
            parameters=parameters,
            strategy_label="ORB Multi-Timeframe v2.3 Pruned WF v1",
            version_tag="orb_v2_3_pruned_wf1",
            preset_overrides={
                "setup_timeframe": "30m",
                "entry_timeframe": "15m",
                "acceptance_mode": "version_a",
                "breakout_buffer_points": 3.0,
                "min_breakout_buffer_points": 3.0,
                "volatility_buffer_atr_mult": 0.0,
                "max_confirm_bars": 3,
                "min_body_to_range_ratio": 0.20,
                "max_entry_extension_points": 35.0,
                "max_entry_extension_atr_mult": 2.0,
                "require_next_open_outside_or": True,
                "next_open_check_with_buffer": False,
                "max_entry_gap_atr_mult": 0.75,
                "blocked_entry_windows": ["10:25-11:05", "11:25-11:35"],
                "permitted_entry_end": "11:20",
                "min_or_width_points": 20.0,
                "max_or_width_points": 130.0,
                "stop_loss_mode": "or_midpoint",
                "enable_profit_protection": False,
                "risk_reward_ratio": 1.5,
            },
        )


class IndiaOrbPdhPdlStrategy(BaseStrategy):
    """Flagship Track A & B strategy: 15-minute Opening Range Breakout with PDH/PDL filter."""


    def __init__(self, parameters: dict[str, Any] | None = None):
        params = {
            "orb_window_minutes": 15,
            "pdh_pdl_filter": True,
            "pdh_pdl_buffer_pct": 0.05,
            "risk_reward_ratio": 2.0,
            "stop_loss_type": "or_midpoint",
            "stop_loss_points": 35.0,
            "permitted_entry_start": "09:30",
            "permitted_entry_end": "11:30",
            "intraday_squareoff_time": "15:15",
            "max_trades_per_day": 2,
            "max_daily_loss": 15000.0,
        }
        if parameters:
            params.update(parameters)
        super().__init__("India 15m ORB + PDH/PDL Strategy", params)

    def generate_signals(
        self,
        candles: list[dict[str, Any]],
        symbol: str,
        previous_session_candles: list[dict[str, Any]] | None = None,
        range_candles: list[dict[str, Any]] | None = None,
    ) -> list[Signal]:
        self.skipped_setups = []
        self.raw_breakout_candidates_count = 0
        if not candles:
            return []

        # Parse session entry window & opening range window
        orb_window_minutes = int(self.parameters.get("orb_window_minutes", 15))
        open_minutes_total = 9 * 60 + 15 + orb_window_minutes
        range_freeze_time = time(open_minutes_total // 60, open_minutes_total % 60)
        start_parts = [int(p) for p in self.parameters["permitted_entry_start"].split(":")]
        end_parts = [int(p) for p in self.parameters["permitted_entry_end"].split(":")]
        entry_start_time = time(start_parts[0], start_parts[1])
        entry_end_time = time(end_parts[0], end_parts[1])
        rr_ratio = float(self.parameters.get("risk_reward_ratio", 2.0))
        sl_type = self.parameters.get("stop_loss_type", "or_midpoint")
        sl_points = float(self.parameters.get("stop_loss_points", 35.0))
        pdh_filter = bool(self.parameters.get("pdh_pdl_filter", True))
        buffer_pct = float(self.parameters.get("pdh_pdl_buffer_pct", 0.05)) / 100.0

        # Group candles by session date
        by_date: dict[date, list[tuple[int, dict[str, Any]]]] = {}
        for idx, c in enumerate(candles):
            dt = datetime.fromtimestamp(c["time"], tz=ZoneInfo("UTC")).astimezone(IST)
            by_date.setdefault(dt.date(), []).append((idx, c))

        range_by_date: dict[date, list[dict[str, Any]]] = {}
        if range_candles:
            for rc in range_candles:
                rc_dt = datetime.fromtimestamp(rc["time"], tz=ZoneInfo("UTC")).astimezone(IST)
                range_by_date.setdefault(rc_dt.date(), []).append(rc)

        sorted_dates = sorted(by_date.keys())
        signals: list[Signal] = []

        for session_idx, session_date in enumerate(sorted_dates):
            day_candles = by_date[session_date]

            # Dynamically compute Previous Day High (PDH) and Low (PDL) for each session
            if session_idx > 0:
                prev_date = sorted_dates[session_idx - 1]
                prev_candles = [c for _, c in by_date[prev_date]]
                pdh = max(c["high"] for c in prev_candles)
                pdl = min(c["low"] for c in prev_candles)
            elif previous_session_candles:
                pdh = max(c["high"] for c in previous_session_candles)
                pdl = min(c["low"] for c in previous_session_candles)
            else:
                pdh = None
                pdl = None

            step_minutes = orb_window_minutes
            if len(day_candles) >= 2:
                step_minutes = max(1, int(round((day_candles[1][1]["time"] - day_candles[0][1]["time"]) / 60)))

            if step_minutes > orb_window_minutes:
                session_range_source = range_by_date.get(session_date)
                if not session_range_source:
                    self.skipped_setups.append(
                        SkippedSetup(
                            day_candles[0][0],
                            day_candles[0][1]["time"],
                            symbol,
                            "LONG",
                            day_candles[0][1]["open"],
                            0.0,
                            0.0,
                            "TIMEFRAME_EXCEEDS_ORB_WINDOW",
                            f"Candle interval ({step_minutes}m) exceeds configured ORB window ({orb_window_minutes}m). Deriving 15m range from {step_minutes}m candles causes look-ahead bias.",
                            session_date,
                        )
                    )
                    continue
            else:
                session_range_source = [c for _, c in day_candles]

            # 1. Identify Opening Range [09:15, range_freeze_time) IST
            or_candles = [
                c for c in session_range_source
                if time(9, 15) <= datetime.fromtimestamp(c["time"], tz=ZoneInfo("UTC")).astimezone(IST).time() < range_freeze_time
            ]
            if not or_candles:
                continue

            orh = max(c["high"] for c in or_candles)
            orl = min(c["low"] for c in or_candles)
            or_mid = (orh + orl) / 2.0

            trades_today = 0
            max_daily_trades = int(self.parameters.get("max_trades_per_day", 2))

            for idx, candle in day_candles:
                dt = datetime.fromtimestamp(candle["time"], tz=ZoneInfo("UTC")).astimezone(IST)
                c_time = dt.time()

                # Only allow entries during the configured permitted window
                if step_minutes > orb_window_minutes:
                    c_close_time = datetime.fromtimestamp(
                        candle["time"] + (step_minutes * 60), tz=ZoneInfo("UTC")
                    ).astimezone(IST).time()
                    if c_close_time <= range_freeze_time or not (entry_start_time <= c_close_time <= entry_end_time):
                        continue
                else:
                    if not (entry_start_time <= c_time <= entry_end_time):
                        continue
                if trades_today >= max_daily_trades:
                    break

                close = candle["close"]
                high = candle["high"]
                low = candle["low"]

                # Long Breakout Setup:
                # Candle closes above Opening Range High
                if close > orh:
                    self.raw_breakout_candidates_count += 1
                    # If PDH filter enabled, ensure breakout clears PDH or isn't right below PDH resistance
                    if pdh_filter and pdh is not None:
                        pdh_threshold = pdh * (1.0 - buffer_pct)
                        if close < pdh_threshold:
                            # Too close to PDH overhead resistance
                            continue

                    entry_price = close
                    if sl_type == "or_midpoint":
                        stop_loss = round(or_mid, 2)
                    elif sl_type == "or_opposite":
                        stop_loss = round(orl, 2)
                    else:
                        stop_loss = round(entry_price - sl_points, 2)

                    risk = max(1.0, entry_price - stop_loss)
                    target = round(entry_price + (risk * rr_ratio), 2)

                    signals.append(
                        Signal(
                            candle_index=idx,
                            candle_time=candle["time"],
                            symbol=symbol,
                            direction="LONG",
                            entry_price=entry_price,
                            stop_loss=stop_loss,
                            target=target,
                            reason=f"ORB Bullish Breakout above ORH {orh:.2f}" + (f" and PDH {pdh:.2f}" if pdh else ""),
                            session_date=session_date,
                        )
                    )
                    trades_today += 1
                    continue

                # Short Breakdown Setup:
                # Candle closes below Opening Range Low
                if close < orl:
                    self.raw_breakout_candidates_count += 1
                    if pdh_filter and pdl is not None:
                        pdl_threshold = pdl * (1.0 + buffer_pct)
                        if close > pdl_threshold:
                            # Too close to PDL support below
                            continue

                    entry_price = close
                    if sl_type == "or_midpoint":
                        stop_loss = round(or_mid, 2)
                    elif sl_type == "or_opposite":
                        stop_loss = round(orh, 2)
                    else:
                        stop_loss = round(entry_price + sl_points, 2)

                    risk = max(1.0, stop_loss - entry_price)
                    target = round(entry_price - (risk * rr_ratio), 2)

                    signals.append(
                        Signal(
                            candle_index=idx,
                            candle_time=candle["time"],
                            symbol=symbol,
                            direction="SHORT",
                            entry_price=entry_price,
                            stop_loss=stop_loss,
                            target=target,
                            reason=f"ORB Bearish Breakdown below ORL {orl:.2f}" + (f" and PDL {pdl:.2f}" if pdl else ""),
                            session_date=session_date,
                        )
                    )
                    trades_today += 1
                    continue

        return signals


class EmaPullbackStrategy(BaseStrategy):
    """Trend-following pullback strategy using Exponential Moving Averages."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        params = {
            "fast_ema": 20,
            "slow_ema": 50,
            "risk_reward_ratio": 1.5,
            "stop_loss_points": 25.0,
            "permitted_entry_start": "09:45",
            "permitted_entry_end": "14:00",
            "intraday_squareoff_time": "15:15",
            "max_trades_per_day": 3,
            "max_daily_loss": 12000.0,
        }
        if parameters:
            params.update(parameters)
        super().__init__("NIFTY 20/50 EMA Trend Pullback", params)

    def generate_signals(
        self,
        candles: list[dict[str, Any]],
        symbol: str,
        previous_session_candles: list[dict[str, Any]] | None = None,
        range_candles: list[dict[str, Any]] | None = None,
    ) -> list[Signal]:
        if len(candles) < 60:
            return []

        fast_period = int(self.parameters.get("fast_ema", 20))
        slow_period = int(self.parameters.get("slow_ema", 50))
        rr_ratio = float(self.parameters.get("risk_reward_ratio", 1.5))
        sl_points = float(self.parameters.get("stop_loss_points", 25.0))

        # Calculate EMAs
        closes = [c["close"] for c in candles]
        fast_ema = self._calc_ema(closes, fast_period)
        slow_ema = self._calc_ema(closes, slow_period)

        start_parts = [int(p) for p in self.parameters.get("permitted_entry_start", "09:45").split(":")]
        end_parts = [int(p) for p in self.parameters.get("permitted_entry_end", "14:00").split(":")]
        entry_start_time = time(start_parts[0], start_parts[1])
        entry_end_time = time(end_parts[0], end_parts[1])

        signals: list[Signal] = []
        trades_per_day: dict[date, int] = {}
        max_trades = int(self.parameters.get("max_trades_per_day", 3))

        for i in range(slow_period, len(candles)):
            c = candles[i]
            prev = candles[i - 1]
            dt = datetime.fromtimestamp(c["time"], tz=ZoneInfo("UTC")).astimezone(IST)
            c_date = dt.date()
            c_time = dt.time()

            if not (entry_start_time <= c_time <= entry_end_time):
                continue
            if trades_per_day.get(c_date, 0) >= max_trades:
                continue

            f_ema = fast_ema[i]
            s_ema = slow_ema[i]

            # Bullish trend: Fast EMA > Slow EMA and price touches/pulls back to Fast EMA and closes green
            if f_ema > s_ema and prev["low"] <= f_ema and c["close"] > f_ema and c["close"] > c["open"]:
                entry = c["close"]
                sl = entry - sl_points
                tgt = entry + (sl_points * rr_ratio)
                signals.append(
                    Signal(
                        candle_index=i,
                        candle_time=c["time"],
                        symbol=symbol,
                        direction="LONG",
                        entry_price=round(entry, 2),
                        stop_loss=round(sl, 2),
                        target=round(tgt, 2),
                        reason=f"EMA Pullback to 20 EMA ({f_ema:.1f}) in Uptrend",
                        session_date=c_date,
                    )
                )
                trades_per_day[c_date] = trades_per_day.get(c_date, 0) + 1

            # Bearish trend: Fast EMA < Slow EMA and price bounces into Fast EMA and closes red
            elif f_ema < s_ema and prev["high"] >= f_ema and c["close"] < f_ema and c["close"] < c["open"]:
                entry = c["close"]
                sl = entry + sl_points
                tgt = entry - (sl_points * rr_ratio)
                signals.append(
                    Signal(
                        candle_index=i,
                        candle_time=c["time"],
                        symbol=symbol,
                        direction="SHORT",
                        entry_price=round(entry, 2),
                        stop_loss=round(sl, 2),
                        target=round(tgt, 2),
                        reason=f"EMA Rejection at 20 EMA ({f_ema:.1f}) in Downtrend",
                        session_date=c_date,
                    )
                )
                trades_per_day[c_date] = trades_per_day.get(c_date, 0) + 1

        return signals

    @staticmethod
    def _calc_ema(data: list[float], period: int) -> list[float]:
        ema = [0.0] * len(data)
        if len(data) < period:
            return ema
        multiplier = 2.0 / (period + 1.0)
        # SMA for initial value
        sma = sum(data[:period]) / period
        ema[period - 1] = sma
        for i in range(period, len(data)):
            ema[i] = (data[i] - ema[i - 1]) * multiplier + ema[i - 1]
        return ema


class InverseEmaPullbackStrategy(EmaPullbackStrategy):
    """Exact directional inverse of EmaPullbackStrategy.

    Original LONG  -> Inverse SHORT
    Original SHORT -> Inverse LONG

    Entry conditions, EMA calculations, timing restrictions, and daily trade
    limits remain identical; stop-loss and target are recalculated for the
    opposite direction.
    """

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "NIFTY 20/50 EMA Inverse Pullback"

    def generate_signals(
        self,
        candles: list[dict[str, Any]],
        symbol: str,
        previous_session_candles: list[dict[str, Any]] | None = None,
        range_candles: list[dict[str, Any]] | None = None,
    ) -> list[Signal]:
        original_signals = super().generate_signals(
            candles=candles,
            symbol=symbol,
            previous_session_candles=previous_session_candles,
            range_candles=range_candles,
        )

        sl_points = float(self.parameters.get("stop_loss_points", 25.0))
        rr_ratio = float(self.parameters.get("risk_reward_ratio", 1.5))

        inverse_signals: list[Signal] = []
        for sig in original_signals:
            entry = (
                float(candles[sig.candle_index]["close"])
                if 0 <= sig.candle_index < len(candles)
                else float(sig.entry_price)
            )
            if sig.direction == "LONG":
                inv_direction = "SHORT"
                inv_sl = round(entry + sl_points, 2)
                inv_target = round(entry - (sl_points * rr_ratio), 2)
                inv_reason = f"Inverse SHORT of ({sig.reason})"
            else:
                inv_direction = "LONG"
                inv_sl = round(entry - sl_points, 2)
                inv_target = round(entry + (sl_points * rr_ratio), 2)
                inv_reason = f"Inverse LONG of ({sig.reason})"

            inverse_signals.append(
                Signal(
                    candle_index=sig.candle_index,
                    candle_time=sig.candle_time,
                    symbol=sig.symbol,
                    direction=inv_direction,
                    entry_price=round(entry, 2),
                    stop_loss=inv_sl,
                    target=inv_target,
                    reason=inv_reason,
                    session_date=sig.session_date,
                )
            )

        return inverse_signals


class InverseStrategyMixin:
    """Base mixin providing exact directional signal inversion for non-MTF strategies.

    Original LONG  -> Inverse SHORT (maps to BUY PE in options)
    Original SHORT -> Inverse LONG  (maps to BUY CE in options)

    Risk distance and target distance are calculated symmetrically around the entry price,
    preserving exact structural risk sizing, parameters, and timing logic.
    """

    def _invert_signal_list(self, original_signals: list[Signal]) -> list[Signal]:
        default_sl = float(self.parameters.get("stop_loss_points", 25.0))
        rr_ratio = float(self.parameters.get("risk_reward_ratio", 2.0))

        inverse_signals: list[Signal] = []
        for sig in original_signals:
            entry = float(sig.entry_price)
            orig_risk = abs(entry - float(sig.stop_loss)) if sig.stop_loss is not None else 0.0
            if orig_risk <= 0.01:
                orig_risk = default_sl

            if sig.target is not None and abs(float(sig.target) - entry) > 0.01:
                target_dist = abs(float(sig.target) - entry)
            else:
                target_dist = round(orig_risk * rr_ratio, 2)

            if sig.direction == "LONG":
                inv_direction: Literal["LONG", "SHORT"] = "SHORT"
                inv_sl = round(entry + orig_risk, 2)
                inv_target = round(entry - target_dist, 2)
                inv_reason = f"Inverse SHORT of ({sig.reason})"
            else:
                inv_direction = "LONG"
                inv_sl = round(entry - orig_risk, 2)
                inv_target = round(entry + target_dist, 2)
                inv_reason = f"Inverse LONG of ({sig.reason})"

            diag = dict(sig.diagnostics) if getattr(sig, "diagnostics", None) else {}
            diag["is_inverse"] = True
            diag["original_direction"] = sig.direction

            inverse_signals.append(
                Signal(
                    candle_index=sig.candle_index,
                    candle_time=sig.candle_time,
                    symbol=sig.symbol,
                    direction=inv_direction,
                    entry_price=round(entry, 2),
                    stop_loss=inv_sl,
                    target=inv_target,
                    reason=inv_reason,
                    session_date=sig.session_date,
                    orb_high=getattr(sig, "orb_high", 0.0),
                    orb_low=getattr(sig, "orb_low", 0.0),
                    breakout_buffer=getattr(sig, "breakout_buffer", 1.0),
                    entry_extension=getattr(sig, "entry_extension", 0.0),
                    atr_value=getattr(sig, "atr_value", 0.0),
                    stop_loss_mode=getattr(sig, "stop_loss_mode", "structure"),
                    setup_candle_time=getattr(sig, "setup_candle_time", None),
                    setup_confirmed_time=getattr(sig, "setup_confirmed_time", None),
                    setup_timeframe=getattr(sig, "setup_timeframe", None),
                    confirmation_timeframe=getattr(sig, "confirmation_timeframe", None),
                    diagnostics=diag,
                )
            )
        return inverse_signals

    def generate_signals(
        self,
        candles: list[dict[str, Any]],
        symbol: str,
        previous_session_candles: list[dict[str, Any]] | None = None,
        range_candles: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> list[Signal]:
        call_kwargs: dict[str, Any] = {}
        sig = inspect.signature(super().generate_signals)
        if "previous_session_candles" in sig.parameters:
            call_kwargs["previous_session_candles"] = previous_session_candles
        if "range_candles" in sig.parameters:
            call_kwargs["range_candles"] = range_candles
        for k, v in kwargs.items():
            if k in sig.parameters:
                call_kwargs[k] = v

        original_signals = super().generate_signals(candles, symbol=symbol, **call_kwargs)
        return self._invert_signal_list(original_signals)


class InverseMtfStrategyMixin(InverseStrategyMixin):
    """Mixin providing exact directional signal inversion for multi-timeframe strategies."""

    def generate_multi_timeframe_signals(
        self,
        setup_candles: list[dict[str, Any]],
        entry_candles: list[dict[str, Any]],
        range_candles: list[dict[str, Any]] | None = None,
        symbol: str = "NIFTY 50",
        previous_session_candles: list[dict[str, Any]] | None = None,
    ) -> list[Signal]:
        if hasattr(super(), "generate_multi_timeframe_signals"):
            sig = inspect.signature(super().generate_multi_timeframe_signals)
            call_kwargs: dict[str, Any] = {}
            if "setup_candles" in sig.parameters:
                call_kwargs["setup_candles"] = setup_candles
            if "entry_candles" in sig.parameters:
                call_kwargs["entry_candles"] = entry_candles
            if "range_candles" in sig.parameters:
                call_kwargs["range_candles"] = range_candles
            if "symbol" in sig.parameters:
                call_kwargs["symbol"] = symbol
            if "previous_session_candles" in sig.parameters and previous_session_candles is not None:
                call_kwargs["previous_session_candles"] = previous_session_candles
            original_signals = super().generate_multi_timeframe_signals(**call_kwargs)
        else:
            call_kwargs = {}
            sig = inspect.signature(super().generate_signals)
            if "setup_candles" in sig.parameters:
                call_kwargs["setup_candles"] = setup_candles
            if "range_candles" in sig.parameters:
                call_kwargs["range_candles"] = range_candles
            if "previous_session_candles" in sig.parameters and previous_session_candles is not None:
                call_kwargs["previous_session_candles"] = previous_session_candles
            original_signals = super().generate_signals(
                candles=entry_candles,
                symbol=symbol,
                **call_kwargs,
            )
        return self._invert_signal_list(original_signals)


class InverseOrbFailedBreakoutsWF1Strategy(InverseMtfStrategyMixin, OrbVersion2Strategy_FailedBreakouts_WF1):
    """Exact directional inverse of ORB FailedBreakouts WF v1."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "ORB FailedBreakouts WF v1 (Inverse)"


class InverseOrbMultiTimeframeV2_3PrunedWF1Strategy(InverseMtfStrategyMixin, OrbVersion2Strategy_v2_3_Pruned_WF1):
    """Exact directional inverse of ORB Multi-Timeframe v2.3 Pruned WF v1."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "ORB Multi-Timeframe v2.3 Pruned WF v1 (Inverse)"


class InverseOrbDirectionalTimingWF1Strategy(InverseMtfStrategyMixin, OrbVersion2Strategy_DirectionalTiming_WF1):
    """Exact directional inverse of ORB DirectionalTiming WF v1."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "ORB DirectionalTiming WF v1 (Inverse)"


class InverseOrbVersion2Strategy_v2_3(InverseMtfStrategyMixin, OrbVersion2Strategy_v2_3):
    """Exact directional inverse of ORB Multi-Timeframe v2.3 (OrbVersion2Strategy_v2_3)."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "ORB Multi-Timeframe v2.3 (OrbVersion2Strategy_v2_3) (Inverse)"


class InverseOrbVersion2Strategy_CodeFixes(InverseMtfStrategyMixin, OrbVersion2Strategy_CodeFixes):
    """Exact directional inverse of OrbVersion2Strategy_CodeFixes."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "OrbVersion2Strategy_CodeFixes (Inverse)"


class InverseOrbVersion2Strategy_DirectionalTiming(InverseMtfStrategyMixin, OrbVersion2Strategy_DirectionalTiming):
    """Exact directional inverse of OrbVersion2Strategy_DirectionalTiming."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "OrbVersion2Strategy_DirectionalTiming (Inverse)"


class InverseOrbVersion2Strategy_FailedBreakouts(InverseMtfStrategyMixin, OrbVersion2Strategy_FailedBreakouts):
    """Exact directional inverse of OrbVersion2Strategy_FailedBreakouts."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "OrbVersion2Strategy_FailedBreakouts (Inverse)"


class InverseOrbVersion2Strategy_ChartReveals(InverseMtfStrategyMixin, OrbVersion2Strategy_ChartReveals):
    """Exact directional inverse of OrbVersion2Strategy_ChartReveals."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "OrbVersion2Strategy_ChartReveals (Inverse)"


class InverseOrbVersion2_2Strategy(InverseMtfStrategyMixin, OrbVersion2_2Strategy):
    """Exact directional inverse of ORB Multi-Timeframe v2.2 (Chronological HTF/LTF + Prev-Extreme)."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "ORB Multi-Timeframe v2.2 (Chronological HTF/LTF + Prev-Extreme) (Inverse)"


class InverseOrbVersion2Strategy(InverseMtfStrategyMixin, OrbVersion2Strategy):
    """Exact directional inverse of ORB Multi-Timeframe v0.2 (HTF Setup / LTF Entry)."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "ORB Multi-Timeframe v0.2 (HTF Setup / LTF Entry) (Inverse)"


class InverseOrbVersion1Strategy(InverseStrategyMixin, OrbVersion1Strategy):
    """Exact directional inverse of ORB-version1."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "ORB-version1 (Inverse)"


class InverseIndiaOrbPdhPdlStrategy(InverseStrategyMixin, IndiaOrbPdhPdlStrategy):
    """Exact directional inverse of India 15m ORB + PDH/PDL Strategy."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "India 15m ORB + PDH/PDL Strategy (Inverse)"


class InverseOrbBaselineStrategy(InverseStrategyMixin, OrbVersion1Strategy):
    """Exact directional inverse of ORB Baseline v0.1 (Unconstrained)."""

    def __init__(self, parameters: dict[str, Any] | None = None):
        super().__init__(parameters)
        self.name = "ORB Baseline v0.1 (Unconstrained) (Inverse)"


def get_strategy_engine(strategy_type: str, parameters: dict[str, Any]) -> BaseStrategy:
    st = (strategy_type or "").lower()
    if st in ("orb_baseline", "strat_orb_baseline"):
        return OrbVersion1Strategy(parameters)
    elif st in ("orb_version1", "orb-version1", "orb_v1", "orb", "strat_orb_version1"):
        return OrbVersion1Strategy(parameters)
    elif st in ("orb_version2", "orb-version2", "orb_v2", "strat_orb_version2"):
        return OrbVersion2Strategy(parameters)
    elif st in (
        "orb_version2_2",
        "orb_version2.2",
        "orb-version2.2",
        "orb-version2_2",
        "orb_v2_2",
        "orb_v2.2",
        "orbversion2.2",
        "orbversion2_2",
        "strat_orb_version2_2",
        "strat_orb_v2_2",
    ):
        return OrbVersion2_2Strategy(parameters)
    elif st in (
        "orb_version2_failed_breakouts",
        "orb-version2-failed-breakouts",
        "orb_v2_failed_breakouts",
        "orbversion2strategy_failedbreakouts",
        "strat_orb_v2_failed_breakouts",
        "strat_orb_version2_failed_breakouts",
    ):
        return OrbVersion2Strategy_FailedBreakouts(parameters)
    elif st in (
        "orb_version2_chart_reveals",
        "orb-version2-chart-reveals",
        "orb_v2_chart_reveals",
        "orbversion2strategy_chartreveals",
        "orb_version2_individual_charts",
        "orbversion2strategy_individualcharts",
        "strat_orb_v2_chart_reveals",
        "strat_orb_version2_chart_reveals",
    ):
        return OrbVersion2Strategy_ChartReveals(parameters)
    elif st in (
        "orb_version2_directional_timing",
        "orb-version2-directional-timing",
        "orb_v2_directional_timing",
        "orbversion2strategy_directionaltiming",
        "strat_orb_v2_directional_timing",
        "strat_orb_version2_directional_timing",
    ):
        return OrbVersion2Strategy_DirectionalTiming(parameters)
    elif st in (
        "orb_version2_code_fixes",
        "orb-version2-code-fixes",
        "orb_v2_code_fixes",
        "orbversion2strategy_codefixes",
        "strat_orb_v2_code_fixes",
        "strat_orb_version2_code_fixes",
    ):
        return OrbVersion2Strategy_CodeFixes(parameters)
    elif st in (
        "orb_version2_3",
        "orb_version2.3",
        "orb-version2.3",
        "orb-version2_3",
        "orb_v2_3",
        "orb_v2.3",
        "orbversion2.3",
        "orbversion2_3",
        "orbversion2strategy_v2_3",
        "strat_orb_version2_3",
        "strat_orb_v2_3",
    ):
        return OrbVersion2Strategy_v2_3(parameters)
    elif st in (
        "orb_v2_failed_wf1",
        "orb-v2-failed-wf1",
        "orb_version2_failed_wf1",
        "orbversion2strategy_failedbreakouts_wf1",
        "strat_orb_v2_failed_wf1",
        "strat_orb_version2_failed_wf1",
    ):
        return OrbVersion2Strategy_FailedBreakouts_WF1(parameters)
    elif st in (
        "orb_v2_timing_wf1",
        "orb-v2-timing-wf1",
        "orb_version2_timing_wf1",
        "orbversion2strategy_directionaltiming_wf1",
        "strat_orb_v2_timing_wf1",
        "strat_orb_version2_timing_wf1",
    ):
        return OrbVersion2Strategy_DirectionalTiming_WF1(parameters)
    elif st in (
        "orb_v2_3_pruned_wf1",
        "orb-v2-3-pruned-wf1",
        "orb_version2_3_pruned_wf1",
        "orbversion2strategy_v2_3_pruned_wf1",
        "strat_orb_v2_3_pruned_wf1",
        "strat_orb_version2_3_pruned_wf1",
    ):
        return OrbVersion2Strategy_v2_3_Pruned_WF1(parameters)
    elif st in (
        "india_orb_pdh_pdl",
        "orb_pdh_pdl",
        "strat_india_orb_pdh_pdl",
        "india-orb-pdh-pdl",
        "india_15m_orb_pdh_pdl",
    ):
        return IndiaOrbPdhPdlStrategy(parameters)
    elif st in (
        "ema_pullback",
        "ema_trend_pullback",
        "strat_ema_trend_pullback",
        "strat_ema_pullback",
    ):
        return EmaPullbackStrategy(parameters)
    elif st in (
        "inverse_ema_pullback",
        "inverse_ema_trend_pullback",
        "ema_inverse_pullback",
        "inverseemapullbackstrategy",
        "strat_inverse_ema_pullback",
        "strat_inverse_ema_trend_pullback",
    ):
        return InverseEmaPullbackStrategy(parameters)
    elif st in (
        "inverse_orb_v2_failed_wf1",
        "inverse-orb-v2-failed-wf1",
        "inverse_orb_version2_failed_wf1",
        "inverse_orbversion2strategy_failedbreakouts_wf1",
        "strat_inverse_orb_v2_failed_wf1",
    ):
        return InverseOrbFailedBreakoutsWF1Strategy(parameters)
    elif st in (
        "inverse_orb_v2_3_pruned_wf1",
        "inverse-orb-v2-3-pruned-wf1",
        "inverse_orb_version2_3_pruned_wf1",
        "inverse_orbversion2strategy_v2_3_pruned_wf1",
        "strat_inverse_orb_v2_3_pruned_wf1",
    ):
        return InverseOrbMultiTimeframeV2_3PrunedWF1Strategy(parameters)
    elif st in (
        "inverse_orb_v2_timing_wf1",
        "inverse-orb-v2-timing-wf1",
        "inverse_orb_version2_timing_wf1",
        "inverse_orbversion2strategy_directionaltiming_wf1",
        "strat_inverse_orb_v2_timing_wf1",
    ):
        return InverseOrbDirectionalTimingWF1Strategy(parameters)
    elif st in (
        "inverse_orb_version2_3",
        "inverse_orb_version2.3",
        "inverse-orb-version2.3",
        "inverse-orb-version2_3",
        "inverse_orb_v2_3",
        "inverse_orb_v2.3",
        "inverse_orbversion2.3",
        "inverse_orbversion2_3",
        "inverse_orbversion2strategy_v2_3",
        "strat_inverse_orb_version2_3",
    ):
        return InverseOrbVersion2Strategy_v2_3(parameters)
    elif st in (
        "inverse_orb_version2_code_fixes",
        "inverse-orb-version2-code-fixes",
        "inverse_orb_v2_code_fixes",
        "inverse_orbversion2strategy_codefixes",
        "strat_inverse_orb_v2_code_fixes",
    ):
        return InverseOrbVersion2Strategy_CodeFixes(parameters)
    elif st in (
        "inverse_orb_version2_directional_timing",
        "inverse-orb-version2-directional-timing",
        "inverse_orb_v2_directional_timing",
        "inverse_orbversion2strategy_directionaltiming",
        "strat_inverse_orb_v2_directional_timing",
    ):
        return InverseOrbVersion2Strategy_DirectionalTiming(parameters)
    elif st in (
        "inverse_orb_version2_failed_breakouts",
        "inverse-orb-version2-failed-breakouts",
        "inverse_orb_v2_failed_breakouts",
        "inverse_orbversion2strategy_failedbreakouts",
        "strat_inverse_orb_v2_failed_breakouts",
    ):
        return InverseOrbVersion2Strategy_FailedBreakouts(parameters)
    elif st in (
        "inverse_orb_version2_chart_reveals",
        "inverse-orb-version2-chart-reveals",
        "inverse_orb_v2_chart_reveals",
        "inverse_orbversion2strategy_chartreveals",
        "inverse_orb_version2_individual_charts",
        "inverse_orbversion2strategy_individualcharts",
        "strat_inverse_orb_v2_chart_reveals",
    ):
        return InverseOrbVersion2Strategy_ChartReveals(parameters)
    elif st in (
        "inverse_orb_version2_2",
        "inverse_orb_version2.2",
        "inverse-orb-version2.2",
        "inverse-orb-version2_2",
        "inverse_orb_v2_2",
        "inverse_orb_v2.2",
        "inverse_orbversion2.2",
        "inverse_orbversion2_2",
        "strat_inverse_orb_version2_2",
    ):
        return InverseOrbVersion2_2Strategy(parameters)
    elif st in (
        "inverse_orb_version2",
        "inverse-orb-version2",
        "inverse_orb_v2",
        "strat_inverse_orb_version2",
    ):
        return InverseOrbVersion2Strategy(parameters)
    elif st in (
        "inverse_orb_version1",
        "inverse-orb-version1",
        "inverse_orb_v1",
        "strat_inverse_orb_version1",
    ):
        return InverseOrbVersion1Strategy(parameters)
    elif st in (
        "inverse_india_orb_pdh_pdl",
        "inverse_orb_pdh_pdl",
        "strat_inverse_india_orb_pdh_pdl",
    ):
        return InverseIndiaOrbPdhPdlStrategy(parameters)
    elif st in (
        "inverse_orb_baseline",
        "strat_inverse_orb_baseline",
    ):
        return InverseOrbBaselineStrategy(parameters)
    raise ValueError(
        f"Unknown strategy type '{strategy_type}'. Valid types: orb_version1, orb_version2, orb_version2_2, "
        f"orb_version2_failed_breakouts, orb_version2_chart_reveals, orb_version2_directional_timing, "
        f"orb_version2_code_fixes, orb_version2_3, orb_v2_failed_wf1, orb_v2_timing_wf1, orb_v2_3_pruned_wf1, "
        f"india_orb_pdh_pdl, ema_pullback, inverse_ema_pullback, and corresponding inverse strategies."
    )


