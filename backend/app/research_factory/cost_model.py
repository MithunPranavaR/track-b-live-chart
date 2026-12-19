"""Versioned Config-Driven NSE Cash Equity Cost Model (CNC Delivery & MIS Intraday).

Reads `backend/config/research_cost_model_v1.yaml` and computes itemized statutory charges,
brokerage, DP charges, GST, and liquidity-tier adverse slippage with exact 2x stress testing.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml

COST_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "research_cost_model_v1.yaml"

SWING_CANONICAL_PROFILE = "SWING_CNC_1_TO_5_SESSIONS"
SWING_MAX_HOLD_SESSIONS = 5
SWING_SUPPORTED_HORIZONS: tuple[int, ...] = (1, 2, 3, 4, 5)


class SwingScopeViolationError(ValueError):
    """Raised when an active research experiment violates the SWING_CNC_1_TO_5_SESSIONS lock."""


def enforce_swing_scope_lock(
    *,
    max_hold_sessions: int,
    settlement_mode: str = "CNC_DELIVERY",
) -> None:
    """Hard-enforce absolute NSE long-only cash-equity swing scope (1–5 sessions, CNC delivery only)."""
    sm = str(settlement_mode or "").strip().upper()
    if sm != "CNC_DELIVERY":
        raise SwingScopeViolationError(
            f"SCOPE VIOLATION: Active profile {SWING_CANONICAL_PROFILE} permits ONLY CNC_DELIVERY charges; "
            f"got '{sm}'. Standalone MIS intraday strategies are excluded from the swing engine."
        )
    if int(max_hold_sessions) < 1 or int(max_hold_sessions) > SWING_MAX_HOLD_SESSIONS:
        raise SwingScopeViolationError(
            f"SCOPE VIOLATION: Active profile {SWING_CANONICAL_PROFILE} caps holding period at "
            f"1..{SWING_MAX_HOLD_SESSIONS} NSE sessions; got {max_hold_sessions}D. "
            f"Longer feature lookbacks are permitted, but simulated holding horizon must be <= 5 sessions."
        )


@dataclass(frozen=True)
class LoadedResearchGovernance:
    raw: dict[str, Any]
    cost_model_version: str
    config_sha256: str
    locked_gates: dict[str, Any]
    sealed_holdout: dict[str, Any]
    default_execution: dict[str, Any]


_CACHED_GOV: LoadedResearchGovernance | None = None


def load_research_governance(*, force_reload: bool = False) -> LoadedResearchGovernance:
    global _CACHED_GOV
    if _CACHED_GOV is not None and not force_reload:
        return _CACHED_GOV
    with COST_CONFIG_PATH.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    gov = LoadedResearchGovernance(
        raw=raw,
        cost_model_version=str(raw["cost_model_version"]),
        config_sha256=hashlib.sha256(canonical).hexdigest()[:16],
        locked_gates=dict(raw["locked_pass_gates"]),
        sealed_holdout=dict(raw["sealed_holdout"]),
        default_execution=dict(raw["default_execution"]),
    )
    _CACHED_GOV = gov
    return gov


def _to_date(val: date | datetime | str | None) -> date:
    if val is None:
        return date(2026, 12, 18)
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    return date.fromisoformat(str(val)[:10])


@dataclass(frozen=True)
class RoundTripCostResult:
    cost_model_version: str
    broker_profile: str
    settlement_mode: str
    liquidity_bucket: str
    cost_multiplier: float
    slippage_multiplier: float
    buy_turnover: float
    sell_turnover: float
    entry_price_fill: float
    exit_price_fill: float
    brokerage: float
    stt: float
    stamp_duty: float
    exchange_txn: float
    ipft: float
    sebi_fee: float
    gst: float
    dp_charge: float
    slippage_cost: float
    statutory_and_broker_cost: float
    total_cost_inr: float
    total_cost_pct: float
    gross_pnl_inr: float
    net_pnl_inr: float
    gross_ret_pct: float
    net_ret_pct: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "cost_model_version": self.cost_model_version,
            "broker_profile": self.broker_profile,
            "settlement_mode": self.settlement_mode,
            "liquidity_bucket": self.liquidity_bucket,
            "cost_multiplier": self.cost_multiplier,
            "slippage_multiplier": self.slippage_multiplier,
            "buy_turnover": round(self.buy_turnover, 2),
            "sell_turnover": round(self.sell_turnover, 2),
            "brokerage": round(self.brokerage, 2),
            "stt": round(self.stt, 2),
            "stamp_duty": round(self.stamp_duty, 2),
            "exchange_txn": round(self.exchange_txn, 2),
            "ipft": round(self.ipft, 4),
            "sebi_fee": round(self.sebi_fee, 4),
            "gst": round(self.gst, 2),
            "dp_charge": round(self.dp_charge, 2),
            "slippage_cost": round(self.slippage_cost, 2),
            "statutory_and_broker_cost": round(self.statutory_and_broker_cost, 2),
            "total_cost_inr": round(self.total_cost_inr, 2),
            "total_cost_pct": round(self.total_cost_pct, 4),
        }


class ResearchCostEngine:
    """Config-driven Indian cash-equity cost calculator (Active default: CNC_DELIVERY only; MIS quarantined for historical audit)."""

    def __init__(
        self,
        broker_profile: str = "ZERODHA",
        settlement_mode: str = "CNC_DELIVERY",
        cost_multiplier: float = 1.0,
        slippage_multiplier: float = 1.0,
        *,
        allow_historical_audit_mis: bool = False,
    ) -> None:
        self.gov = load_research_governance()
        self.broker_profile = broker_profile.strip().upper()
        if self.broker_profile not in self.gov.raw["broker_profiles"]:
            raise ValueError(f"Unknown broker_profile '{self.broker_profile}'")
        self.settlement_mode = settlement_mode.strip().upper()
        if self.settlement_mode not in {"CNC_DELIVERY", "MIS_INTRADAY"}:
            raise ValueError(f"Unknown settlement_mode '{self.settlement_mode}'")
        if self.settlement_mode == "MIS_INTRADAY" and not allow_historical_audit_mis:
            raise SwingScopeViolationError(
                "MIS_INTRADAY is removed from active swing research. Use CNC_DELIVERY "
                "(or pass allow_historical_audit_mis=True strictly for historical audit)."
            )
        self.cost_multiplier = float(cost_multiplier)
        self.slippage_multiplier = float(slippage_multiplier)
        self._bprof = self.gov.raw["broker_profiles"][self.broker_profile]
        self._stat = self.gov.raw["statutory"]
        self._slip_map = self.gov.raw["slippage_bps_by_liquidity_bucket"]
        self._schedule = [
            (
                date.fromisoformat(str(r["from_date"])),
                date.fromisoformat(str(r["to_date"])),
                float(r["exchange_txn_rate"]),
                float(r["ipft_rate"]),
            )
            for r in self.gov.raw["nse_exchange_schedule"]
        ]

    @property
    def version(self) -> str:
        return self.gov.cost_model_version

    def _exchange_rates(self, td: date) -> tuple[float, float]:
        for lo, hi, ex_r, ipft_r in self._schedule:
            if lo <= td <= hi:
                return ex_r, ipft_r
        return self._schedule[-1][2], self._schedule[-1][3]

    def slippage_rate(self, liquidity_bucket: str) -> float:
        bps = float(self._slip_map.get(liquidity_bucket.upper(), self._slip_map["MID_CAP"]))
        return (bps / 10_000.0) * self.slippage_multiplier

    def compute_round_trip(
        self,
        *,
        quantity: int,
        entry_price_raw: float,
        exit_price_raw: float,
        entry_date: date | datetime | str,
        exit_date: date | datetime | str,
        liquidity_bucket: str = "MID_CAP",
    ) -> RoundTripCostResult:
        if quantity <= 0 or entry_price_raw <= 0 or exit_price_raw <= 0:
            raise ValueError("Quantity and raw entry/exit prices must be positive.")

        d_in = _to_date(entry_date)
        d_out = _to_date(exit_date)
        slip_r = self.slippage_rate(liquidity_bucket)

        # Adverse execution fill prices (buy higher, sell lower)
        entry_fill = entry_price_raw * (1.0 + slip_r)
        exit_fill = exit_price_raw * max(0.01, 1.0 - slip_r)

        buy_raw_val = entry_price_raw * quantity
        sell_raw_val = exit_price_raw * quantity
        buy_val = entry_fill * quantity
        sell_val = exit_fill * quantity
        slippage_cost = (buy_val - buy_raw_val) + (sell_raw_val - sell_val)

        is_cnc = self.settlement_mode == "CNC_DELIVERY"
        seg = self._stat["delivery_cnc"] if is_cnc else self._stat["intraday_mis"]
        gst_rate = float(self._stat["gst_rate"])
        sebi_rate = float(self._stat["sebi_turnover_rate"])

        def _leg_brok(turnover: float) -> float:
            if is_cnc:
                flat = float(self._bprof["delivery_brokerage_flat_inr"])
                pct_cap = float(self._bprof["delivery_brokerage_pct_cap"])
            else:
                flat = float(self._bprof["intraday_brokerage_flat_inr"])
                pct_cap = float(self._bprof["intraday_brokerage_pct_cap"])
            if flat <= 0.0:
                return 0.0
            return min(flat, turnover * pct_cap) if pct_cap > 0 else flat

        brok_in = _leg_brok(buy_val)
        brok_out = _leg_brok(sell_val)
        brokerage = brok_in + brok_out

        stt = buy_val * float(seg["stt_buy_rate"]) + sell_val * float(seg["stt_sell_rate"])
        stamp_duty = buy_val * float(seg["stamp_duty_buy_rate"])

        ex_in, ipft_in = self._exchange_rates(d_in)
        ex_out, ipft_out = self._exchange_rates(d_out)
        exchange_txn = buy_val * ex_in + sell_val * ex_out
        ipft = buy_val * ipft_in + sell_val * ipft_out
        sebi_fee = (buy_val + sell_val) * sebi_rate

        gst_base = brokerage + exchange_txn + sebi_fee + (ipft if self._bprof.get("gst_includes_ipft") else 0.0)
        gst = gst_base * gst_rate
        dp_charge = float(self._bprof["delivery_dp_sell_inclusive_inr"]) if is_cnc else float(self._bprof["intraday_dp_sell_inclusive_inr"])

        stat_and_brok = (brokerage + stt + stamp_duty + exchange_txn + ipft + sebi_fee + gst + dp_charge) * self.cost_multiplier
        # Scale itemized components consistently when cost_multiplier != 1.0
        cm = self.cost_multiplier
        total_cost = stat_and_brok + slippage_cost
        gross_pnl = sell_raw_val - buy_raw_val
        net_pnl = gross_pnl - total_cost
        gross_ret_pct = ((exit_price_raw / entry_price_raw) - 1.0) * 100.0
        net_ret_pct = (net_pnl / buy_raw_val) * 100.0
        total_cost_pct = (total_cost / buy_raw_val) * 100.0

        return RoundTripCostResult(
            cost_model_version=self.version,
            broker_profile=self.broker_profile,
            settlement_mode=self.settlement_mode,
            liquidity_bucket=liquidity_bucket.upper(),
            cost_multiplier=self.cost_multiplier,
            slippage_multiplier=self.slippage_multiplier,
            buy_turnover=buy_val,
            sell_turnover=sell_val,
            entry_price_fill=entry_fill,
            exit_price_fill=exit_fill,
            brokerage=brokerage * cm,
            stt=stt * cm,
            stamp_duty=stamp_duty * cm,
            exchange_txn=exchange_txn * cm,
            ipft=ipft * cm,
            sebi_fee=sebi_fee * cm,
            gst=gst * cm,
            dp_charge=dp_charge * cm,
            slippage_cost=slippage_cost,
            statutory_and_broker_cost=stat_and_brok,
            total_cost_inr=total_cost,
            total_cost_pct=total_cost_pct,
            gross_pnl_inr=gross_pnl,
            net_pnl_inr=net_pnl,
            gross_ret_pct=gross_ret_pct,
            net_ret_pct=net_ret_pct,
        )
