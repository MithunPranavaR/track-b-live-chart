"""Tests for Dynamic NSE Index Registry (Migration v21) & Cross-Tab Propagation."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.services.nse_swing.adapters import (
    ConstituentFetchResult,
    NiftyIndicesConstituentAdapter,
    RawConstituentRow,
)
from app.services.nse_swing.config_loader import (
    ALLOWED_INDICES,
    get_index_meta,
    load_index_catalog,
)
from app.services.nse_swing.market_regime import compute_market_regime_and_breadth
from app.services.nse_swing.models import NseSwingIndexSnapshot
from app.services.nse_swing.universe_service import (
    add_or_enable_index,
    disable_or_remove_index,
    ensure_index_definitions,
    get_active_universe_members,
    get_universe_summary,
    list_index_catalog_with_status,
)
from app.storage.database import Base


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    with Session() as s:
        yield s


class _StubConstituentSource:
    def __init__(self, rows_by_code: dict[str, list[RawConstituentRow]]):
        self._rows = rows_by_code

    def fetch_constituents(self, index_code: str) -> ConstituentFetchResult:
        rows = self._rows[index_code]
        return ConstituentFetchResult(
            index_code=index_code,
            source_name="test_official_csv",
            source_uri=f"https://www.niftyindices.com/IndexConstituent/{index_code.lower()}.csv",
            as_of_date=date(2026, 12, 18),
            observed_at=datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
            checksum=f"chk_{index_code.lower()}_001",
            parser_version="1.0",
            file_size_bytes=512,
            rows=rows,
            rejected_rows=0,
            errors=[],
        )


def test_official_catalog_contains_40_plus_indices_and_core_10():
    catalog = load_index_catalog(force_reload=True)
    assert len(catalog) >= 40
    for core in ALLOWED_INDICES:
        assert core in catalog
        assert catalog[core]["is_core"] is True
    assert catalog["NIFTY_50"]["is_benchmark_locked"] is True
    assert "NIFTY_FMCG" in catalog
    assert "NIFTY_INDIA_DEFENCE" in catalog
    assert "NIFTY_500" in catalog
    assert get_index_meta("NIFTY_FMCG")["index_kind"] == "SECTOR"


def test_dynamic_add_overlap_dedup_remove_and_benchmark_lock(db_session):
    idx_defs = ensure_index_definitions(db_session)
    assert len(idx_defs) == 10

    # Search catalog before adding NIFTY_FMCG
    fmcg_hits = list_index_catalog_with_status(db_session, search="FMCG", index_kind="SECTOR")
    assert any(h["index_code"] == "NIFTY_FMCG" and not h["is_enabled"] for h in fmcg_hits)

    # Import a baseline NIFTY_50 row and a new NIFTY_FMCG index with 1 overlap + 1 net-new stock
    src = _StubConstituentSource({
        "NIFTY_50": [
            RawConstituentRow("ITC", "ITC", "ITC Ltd.", "Fast Moving Consumer Goods", "EQ", "INE154A01025", 4.1),
            RawConstituentRow("INFY", "INFY", "Infosys Ltd.", "Information Technology", "EQ", "INE009A01021", 6.2),
        ],
        "NIFTY_FMCG": [
            RawConstituentRow("ITC", "ITC", "ITC Ltd.", "Fast Moving Consumer Goods", "EQ", "INE154A01025", 28.0),
            RawConstituentRow("VBL", "VBL", "Varun Beverages Ltd.", "Fast Moving Consumer Goods", "EQ", "INE200M01039", 10.5),
        ],
    })

    # Seed NIFTY_50 first
    add_or_enable_index(db_session, index_code="NIFTY_50", fetch_constituents_now=True, constituent_source=src)
    assert len(get_active_universe_members(db_session)) == 2

    # Without experimental_opt_in=True, adding a non-core index is blocked by the Canonical 10-Index lock
    with pytest.raises(ValueError, match="Canonical 10-index universe lock"):
        add_or_enable_index(db_session, index_code="NIFTY_FMCG", fetch_constituents_now=True, constituent_source=src)

    # Dynamically add NIFTY_FMCG with explicit experimental_opt_in=True
    res = add_or_enable_index(
        db_session,
        index_code="NIFTY_FMCG",
        fetch_constituents_now=True,
        constituent_source=src,
        experimental_opt_in=True,
    )
    assert res["configured_index_count"] == 11
    assert res["constituents_imported"] == 2
    assert res["overlap_with_existing_universe"] == 1
    assert res["net_new_instruments_added"] == 1
    assert res["deduplicated_unique_count"] == 3

    # Verify ITC carries both NIFTY_50 and NIFTY_FMCG memberships
    members = {m["symbol"]: m for m in get_active_universe_members(db_session)}
    assert set(members["ITC"]["memberships"]) == {"NIFTY_50", "NIFTY_FMCG"}
    assert members["VBL"]["memberships"] == ["NIFTY_FMCG"]

    # Soft-remove NIFTY_FMCG -> preserves historical snapshot, restores 10 active indices & 2 unique stocks
    rem = disable_or_remove_index(db_session, "NIFTY_FMCG")
    assert rem["is_enabled"] is False
    assert rem["historical_snapshots_preserved"] is True
    assert rem["configured_index_count"] == 10
    assert rem["deduplicated_unique_count"] == 2

    # Snapshot still exists in PostgreSQL/SQLite (never destroyed)
    all_snaps = db_session.scalars(select(NseSwingIndexSnapshot)).all()
    assert len(all_snaps) == 2

    # Benchmark lock prevents removing NIFTY_50
    with pytest.raises(ValueError, match="benchmark"):
        disable_or_remove_index(db_session, "NIFTY_50")

    # Summary reflects 10 configured indices again
    summary = get_universe_summary(db_session)
    assert summary["configured_index_count"] == 10


def test_strict_v1_parse_boundary_preserved_and_custom_url_validation(db_session):
    adapter = NiftyIndicesConstituentAdapter()
    raw = b"Company Name,Industry,Symbol,Series,ISIN Code\nTest Co,FMCG,TESTCO,EQ,INE999A01011\n"

    # Default allow_dynamic=False preserves v1 boundary check
    with pytest.raises(ValueError, match="Unconfigured index"):
        adapter.parse_csv_bytes("NIFTY_500", raw, source_uri="https://www.niftyindices.com/test.csv")

    # Dynamic onboarding mode parses valid catalog/custom CSV cleanly
    parsed = adapter.parse_csv_bytes("NIFTY_FMCG", raw, source_uri="https://www.niftyindices.com/fmcg.csv", allow_dynamic=True)
    assert len(parsed.rows) == 1
    assert parsed.rows[0].normalized_symbol == "TESTCO"

    # Untrusted non-niftyindices custom domain is rejected even with experimental_opt_in=True
    with pytest.raises(ValueError, match="niftyindices.com"):
        add_or_enable_index(
            db_session,
            index_code="CUSTOM_RANDOM_IDX",
            csv_url="https://example.com/fake.csv",
            fetch_constituents_now=False,
            experimental_opt_in=True,
        )


def test_market_regime_scales_cleanly_with_dynamic_index_count():
    from datetime import timedelta

    base_d = date(2026, 9, 1)
    bars = [
        {"trade_date": base_d + timedelta(days=i), "open": 100 + i, "high": 101 + i, "low": 99 + i, "close": 100.5 + i, "volume": 1000}
        for i in range(60)
    ]
    idx_bars_11 = {code: bars for code in (*ALLOWED_INDICES, "NIFTY_FMCG")}
    report = compute_market_regime_and_breadth(idx_bars_11, {}, [])
    assert len(report["indices"]) == 11
    assert "NIFTY_FMCG" in report["indices_by_code"]
    assert report["benchmark_performance"]["NIFTY_FMCG"]["benchmark_type"] == "SECTOR_INDEX"
