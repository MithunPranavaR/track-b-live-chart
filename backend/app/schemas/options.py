"""Pydantic schemas for Market Lab — Options Lab."""
from __future__ import annotations

from datetime import date
from typing import Any, Literal
from pydantic import BaseModel, Field, model_validator


class OptionBacktestConfigIn(BaseModel):
    underlying_key: str = Field(default="NSE_INDEX|Nifty 50", description="Underlying instrument key")
    underlying_symbol: str = Field(default="NIFTY 50", description="Underlying display symbol")
    strategy_id: str = Field(default="strat_ema_trend_pullback", description="Underlying strategy ID")
    strategy_version: int | str | None = None
    signal_timeframe: str = Field(default="15m", description="Timeframe for underlying strategy signals")
    option_timeframe: str = Field(default="5m", description="Timeframe for option contract premium candles")
    start_date: date = Field(default=date(2026, 10, 15))
    end_date: date = Field(default=date(2026, 11, 13))

    # Direction mapping (Long-option buying only in v1)
    direction_mapping: Literal["both", "ce_only", "pe_only", "inverse"] = Field(
        default="both",
        description="LONG->BUY CE, SHORT->BUY PE ('both'), 'ce_only', 'pe_only', or 'inverse'",
    )

    # Expiry & Strike Selection
    expiry_policy: Literal[
        "fixed_expiry",
        "nearest_weekly",
        "next_weekly",
        "current_monthly",
        "min_dte",
    ] = Field(default="nearest_weekly")
    fixed_expiry_date: str | None = Field(default="2026-11-17")
    min_dte: int = Field(default=0, ge=0, le=90)
    max_dte: int = Field(default=45, ge=1, le=365)
    strike_selection: Literal[
        "ATM",
        "ITM_1",
        "ITM_2",
        "OTM_1",
        "OTM_2",
        "STRIKE_OFFSET",
        "TARGET_PREMIUM",
    ] = Field(default="ATM")
    strike_offset_steps: int = Field(
        default=0,
        ge=-10,
        le=10,
        description="Signed moneyness offset steps (+1 = 1 step OTM, -1 = 1 step ITM)",
    )
    target_premium: float = Field(default=150.0, ge=5.0)
    min_option_volume: int = Field(default=0, ge=0)
    min_option_oi: int = Field(default=0, ge=0)

    # Capital & Position Sizing
    initial_capital: float = Field(default=100000.0, ge=10000.0)
    sizing_mode: Literal["fixed_lots", "risk_pct", "capital_pct", "fixed_capital_per_trade"] = Field(
        default="risk_pct"
    )
    fixed_lots: int = Field(default=1, ge=1, le=100)
    risk_pct_per_trade: float = Field(default=2.0, ge=0.1, le=25.0)
    capital_pct_per_trade: float = Field(default=25.0, ge=1.0, le=100.0)
    fixed_capital_per_trade: float = Field(default=25000.0, ge=5000.0)
    max_lots_per_trade: int = Field(default=10, ge=1, le=200)
    max_trades_per_day: int = Field(default=3, ge=1, le=20)

    # Option Premium Risk & Exit Controls
    stop_loss_mode: Literal["pct", "points"] = Field(default="pct")
    premium_stop_loss_pct: float = Field(default=25.0, ge=0.5, le=100.0)
    premium_stop_loss_points: float = Field(default=30.0, ge=0.5)
    target_mode: Literal["pct", "points", "rr"] = Field(default="rr")
    premium_target_pct: float = Field(default=50.0, ge=0.5, le=1000.0)
    premium_target_points: float = Field(default=60.0, ge=0.5)
    risk_reward_ratio: float = Field(default=2.0, ge=0.1, le=50.0)
    enable_trailing_stop: bool = Field(default=False)
    trailing_stop_activation_pct: float = Field(default=25.0, ge=0.5)
    trailing_stop_lock_pct: float = Field(default=10.0, ge=0.0)
    enable_breakeven_stop: bool = Field(default=True)
    breakeven_trigger_pct: float = Field(default=20.0, ge=0.5)
    enable_underlying_invalidation: bool = Field(default=True)
    max_holding_bars: int = Field(default=36, ge=1, le=500)
    max_trade_loss_amount: float = Field(default=0.0, ge=0.0)
    exit_days_before_expiry: int = Field(default=0, ge=0, le=10)
    intraday_squareoff: bool = Field(default=True)

    # Execution & Slippage Model
    execution_model: Literal[
        "NEXT_BAR_OPEN_WITH_SLIPPAGE",
        "FIXED_TICK_SLIPPAGE",
        "FIXED_PERCENT_SLIPPAGE",
        "CONSERVATIVE_SPREAD_PROXY",
    ] = Field(default="NEXT_BAR_OPEN_WITH_SLIPPAGE")
    slippage_points: float = Field(default=0.50, ge=0.0)
    slippage_ticks: int = Field(default=2, ge=0)
    slippage_pct: float = Field(default=0.50, ge=0.0)
    spread_proxy_pct: float = Field(default=0.75, ge=0.0)
    collision_policy: Literal["conservative_stop_first", "bar_trend"] = Field(
        default="conservative_stop_first"
    )
    brokerage_per_order: float = Field(default=20.0, ge=0.0)
    parameters_override: dict[str, Any] | None = None
    strategy_parameters: dict[str, Any] | None = None

    @model_validator(mode="before")
    @classmethod
    def _normalize_aliases(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out = dict(data)
        if "strategy_parameters" in out and not out.get("parameters_override"):
            out["parameters_override"] = out["strategy_parameters"]
        if "parameters_override" in out and not out.get("strategy_parameters"):
            out["strategy_parameters"] = out["parameters_override"]

        # Flexible date normalization for start_date & end_date (supports ISO, DD-MM-YYYY, DD/MM/YYYY)
        for date_field in ("start_date", "end_date"):
            if date_field in out and out[date_field] is not None:
                raw_d = out[date_field]
                if isinstance(raw_d, str):
                    raw_s = raw_d.strip()
                    parsed = None
                    try:
                        parsed = date.fromisoformat(raw_s[:10])
                    except Exception:
                        pass
                    if parsed is None:
                        for sep in ("-", "/", "."):
                            parts = raw_s.split(sep)
                            if len(parts) == 3:
                                try:
                                    if len(parts[0]) == 4:
                                        parsed = date(int(parts[0]), int(parts[1]), int(parts[2]))
                                        break
                                    elif len(parts[2]) == 4:
                                        parsed = date(int(parts[2]), int(parts[1]), int(parts[0]))
                                        break
                                except Exception:
                                    pass
                    if parsed is not None:
                        out[date_field] = parsed

        # Normalize strategy_version
        if "strategy_version" in out:
            sv = out["strategy_version"]
            if sv is None or sv == "":
                out["strategy_version"] = None
            elif isinstance(sv, str):
                cleaned = sv.lower().lstrip("v").strip()
                try:
                    out["strategy_version"] = int(cleaned) if cleaned else None
                except Exception:
                    out["strategy_version"] = None

        # Normalize direction_mapping aliases
        dm = str(out.get("direction_mapping", "both")).upper()
        dm_map = {
            "STANDARD_LONG_CE_SHORT_PE": "both",
            "BOTH": "both",
            "INVERSE_LONG_PE_SHORT_CE": "inverse",
            "INVERSE": "inverse",
            "CE_ONLY": "ce_only",
            "PE_ONLY": "pe_only",
        }
        if dm in dm_map:
            out["direction_mapping"] = dm_map[dm]

        # Normalize expiry_mode -> expiry_policy
        if "expiry_mode" in out and "expiry_policy" not in out:
            em = str(out.get("expiry_mode")).upper()
            em_map = {
                "NEAREST_WEEKLY": "nearest_weekly",
                "NEXT_WEEKLY": "next_weekly",
                "MONTHLY": "current_monthly",
                "SPECIFIC_EXPIRY": "fixed_expiry",
            }
            out["expiry_policy"] = em_map.get(em, "nearest_weekly")

        if "expiry_policy" in out:
            ep = str(out["expiry_policy"]).lower()
            ep_valid = {"fixed_expiry", "nearest_weekly", "next_weekly", "current_monthly", "min_dte"}
            if ep in ep_valid:
                out["expiry_policy"] = ep

        if "specific_expiry_date" in out and out.get("specific_expiry_date"):
            out["fixed_expiry_date"] = out["specific_expiry_date"]

        # Normalize strike_selection_mode -> strike_selection
        if "strike_selection_mode" in out and "strike_selection" not in out:
            out["strike_selection"] = out["strike_selection_mode"]

        if "strike_selection" in out:
            ss = str(out["strike_selection"]).upper()
            ss_valid = {"ATM", "ITM_1", "ITM_2", "OTM_1", "OTM_2", "STRIKE_OFFSET", "TARGET_PREMIUM"}
            if ss in ss_valid:
                out["strike_selection"] = ss

        # Normalize sizing_mode
        sm = str(out.get("sizing_mode", "risk_pct")).upper()
        sm_map = {
            "FIXED_LOTS": "fixed_lots",
            "RISK_BASED_LOTS": "risk_pct",
            "RISK_PCT": "risk_pct",
            "PREMIUM_BUDGET_CAP": "capital_pct",
            "CAPITAL_PCT": "capital_pct",
            "FIXED_CAPITAL_PER_TRADE": "fixed_capital_per_trade",
        }
        if sm in sm_map:
            out["sizing_mode"] = sm_map[sm]

        # Normalize stop_loss_mode & stop_loss_value
        slm = str(out.get("stop_loss_mode", "pct")).upper()
        if slm in ("PERCENT_BELOW_ENTRY", "PCT"):
            out["stop_loss_mode"] = "pct"
            if "stop_loss_value" in out and out["stop_loss_value"] is not None:
                out["premium_stop_loss_pct"] = max(0.5, min(100.0, float(out["stop_loss_value"])))
        elif slm in ("POINTS_BELOW_ENTRY", "POINTS"):
            out["stop_loss_mode"] = "points"
            if "stop_loss_value" in out and out["stop_loss_value"] is not None:
                out["premium_stop_loss_points"] = max(0.5, float(out["stop_loss_value"]))
        elif slm == "UNDERLYING_INVALIDATION":
            out["stop_loss_mode"] = "pct"
            out["enable_underlying_invalidation"] = True
        else:
            out["stop_loss_mode"] = "pct"

        # Normalize target_mode & target_value
        tm = str(out.get("target_mode", "rr")).upper()
        if tm in ("PERCENT_ABOVE_ENTRY", "PCT"):
            out["target_mode"] = "pct"
            if "target_value" in out and out["target_value"] is not None:
                out["premium_target_pct"] = max(0.5, min(1000.0, float(out["target_value"])))
        elif tm in ("POINTS_ABOVE_ENTRY", "POINTS"):
            out["target_mode"] = "points"
            if "target_value" in out and out["target_value"] is not None:
                out["premium_target_points"] = max(0.5, float(out["target_value"]))
        elif tm in ("RISK_REWARD_MULTIPLE", "RR"):
            out["target_mode"] = "rr"
            if "target_value" in out and out["target_value"] is not None:
                out["risk_reward_ratio"] = max(0.1, min(50.0, float(out["target_value"])))
        else:
            out["target_mode"] = "rr"

        if "risk_per_trade_pct" in out and "risk_pct_per_trade" not in out:
            out["risk_pct_per_trade"] = max(0.1, min(25.0, float(out["risk_per_trade_pct"] or 2.0)))
        if "max_capital_per_trade_pct" in out and "capital_pct_per_trade" not in out:
            out["capital_pct_per_trade"] = max(1.0, min(100.0, float(out["max_capital_per_trade_pct"] or 25.0)))

        # Normalize trailing stop & breakeven
        if "trailing_stop_pct" in out:
            ts_val = float(out.get("trailing_stop_pct") or 0.0)
            if ts_val > 0:
                out["enable_trailing_stop"] = True
                out["trailing_stop_activation_pct"] = max(0.5, ts_val)
                out["trailing_stop_lock_pct"] = max(0.0, round(ts_val / 2.0, 1))
            else:
                out["enable_trailing_stop"] = False

        if "breakeven_trigger_pct" in out:
            be_val = float(out.get("breakeven_trigger_pct") or 0.0)
            if be_val > 0:
                out["enable_breakeven_stop"] = True
                out["breakeven_trigger_pct"] = max(0.5, be_val)
            else:
                out["enable_breakeven_stop"] = False

        if "max_trades_per_day" in out:
            out["max_trades_per_day"] = max(1, min(20, int(float(out["max_trades_per_day"] or 3))))

        if "max_trade_loss_inr" in out and "max_trade_loss_amount" not in out:
            out["max_trade_loss_amount"] = max(0.0, float(out["max_trade_loss_inr"] or 0.0))
        if "flat_brokerage_per_order" in out and "brokerage_per_order" not in out:
            out["brokerage_per_order"] = max(0.0, float(out["flat_brokerage_per_order"] or 20.0))
        if "strategy_parameters" in out and "parameters_override" not in out:
            out["parameters_override"] = out["strategy_parameters"]
        if "slippage_mode" in out:
            sl_mode = str(out["slippage_mode"]).upper()
            sl_val = float(out.get("slippage_value", 2.0) or 2.0)
            if sl_mode == "TICKS":
                out["execution_model"] = "FIXED_TICK_SLIPPAGE"
                out["slippage_ticks"] = max(0, int(sl_val))
            elif sl_mode == "PERCENT":
                out["execution_model"] = "FIXED_PERCENT_SLIPPAGE"
                out["slippage_pct"] = max(0.0, sl_val)
            else:
                out["execution_model"] = "NEXT_BAR_OPEN_WITH_SLIPPAGE"
                out["slippage_points"] = max(0.0, sl_val)

        return out

        return out


class OptionDataFetchIn(BaseModel):
    underlying_key: str = "NSE_INDEX|Nifty 50"
    expiry_date: str | None = None
    instrument_keys: list[str] | None = None
    interval: str = "5m"
    start_date: date = Field(default=date(2026, 10, 15))
    end_date: date = Field(default=date(2026, 11, 13))
    max_contracts: int = 12
    force_refresh: bool = True


class OptionCompareRequestIn(BaseModel):
    base_config: OptionBacktestConfigIn | None = None
    configs: list[OptionBacktestConfigIn] | None = None
    compare_dimension: Literal["strategy", "strike_selection", "direction_mapping", "option_timeframe"] = "strike_selection"
    strategy_ids: list[str] | None = None
    strike_selections: list[str] | None = None
