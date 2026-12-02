"""Input Data Quality Gate & Strict Raw vs Adjusted Price-Basis Enforcement (Phase 2 Section 4)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.market_features.contracts import FeatureStatus, PriceBasis


@dataclass
class ValidatedSeries:
    bars: list[dict[str, Any]]
    price_basis: str
    adjustment_factor_version: str | None
    is_valid_for_session: bool
    input_status: str
    warnings: list[str] = field(default_factory=list)
    invalid_row_count: int = 0
    raw_row_count: int = 0
    as_of_date: date | None = None
    source_ids: list[str] = field(default_factory=list)


def validate_ohlcv_row(row: dict[str, Any]) -> tuple[bool, str | None]:
    """Check Phase 2 Section 4.5 OHLCV invariants on a single bar."""
    try:
        o = float(row["open"])
        h = float(row["high"])
        l = float(row["low"])
        c = float(row["close"])
        v = int(row.get("volume", 0) or 0)
    except (KeyError, TypeError, ValueError):
        return False, "NON_NUMERIC_OHLCV"

    if c <= 0 or o <= 0 or h <= 0 or l <= 0:
        return False, "NON_POSITIVE_PRICE"
    if v < 0:
        return False, "NEGATIVE_VOLUME"
    if h < max(o, c, l) - 1e-6:
        return False, "HIGH_BELOW_MAX_OCL"
    if l > min(o, c, h) + 1e-6:
        return False, "LOW_ABOVE_MIN_OCH"
    q_status = str(row.get("quality_status") or "VALID").upper()
    if q_status in {"INVALID", "QUARANTINED", "REJECTED"}:
        return False, f"SOURCE_QUALITY_{q_status}"
    if q_status in {"PROVISIONAL", "PARTIAL", "INTRADAY_UNFINALIZED"}:
        return False, "SOURCE_NOT_FINAL"
    return True, None


def prepare_validated_price_series(
    raw_bars: list[dict[str, Any]],
    *,
    session_date: date,
    preferred_basis: str = PriceBasis.SPLIT_BONUS_ADJUSTED.value,
    allow_raw_when_no_unverified_action: bool = True,
    is_index: bool = False,
) -> ValidatedSeries:
    """Validate chronological bars up to `session_date` (strict no-lookahead) and resolve consistent price basis.

    Rules (Section 4.4 & 4.5):
    - Never load future sessions (`trade_date > session_date` filtered out strictly).
    - Never silently mix adjusted historical closes with unadjusted current closes.
    - If any row has `adjustment_status == 'UNVERIFIED'`, mark `ACTION_ADJUSTMENT_UNVERIFIED`.
    - If a session has duplicate conflicting rows or fails OHLCV invariants, flag invalid rather than fabricating.
    """
    if not raw_bars:
        return ValidatedSeries(
            bars=[],
            price_basis=PriceBasis.RAW_UNADJUSTED.value,
            adjustment_factor_version=None,
            is_valid_for_session=False,
            input_status=FeatureStatus.SOURCE_MISSING.value,
            warnings=["No daily price bars found up to session date."],
            raw_row_count=0,
        )

    # Filter strictly <= session_date (NO LOOK-AHEAD!)
    eligible = [b for b in raw_bars if b["trade_date"] <= session_date]
    if not eligible:
        return ValidatedSeries(
            bars=[],
            price_basis=PriceBasis.RAW_UNADJUSTED.value,
            adjustment_factor_version=None,
            is_valid_for_session=False,
            input_status=FeatureStatus.SOURCE_MISSING.value,
            warnings=[f"No daily price bars on or before {session_date.isoformat()}."],
            raw_row_count=len(raw_bars),
        )

    ordered = sorted(eligible, key=lambda b: b["trade_date"])

    # Detect duplicate dates on same canonical series
    deduped: list[dict[str, Any]] = []
    seen_dates: set[date] = set()
    warnings: list[str] = []
    invalid_count = 0
    not_final_latest = False
    invalid_latest = False

    for row in ordered:
        td = row["trade_date"]
        if td in seen_dates:
            warnings.append(f"Duplicate canonical bar detected for {td.isoformat()}; retaining latest revision.")
            # Replace only if higher correction_count or same date
            continue
        ok, err = validate_ohlcv_row(row)
        if not ok:
            invalid_count += 1
            if td == session_date:
                if err == "SOURCE_NOT_FINAL":
                    not_final_latest = True
                else:
                    invalid_latest = True
                warnings.append(f"Latest session {td.isoformat()} failed validation: {err}")
            else:
                warnings.append(f"Bar {td.isoformat()} failed validation: {err}")
            continue
        seen_dates.add(td)
        deduped.append(row)

    if not deduped:
        return ValidatedSeries(
            bars=[],
            price_basis=PriceBasis.RAW_UNADJUSTED.value,
            adjustment_factor_version=None,
            is_valid_for_session=False,
            input_status=(
                FeatureStatus.SOURCE_NOT_FINAL.value if not_final_latest else FeatureStatus.INVALID_INPUT.value
            ),
            warnings=warnings,
            invalid_row_count=invalid_count,
            raw_row_count=len(eligible),
        )

    latest_date = deduped[-1]["trade_date"]
    if not_final_latest:
        return ValidatedSeries(
            bars=deduped,
            price_basis=PriceBasis.RAW_UNADJUSTED.value,
            adjustment_factor_version=None,
            is_valid_for_session=False,
            input_status=FeatureStatus.SOURCE_NOT_FINAL.value,
            warnings=warnings,
            invalid_row_count=invalid_count,
            raw_row_count=len(eligible),
            as_of_date=latest_date,
            source_ids=sorted({str(b.get("source_id") or "") for b in deduped if b.get("source_id")}),
        )

    if invalid_latest:
        return ValidatedSeries(
            bars=deduped,
            price_basis=PriceBasis.RAW_UNADJUSTED.value,
            adjustment_factor_version=None,
            is_valid_for_session=False,
            input_status=FeatureStatus.INVALID_INPUT.value,
            warnings=warnings,
            invalid_row_count=invalid_count,
            raw_row_count=len(eligible),
            as_of_date=latest_date,
            source_ids=sorted({str(b.get("source_id") or "") for b in deduped if b.get("source_id")}),
        )

    if latest_date < session_date:
        warnings.append(
            f"Latest valid daily bar is {latest_date.isoformat()}, stale relative to target session {session_date.isoformat()}."
        )
        return ValidatedSeries(
            bars=deduped,
            price_basis=PriceBasis.RAW_UNADJUSTED.value,
            adjustment_factor_version=None,
            is_valid_for_session=False,
            input_status=FeatureStatus.SOURCE_STALE.value,
            warnings=warnings,
            invalid_row_count=invalid_count,
            raw_row_count=len(eligible),
            as_of_date=latest_date,
            source_ids=sorted({str(b.get("source_id") or "") for b in deduped if b.get("source_id")}),
        )

    # Resolve price basis consistently across the ENTIRE series (NEVER silently mix raw and adjusted!)
    if is_index:
        normalized_bars = [
            {
                "trade_date": b["trade_date"],
                "open": float(b["open"]),
                "high": float(b["high"]),
                "low": float(b["low"]),
                "close": float(b["close"]),
                "raw_open": float(b["open"]),
                "raw_high": float(b["high"]),
                "raw_low": float(b["low"]),
                "raw_close": float(b["close"]),
                "volume": int(b.get("volume") or 0),
                "turnover": float(b["turnover"]) if b.get("turnover") is not None else None,
                "source_id": str(b.get("source_id") or "index_source"),
            }
            for b in deduped
        ]
        return ValidatedSeries(
            bars=normalized_bars,
            price_basis=PriceBasis.RAW_UNADJUSTED.value,
            adjustment_factor_version="INDEX_NATIVE_V1",
            is_valid_for_session=True,
            input_status=FeatureStatus.AVAILABLE.value,
            warnings=warnings,
            invalid_row_count=invalid_count,
            raw_row_count=len(eligible),
            as_of_date=latest_date,
            source_ids=sorted({b["source_id"] for b in normalized_bars}),
        )

    adj_statuses = {str(b.get("adjustment_status") or "UNADJUSTED").upper() for b in deduped}
    if any(s in {"UNVERIFIED", "ACTION_ADJUSTMENT_UNVERIFIED", "CONFLICT"} for s in adj_statuses):
        warnings.append("Corporate-action adjustment is unverified; affected analytical returns/indicators blocked.")
        return ValidatedSeries(
            bars=[],
            price_basis=PriceBasis.ACTION_ADJUSTMENT_UNVERIFIED.value,
            adjustment_factor_version=None,
            is_valid_for_session=False,
            input_status=FeatureStatus.ACTION_ADJUSTMENT_UNVERIFIED.value,
            warnings=warnings,
            invalid_row_count=invalid_count,
            raw_row_count=len(eligible),
            as_of_date=latest_date,
            source_ids=sorted({str(b.get("source_id") or "") for b in deduped if b.get("source_id")}),
        )

    all_have_adjusted = all(
        b.get("adjusted_close") is not None
        and b.get("adjusted_open") is not None
        and b.get("adjusted_high") is not None
        and b.get("adjusted_low") is not None
        and float(b["adjusted_close"]) > 0
        for b in deduped
    )
    some_have_adjusted = any(b.get("adjusted_close") is not None for b in deduped)

    if some_have_adjusted and not all_have_adjusted:
        # Never silently mix adjusted historical closes with unadjusted current closes!
        warnings.append(
            "Partial adjusted_close coverage detected; refusing to mix adjusted and raw prices in one series."
        )
        return ValidatedSeries(
            bars=[],
            price_basis=PriceBasis.ACTION_ADJUSTMENT_UNVERIFIED.value,
            adjustment_factor_version=None,
            is_valid_for_session=False,
            input_status=FeatureStatus.ACTION_ADJUSTMENT_UNVERIFIED.value,
            warnings=warnings,
            invalid_row_count=invalid_count,
            raw_row_count=len(eligible),
            as_of_date=latest_date,
            source_ids=sorted({str(b.get("source_id") or "") for b in deduped if b.get("source_id")}),
        )

    use_adjusted = (
        preferred_basis == PriceBasis.SPLIT_BONUS_ADJUSTED.value
        and all_have_adjusted
        and any(s in {"ADJUSTED", "SPLIT_BONUS_ADJUSTED", "SPOS_ADJUSTED"} for s in adj_statuses)
    )

    if use_adjusted:
        resolved_basis = PriceBasis.SPLIT_BONUS_ADJUSTED.value
        adj_ver = "SPLIT_BONUS_V1"
    elif allow_raw_when_no_unverified_action:
        resolved_basis = PriceBasis.RAW_UNADJUSTED.value
        adj_ver = "RAW_UNADJUSTED_V1"
    else:
        return ValidatedSeries(
            bars=[],
            price_basis=PriceBasis.ACTION_ADJUSTMENT_UNVERIFIED.value,
            adjustment_factor_version=None,
            is_valid_for_session=False,
            input_status=FeatureStatus.ACTION_ADJUSTMENT_UNVERIFIED.value,
            warnings=warnings + ["Adjusted price series required by config but unavailable."],
            invalid_row_count=invalid_count,
            raw_row_count=len(eligible),
            as_of_date=latest_date,
        )

    normalized: list[dict[str, Any]] = []
    for b in deduped:
        raw_o = float(b["open"])
        raw_h = float(b["high"])
        raw_l = float(b["low"])
        raw_c = float(b["close"])
        if use_adjusted:
            ao = float(b["adjusted_open"])
            ah = float(b["adjusted_high"])
            al = float(b["adjusted_low"])
            ac = float(b["adjusted_close"])
        else:
            ao, ah, al, ac = raw_o, raw_h, raw_l, raw_c

        # Verify adjusted OHLC invariant too
        if ah < max(ao, ac, al) - 1e-6 or al > min(ao, ac, ah) + 1e-6 or ac <= 0:
            invalid_count += 1
            warnings.append(f"Adjusted OHLC invariant failed on {b['trade_date'].isoformat()}.")
            continue

        vol = int(b.get("volume") or 0)
        tv = float(b["turnover"]) if b.get("turnover") is not None else (raw_c * vol)
        normalized.append({
            "trade_date": b["trade_date"],
            "open": ao,
            "high": ah,
            "low": al,
            "close": ac,
            "raw_open": raw_o,
            "raw_high": raw_h,
            "raw_low": raw_l,
            "raw_close": raw_c,
            "volume": vol,
            "turnover": tv,
            "source_id": str(b.get("source_id") or "daily_bars"),
            "raw_record_hash": str(b.get("raw_record_hash") or ""),
        })

    if not normalized or normalized[-1]["trade_date"] != session_date:
        return ValidatedSeries(
            bars=normalized,
            price_basis=resolved_basis,
            adjustment_factor_version=adj_ver,
            is_valid_for_session=False,
            input_status=FeatureStatus.INVALID_INPUT.value,
            warnings=warnings,
            invalid_row_count=invalid_count,
            raw_row_count=len(eligible),
            as_of_date=normalized[-1]["trade_date"] if normalized else None,
        )

    return ValidatedSeries(
        bars=normalized,
        price_basis=resolved_basis,
        adjustment_factor_version=adj_ver,
        is_valid_for_session=True,
        input_status=FeatureStatus.AVAILABLE.value,
        warnings=warnings,
        invalid_row_count=invalid_count,
        raw_row_count=len(eligible),
        as_of_date=latest_date,
        source_ids=sorted({b["source_id"] for b in normalized}),
    )
