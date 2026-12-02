"""Phase 1 Data Ingestion Foundation Automated Test Suite (NSE Swing Engine).

Covers all Section 15 acceptance requirements:
- 15.1 Unit Tests (12 tests)
- 15.2 Integration Tests (10 tests)
- 15.3 Fault-Injection Tests (12 tests)
- 15.4 600-Instrument Scale & Performance Test (SyntheticFixtureProvider explicitly labelled)
"""
from __future__ import annotations

import time
import tracemalloc
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app as fastapi_app
from app.services.nse_swing.adapters import (
    ConstituentFetchResult,
    InstrumentMasterSnapshot,
    NiftyIndicesConstituentAdapter,
    NseDeliveryAdapter,
    RawConstituentRow,
    RawDailyBar,
    RawDeliveryRow,
    SourceAuthError,
    SourceNotPublishedError,
    SourceRateLimitError,
    SourceSchemaDriftError,
    SyntheticFixtureProvider,
    UpstoxMarketDataAdapter,
    normalize_isin,
    normalize_symbol,
    sha256_bytes,
)
from app.services.nse_swing.calendar_service import NseTradingCalendar, default_calendar
from app.services.nse_swing.config_loader import ALLOWED_INDICES, INDEX_METADATA
from app.services.nse_swing.ingestion_orchestrator import (
    IngestionOrchestrator,
    acquire_scheduler_lease,
    get_history_completeness_summary,
    release_scheduler_lease,
    upsert_daily_index_bars,
    upsert_daily_stock_bars,
    upsert_delivery_rows,
    validate_daily_bar,
    validate_delivery_row,
)
from app.services.nse_swing.models import (
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingDataQualityEvent,
    NseSwingIndexConstituent,
    NseSwingIndexDefinition,
    NseSwingIndexSnapshot,
    NseSwingIngestionRun,
    NseSwingIngestionTask,
    NseSwingInstrument,
    NseSwingProviderMapping,
    NseSwingSchedulerLease,
    NseSwingSourceFile,
)
from app.services.nse_swing.universe_service import (
    ensure_index_definitions,
    get_active_universe_members,
    get_universe_summary,
    import_index_snapshot,
    refresh_all_ten_indices,
    resolve_provider_mappings,
)
from app.storage.database import Base


@pytest.fixture()
def isolated_db():
    """Create an isolated in-memory SQLite database with all nse_swing_* tables."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _sqlite_mem_temp(dbapi_conn, _conn_rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA temp_store = MEMORY")
        cur.close()
    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    yield SessionFactory
    engine.dispose()


def _sample_csv(rows: list[tuple[str, str, str, str, str]]) -> bytes:
    lines = ["Company Name,Industry,Symbol,Series,ISIN Code"]
    for comp, ind, sym, ser, isin in rows:
        lines.append(f"{comp},{ind},{sym},{ser},{isin}")
    return ("\n".join(lines) + "\n").encode("utf-8")


# =============================================================================
# 15.1 UNIT TESTS (12 tests)
# =============================================================================


def test_u01_parse_ten_index_constituent_csvs():
    adapter = NiftyIndicesConstituentAdapter()
    raw = _sample_csv([
        ("HDFC Bank Ltd.", "Financial Services", "HDFCBANK", "EQ", "INE040A01034"),
        ("Reliance Industries Ltd.", "Oil Gas & Consumable Fuels", "RELIANCE", "EQ", "INE002A01018"),
    ])
    for code in ALLOWED_INDICES:
        res = adapter.parse_csv_bytes(code, raw, source_uri=INDEX_METADATA[code]["csv_url"], as_of_date=date(2026, 11, 27))
        assert res.index_code == code
        assert len(res.rows) == 2
        assert res.rows[0].normalized_symbol == "HDFCBANK"
        assert res.rows[0].isin == "INE040A01034"

    with pytest.raises(ValueError, match="Unconfigured index code"):
        adapter.parse_csv_bytes("NIFTY_500", raw, source_uri="https://example.com/bad.csv")


def test_u02_symbol_isin_series_normalization():
    assert normalize_symbol("  tcs \t") == "TCS"
    assert normalize_symbol("m&m") == "M&M"
    assert normalize_isin("ine040a01034") == "INE040A01034"
    assert normalize_isin("INE-040A-01034") == "INE040A01034"
    assert normalize_isin("INVALID") is None
    assert normalize_isin("US1234567890") is None  # Must start with IN

    adapter = NiftyIndicesConstituentAdapter()
    raw = _sample_csv([
        ("Tata Consultancy", "Information Technology", " tcs ", "eq", "ine467b01029"),
        ("Trade2Trade Corp", "Capital Goods", "t2tco", "be", "INE111A01011"),
    ])
    res = adapter.parse_csv_bytes("NIFTY_IT", raw, source_uri="fixture://it")
    assert res.rows[0].normalized_symbol == "TCS"
    assert res.rows[0].series == "EQ"
    assert res.rows[0].isin == "INE467B01029"
    assert res.rows[1].series == "BE"


def test_u03_deduplication_retains_all_memberships(isolated_db):
    adapter = NiftyIndicesConstituentAdapter()
    hdfc_row = ("HDFC Bank Ltd.", "Financial Services", "HDFCBANK", "EQ", "INE040A01034")
    with isolated_db() as s:
        for idx_code in ("NIFTY_50", "NIFTY_BANK", "NIFTY_FINANCIAL_SERVICES"):
            res = adapter.parse_csv_bytes(idx_code, _sample_csv([hdfc_row]), source_uri=f"fixture://{idx_code}", as_of_date=date(2026, 11, 27))
            import_index_snapshot(s, res)
        s.commit()

        instr_cnt = s.scalar(select(func.count(NseSwingInstrument.id)))
        assert instr_cnt == 1  # Deduplicated to 1 canonical equity!
        members = get_active_universe_members(s)
        assert len(members) == 1
        assert set(members[0]["memberships"]) == {"NIFTY_50", "NIFTY_BANK", "NIFTY_FINANCIAL_SERVICES"}


def test_u04_repeated_symbol_different_isin_series_not_merged(isolated_db):
    adapter = NiftyIndicesConstituentAdapter()
    with isolated_db() as s:
        # First import EQ stock
        res1 = adapter.parse_csv_bytes(
            "NIFTY_50",
            _sample_csv([("Alpha Corp", "IT", "ALPHA", "EQ", "INE100A01010")]),
            source_uri="fixture://n50",
            as_of_date=date(2026, 11, 27),
        )
        import_index_snapshot(s, res1)
        # Second import same symbol with DIFFERENT ISIN -> distinct canonical instrument!
        res2 = adapter.parse_csv_bytes(
            "NIFTY_SMALLCAP_250",
            _sample_csv([
                ("Alpha Different ISIN", "IT", "ALPHA", "EQ", "INE200A01020"),
                ("Alpha SME Row", "IT", "ALPHASME", "SM", "INE300A01030"),
            ]),
            source_uri="fixture://sm250",
            as_of_date=date(2026, 11, 27),
        )
        out2 = import_index_snapshot(s, res2)
        s.commit()

        assert out2["unresolved_count"] == 1  # SM series retained as UNRESOLVED_INSTRUMENT, not silently dropped
        instrs = s.scalars(select(NseSwingInstrument)).all()
        assert len(instrs) == 2
        assert {i.isin for i in instrs} == {"INE100A01010", "INE200A01020"}
        unres = s.scalars(
            select(NseSwingIndexConstituent).where(
                NseSwingIndexConstituent.membership_resolution_status == "UNRESOLVED_INSTRUMENT"
            )
        ).all()
        assert len(unres) == 1
        assert unres[0].source_symbol == "ALPHASME"


def test_u05_provider_resolution_isin_first_and_ambiguity(isolated_db):
    adapter = NiftyIndicesConstituentAdapter()
    with isolated_db() as s:
        res = adapter.parse_csv_bytes(
            "NIFTY_50",
            _sample_csv([
                ("HDFC Bank", "Financial Services", "HDFCBANK", "EQ", "INE040A01034"),
                ("Ambiguous Co", "IT", "AMBIGCO", "EQ", "INE777A01011"),
                ("Missing Co", "IT", "MISSCO", "EQ", "INE888A01022"),
            ]),
            source_uri="fixture://n50",
            as_of_date=date(2026, 11, 27),
        )
        import_index_snapshot(s, res)

        master = InstrumentMasterSnapshot(
            provider="upstox",
            source_uri="fixture://master",
            checksum="abc",
            parser_version="v1",
            observed_at=datetime.now(timezone.utc),
            records=[
                {"segment": "NSE_INDEX", "instrument_type": "INDEX", "instrument_key": "NSE_INDEX|Nifty 50", "name": "Nifty 50"},
                # ISIN match even if trading_symbol differed slightly
                {"segment": "NSE_EQ", "instrument_type": "EQ", "instrument_key": "NSE_EQ|INE040A01034", "trading_symbol": "HDFCBANK", "isin": "INE040A01034", "tick_size": 0.05},
                # Two conflicting EQ records for same ISIN -> AMBIGUOUS!
                {"segment": "NSE_EQ", "instrument_type": "EQ", "instrument_key": "NSE_EQ|DUP1", "trading_symbol": "AMBIGCO", "isin": "INE777A01011"},
                {"segment": "NSE_EQ", "instrument_type": "EQ", "instrument_key": "NSE_EQ|DUP2", "trading_symbol": "AMBIGCO2", "isin": "INE777A01011"},
            ],
        )
        summary = resolve_provider_mappings(s, master)
        s.commit()

        assert summary["stocks_resolved"] == 1
        assert summary["stocks_ambiguous"] == 1
        assert summary["stocks_unresolved"] == 1
        dq = s.scalars(select(NseSwingDataQualityEvent)).all()
        codes = {e.quality_code for e in dq}
        assert "AMBIGUOUS_PROVIDER_MAPPING" in codes
        assert "UNRESOLVED_INSTRUMENT" in codes


def test_u06_upstox_master_schema_drift_detection():
    class _BrokenMasterClient:
        def instrument_master(self, force_refresh: bool = False):
            return [{"wrong_field": "abc"}]

    adapter = UpstoxMarketDataAdapter(access_token="dummy_token")
    adapter._client = _BrokenMasterClient()  # type: ignore[assignment]
    with pytest.raises(SourceSchemaDriftError, match="missing key"):
        adapter.get_instrument_master()


def test_u07_ohlcv_invariant_validation():
    today = date(2026, 11, 27)
    valid = RawDailyBar(today, Decimal("100"), Decimal("105"), Decimal("98"), Decimal("104"), 100_000)
    ok, flags = validate_daily_bar(valid, today)
    assert ok and flags == []

    # Invalid OHLC (low > open)
    bad_ohlc = RawDailyBar(today, Decimal("100"), Decimal("105"), Decimal("102"), Decimal("104"), 100_000)
    ok, flags = validate_daily_bar(bad_ohlc, today)
    assert not ok and "INVALID_OHLC" in flags

    # Negative volume
    neg_vol = RawDailyBar(today, Decimal("100"), Decimal("105"), Decimal("98"), Decimal("104"), -5)
    ok, flags = validate_daily_bar(neg_vol, today)
    assert not ok and "NEGATIVE_VOLUME" in flags

    # Future date
    future = RawDailyBar(date(2026, 11, 30), Decimal("100"), Decimal("105"), Decimal("98"), Decimal("104"), 100_000)
    ok, flags = validate_daily_bar(future, today)
    assert not ok and "FUTURE_TRADE_DATE" in flags

    # Zero volume review flag for stock (still valid bar, flagged for review)
    zero_vol = RawDailyBar(today, Decimal("100"), Decimal("105"), Decimal("98"), Decimal("104"), 0, source_id="upstox_v3_daily")
    ok, flags = validate_daily_bar(zero_vol, today)
    assert ok and "ZERO_VOLUME_REVIEW" in flags


def test_u08_delivery_parsing_and_safe_pct_calculation():
    adapter = NseDeliveryAdapter()
    csv_bytes = (
        "SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER\n"
        "HDFCBANK, EQ, 27-Nov-2026, 1700, 1705, 1720, 1700, 1718, 1718, 1712.50, 1000000, 17125.00, 85000, 580000, 58.00\n"
        "ZEROVOL, EQ, 27-Nov-2026, 100, 100, 100, 100, 100, 100, 100, 0, 0, 0, 0, -\n"
        "RECONDIF, EQ, 27-Nov-2026, 100, 100, 102, 99, 101, 101, 100.5, 1000, 1.0, 20, 400, 65.00\n"
        "BADROW, EQ, 27-Nov-2026, 100, 100, 102, 99, 101, 101, 100.5, 1000, 1.0, 20, 1500, 150.00\n"
    ).encode("utf-8")
    rows, meta = adapter.parse_sec_bhavdata_bytes(csv_bytes, date(2026, 11, 27), source_uri="fixture://bhav")
    assert len(rows) == 4
    assert rows[0].calculated_delivery_pct == 58.0
    assert rows[1].calculated_delivery_pct is None  # Safe division when traded_qty == 0

    ok_diff, flags_diff = validate_delivery_row(rows[2])
    assert ok_diff and "DELIVERY_RECONCILIATION_DIFF" in flags_diff

    ok_bad, flags_bad = validate_delivery_row(rows[3])
    assert not ok_bad and "DELIVERY_EXCEEDS_TRADED_QTY" in flags_bad

    # Also verify MTO DAT fallback parser
    mto_bytes = (
        "Security Wise Delivery Position - Compulsory Rolling Settlement\n"
        "10,MTO,27112026,0000001\n"
        "Record Type,Sr No,Name of Security,Type,Quantity Traded,Deliverable Quantity(gross across client level),% of Deliverable Quantity to Traded Quantity\n"
        "20,1,INFY,EQ,500000,310000,62.00\n"
    ).encode("utf-8")
    mto_rows, mto_meta = adapter.parse_mto_bytes(mto_bytes, date(2026, 11, 27), source_uri="fixture://mto")
    assert len(mto_rows) == 1
    assert mto_rows[0].symbol == "INFY"
    assert mto_rows[0].calculated_delivery_pct == 62.0
    assert mto_meta["source_name"] == "nse_mto_dat"


def test_u09_index_daily_bar_validation():
    today = date(2026, 11, 27)
    idx_bar = RawDailyBar(today, Decimal("24000"), Decimal("24150"), Decimal("23950"), Decimal("24120"), 0, source_id="upstox_v3_index")
    ok, flags = validate_daily_bar(idx_bar, today)
    assert ok and flags == []  # Index 0 volume must NOT raise ZERO_VOLUME_REVIEW

    bad_idx = RawDailyBar(today, Decimal("24000"), Decimal("23900"), Decimal("23950"), Decimal("24120"), 0, source_id="upstox_v3_index")
    ok, flags = validate_daily_bar(bad_idx, today)
    assert not ok and "INVALID_OHLC" in flags


def test_u10_nse_calendar_holidays_and_special_sessions():
    cal = NseTradingCalendar()
    assert cal.get_session_info(date(2026, 1, 26)).is_trading_day is False
    assert cal.get_session_info(date(2026, 1, 26)).session_type == "HOLIDAY"
    assert cal.get_session_info(date(2026, 11, 28)).session_type == "WEEKEND"
    # Special sessions on weekends / festival days
    assert cal.get_session_info(date(2025, 2, 1)).is_trading_day is True
    assert cal.get_session_info(date(2025, 2, 1)).session_type == "UNION_BUDGET_SPECIAL_SESSION"
    assert cal.get_session_info(date(2026, 11, 8)).is_trading_day is True
    assert cal.get_session_info(date(2026, 11, 8)).session_type == "MUHURAT_TRADING"

    days = cal.get_last_n_trading_days(date(2026, 11, 27), 250)
    assert len(days) == 250
    assert all(cal.is_trading_day(d) for d in days)
    assert days == sorted(days)


def test_u11_deterministic_checksum_generation():
    b1 = b"Company Name,Symbol,ISIN Code\nHDFC,HDFCBANK,INE040A01034\n"
    b2 = b"Company Name,Symbol,ISIN Code\nHDFC,HDFCBANK,INE040A01034\n"
    b3 = b"Company Name,Symbol,ISIN Code\nHDFC,HDFCBANK,INE040A01035\n"
    assert sha256_bytes(b1) == sha256_bytes(b2)
    assert sha256_bytes(b1) != sha256_bytes(b3)
    assert len(sha256_bytes(b1)) == 64


def test_u12_source_and_parser_version_provenance(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=10, sessions=30)
    with isolated_db() as s:
        refresh_all_ten_indices(s, fx)
        s.commit()
        sfiles = s.scalars(select(NseSwingSourceFile)).all()
        assert len(sfiles) == 10
        assert all(sf.parser_version == "synthetic_fixture_v1" for sf in sfiles)
        assert all(len(sf.checksum) == 64 for sf in sfiles)
        assert all(sf.source_name == "SYNTHETIC_FIXTURE" for sf in sfiles)


# =============================================================================
# 15.2 INTEGRATION TESTS (10 tests)
# =============================================================================


def test_i01_ten_index_import_and_deduplication(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=40, sessions=30)
    with isolated_db() as s:
        res = refresh_all_ten_indices(s, fx)
        s.commit()
        assert res["configured_index_count"] == 10
        assert res["succeeded_count"] == 10
        assert res["failed_indices"] == []
        summary = get_universe_summary(s)
        assert summary["deduplicated_unique_count"] == 40
        assert summary["multi_index_overlap_count"] > 0


def test_i02_full_250_session_backfill(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=12, sessions=250)
    orch = IngestionOrchestrator(
        session_factory=isolated_db,
        constituent_source=fx,
        market_provider=fx,
        delivery_source=fx,
        require_postgres=False,
        max_workers=2,
        batch_size=5,
    )
    run = orch.create_or_get_run("INITIAL_BACKFILL", fx.end_date, window_sessions=250)
    report = orch.execute_run(run.id, delivery_days=5, include_auxiliary=False)
    assert report["status"] == "COMPLETED"
    with isolated_db() as s:
        comp = get_history_completeness_summary(s, min_sessions=200)
        assert comp["deduplicated_universe_count"] == 12
        assert comp["stocks_ge_200_sessions"] == 12
        assert comp["stocks_missing_history"] == 0


def test_i03_ten_index_daily_histories(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=10, sessions=250)
    orch = IngestionOrchestrator(
        session_factory=isolated_db,
        constituent_source=fx,
        market_provider=fx,
        delivery_source=fx,
        require_postgres=False,
    )
    run = orch.create_or_get_run("INITIAL_BACKFILL", fx.end_date, window_sessions=250)
    orch.execute_run(run.id, delivery_days=2, include_auxiliary=False)
    with isolated_db() as s:
        idx_counts = dict(
            s.execute(
                select(NseSwingDailyIndexBar.index_id, func.count(NseSwingDailyIndexBar.id))
                .group_by(NseSwingDailyIndexBar.index_id)
            ).all()
        )
        assert len(idx_counts) == 10
        assert all(cnt == 250 for cnt in idx_counts.values())


def test_i04_delivery_coverage_reconciliation(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=10, sessions=30)
    with isolated_db() as s:
        refresh_all_ten_indices(s, fx)
        resolve_provider_mappings(s, fx.get_instrument_master())
        members = get_active_universe_members(s)
        sym_map = {m["symbol"]: m["instrument_id"] for m in members}

        rows, _ = fx.fetch_delivery_report(fx.end_date)
        # Add an extra out-of-universe stock to verify strict 10-index boundary enforcement
        rows.append(
            RawDeliveryRow(
                symbol="OUTSIDE_UNIVERSE_XYZ",
                series="EQ",
                trade_date=fx.end_date,
                total_traded_quantity=50000,
                deliverable_quantity=25000,
                published_delivery_pct=50.0,
                calculated_delivery_pct=50.0,
                source_id="SYNTHETIC_FIXTURE",
                raw_hash="outside1",
            )
        )
        res = upsert_delivery_rows(s, rows, sym_map)
        s.commit()
        assert res["matched_universe"] == 10
        assert res["inserted"] == 10
        comp = get_history_completeness_summary(s, min_sessions=20)
        assert comp["stocks_with_delivery_data"] == 10
        assert comp["delivery_coverage_pct"] == 100.0


def test_i05_idempotent_double_membership_import(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=15, sessions=30)
    with isolated_db() as s:
        r1 = refresh_all_ten_indices(s, fx)
        s.commit()
        r2 = refresh_all_ten_indices(s, fx)
        s.commit()
        assert all(v["status"] == "IMPORTED" for v in r1["results"].values())
        assert all(v["status"] == "UNCHANGED_CHECKSUM" for v in r2["results"].values())
        assert s.scalar(select(func.count(NseSwingIndexSnapshot.id))) == 10


def test_i06_idempotent_double_backfill(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=8, sessions=40)
    with isolated_db() as s:
        refresh_all_ten_indices(s, fx)
        resolve_provider_mappings(s, fx.get_instrument_master())
        m = get_active_universe_members(s)[0]
        bars = fx.get_daily_candles(m["provider_instrument_key"], fx.trading_days[0], fx.end_date)
        u1 = upsert_daily_stock_bars(s, m["instrument_id"], m["symbol"], bars, today_ist=fx.end_date)
        s.commit()
        u2 = upsert_daily_stock_bars(s, m["instrument_id"], m["symbol"], bars, today_ist=fx.end_date)
        s.commit()
        assert u1["inserted"] == 40
        assert u2["inserted"] == 0 and u2["unchanged"] == 40 and u2["corrected"] == 0


def test_i07_corrected_source_record_audit_trail(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=5, sessions=20)
    with isolated_db() as s:
        refresh_all_ten_indices(s, fx)
        resolve_provider_mappings(s, fx.get_instrument_master())
        m = get_active_universe_members(s)[0]
        bars = fx.get_daily_candles(m["provider_instrument_key"], fx.trading_days[0], fx.end_date)
        upsert_daily_stock_bars(s, m["instrument_id"], m["symbol"], bars, today_ist=fx.end_date)
        s.commit()

        # Modify last bar close & raw_hash to simulate upstream exchange correction
        orig = bars[-1]
        revised = RawDailyBar(
            trade_date=orig.trade_date,
            open=orig.open,
            high=orig.high + Decimal("1.00"),
            low=orig.low,
            close=orig.close + Decimal("0.50"),
            volume=orig.volume + 1000,
            source_id=orig.source_id,
            raw_hash="revised_hash_9999",
        )
        u2 = upsert_daily_stock_bars(s, m["instrument_id"], m["symbol"], [revised], today_ist=fx.end_date)
        s.commit()
        assert u2["corrected"] == 1
        rec = s.scalar(
            select(NseSwingDailyStockBar).where(
                NseSwingDailyStockBar.instrument_id == m["instrument_id"],
                NseSwingDailyStockBar.trade_date == orig.trade_date,
            )
        )
        assert rec is not None
        assert rec.correction_count == 1
        assert "CORRECTED_FROM_SOURCE" in rec.quality_flags


def test_i08_checkpoint_resume_after_partial_progress(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=10, sessions=30)
    orch = IngestionOrchestrator(
        session_factory=isolated_db,
        constituent_source=fx,
        market_provider=fx,
        delivery_source=fx,
        require_postgres=False,
        batch_size=4,
    )
    run = orch.create_or_get_run("INITIAL_BACKFILL", fx.end_date, window_sessions=30)
    # Seed membership & master + mark 5 stock tasks already COMPLETED
    with isolated_db() as s:
        refresh_all_ten_indices(s, fx, ingestion_run_id=run.id)
        resolve_provider_mappings(s, fx.get_instrument_master(), ingestion_run_id=run.id)
        members = get_active_universe_members(s)
        win = default_calendar.get_last_n_trading_days(fx.end_date, 30)
        for m in members[:5]:
            s.add(
                NseSwingIngestionTask(
                    run_id=run.id,
                    task_key=f"stock_bars:{m['instrument_id']}:{win[0]}:{win[-1]}",
                    stage="STOCK_BARS",
                    target_ref=m["instrument_id"],
                    status="COMPLETED",
                )
            )
        s.commit()

    calls: list[str] = []
    orig_get = fx.get_daily_candles

    def _spy(ikey: str, sd: date, ed: date):
        calls.append(ikey)
        return orig_get(ikey, sd, ed)

    fx.get_daily_candles = _spy  # type: ignore[method-assign]
    report = orch.execute_run(run.id, delivery_days=2, include_auxiliary=False)
    assert report["status"] == "COMPLETED"
    # Only 10 indices + remaining 5 stocks = 15 calls (the 5 pre-completed stock tasks were skipped!)
    assert len(calls) == 15


def test_i09_shared_idempotency_key_manual_and_scheduled(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=6, sessions=30)
    orch = IngestionOrchestrator(
        session_factory=isolated_db,
        constituent_source=fx,
        market_provider=fx,
        delivery_source=fx,
        require_postgres=False,
    )
    r_sched = orch.create_or_get_run("DAILY_INCREMENTAL", fx.end_date, window_sessions=250)
    r_manual = orch.create_or_get_run("DAILY_INCREMENTAL", fx.end_date, window_sessions=250)
    assert r_sched.id == r_manual.id
    assert r_sched.idempotency_key == r_manual.idempotency_key


def test_i10_paginated_api_endpoints_no_secrets(isolated_db, monkeypatch):
    import app.api.nse_swing as api_mod
    import app.config as cfg_mod

    fx = SyntheticFixtureProvider(num_stocks=15, sessions=30)
    with isolated_db() as s:
        refresh_all_ten_indices(s, fx)
        resolve_provider_mappings(s, fx.get_instrument_master())
        s.commit()

    monkeypatch.setattr(api_mod, "SessionLocal", isolated_db)
    monkeypatch.setattr(api_mod, "ping_database", lambda: True)
    monkeypatch.setattr(cfg_mod, "UPSTOX_ACCESS_TOKEN", "SUPER_SECRET_TOKEN_XYZ_999")

    client = TestClient(fastapi_app)
    r_sum = client.get("/api/nse-swing/universe/summary")
    assert r_sum.status_code == 200
    assert r_sum.json()["deduplicated_unique_count"] == 15

    r_idx = client.get("/api/nse-swing/universe/indices")
    assert r_idx.status_code == 200
    assert r_idx.json()["configured_index_count"] == 10

    r_pg = client.get("/api/nse-swing/universe/stocks?page=1&page_size=5")
    assert r_pg.status_code == 200
    body = r_pg.json()
    assert body["total"] == 15
    assert len(body["items"]) == 5

    r_health = client.get("/api/nse-swing/ingestion/health")
    assert r_health.status_code == 200
    assert "SUPER_SECRET_TOKEN_XYZ_999" not in r_health.text
    assert "SUPER_SECRET_TOKEN_XYZ_999" not in r_sum.text


# =============================================================================
# 15.3 FAULT-INJECTION TESTS (12 tests)
# =============================================================================


def test_f01_http_429_rate_limit_cooldown_and_retry(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    attempts = {"n": 0}

    def _handler(req: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "1"}, json={"status": "error"})
        return httpx.Response(200, json={"status": "success", "data": {"candles": []}})

    adapter = UpstoxMarketDataAdapter(access_token="tok", max_retries=2, transport=httpx.MockTransport(_handler))
    bars = adapter.get_daily_candles("NSE_EQ|INE040A01034", date(2026, 11, 20), date(2026, 11, 27))
    assert bars == []
    assert attempts["n"] == 2
    assert adapter.rate_limiter_stats["total_429_count"] == 1


def test_f02_http_5xx_bounded_retry(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    attempts = {"n": 0}

    def _handler(req: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        return httpx.Response(503, json={"status": "error"})

    adapter = UpstoxMarketDataAdapter(access_token="tok", max_retries=2, transport=httpx.MockTransport(_handler))
    with pytest.raises(RuntimeError, match="HTTP 503"):
        adapter.get_daily_candles("NSE_EQ|INE040A01034", date(2026, 11, 20), date(2026, 11, 27))
    assert attempts["n"] == 3  # 1 initial + 2 retries bounded


def test_f03_permanent_400_not_retried():
    attempts = {"n": 0}

    def _handler(req: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        return httpx.Response(400, json={"status": "error", "message": "Invalid instrument key"})

    adapter = UpstoxMarketDataAdapter(access_token="tok", max_retries=3, transport=httpx.MockTransport(_handler))
    with pytest.raises(ValueError, match="HTTP 400"):
        adapter.get_daily_candles("NSE_EQ|BADKEY", date(2026, 11, 20), date(2026, 11, 27))
    assert attempts["n"] == 1  # Never blindly retries permanent 4xx!


def test_f04_http_401_403_auth_circuit_stops_without_tight_loop(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=10, sessions=25)
    calls = {"n": 0}

    class _AuthFailingProvider(SyntheticFixtureProvider):
        def get_daily_candles(self, instrument_key: str, start_date: date, end_date: date):
            calls["n"] += 1
            raise SourceAuthError("HTTP 401 token expired")

    bad_fx = _AuthFailingProvider(num_stocks=10, sessions=25)
    orch = IngestionOrchestrator(
        session_factory=isolated_db,
        constituent_source=bad_fx,
        market_provider=bad_fx,
        delivery_source=bad_fx,
        require_postgres=False,
    )
    run = orch.create_or_get_run("INITIAL_BACKFILL", bad_fx.end_date, window_sessions=25)
    report = orch.execute_run(run.id, delivery_days=1, include_auxiliary=False)
    assert report["status"] == "FAILED"
    assert calls["n"] == 1  # Immediately aborted on first 401 — zero tight-loop across other 19 tasks!


def test_f05_single_corrupt_instrument_does_not_abort_others(isolated_db):
    class _OneBadStockProvider(SyntheticFixtureProvider):
        def get_daily_candles(self, instrument_key: str, start_date: date, end_date: date):
            if instrument_key == self.stocks[2]["instrument_key"]:
                raise RuntimeError("Corrupt upstream candle payload for SYNTH003")
            return super().get_daily_candles(instrument_key, start_date, end_date)

    fx = _OneBadStockProvider(num_stocks=10, sessions=30)
    orch = IngestionOrchestrator(
        session_factory=isolated_db,
        constituent_source=fx,
        market_provider=fx,
        delivery_source=fx,
        require_postgres=False,
        max_workers=2,
        batch_size=5,
    )
    run = orch.create_or_get_run("INITIAL_BACKFILL", fx.end_date, window_sessions=30)
    report = orch.execute_run(run.id, delivery_days=2, include_auxiliary=False)
    assert report["status"] == "PARTIAL"  # Never falsely COMPLETED!
    assert report["failed_count"] == 1
    assert report["completed_count"] == 19  # 10 indices + 9 healthy stocks succeeded!


def test_f06_malformed_delivery_file_quarantined_prior_preserved(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=6, sessions=30)
    # First ingest a good day
    orch_good = IngestionOrchestrator(
        session_factory=isolated_db,
        constituent_source=fx,
        market_provider=fx,
        delivery_source=fx,
        require_postgres=False,
    )
    r1 = orch_good.create_or_get_run("INITIAL_BACKFILL", fx.end_date, window_sessions=30)
    orch_good.execute_run(r1.id, delivery_days=2, include_auxiliary=False)

    with isolated_db() as s:
        before_count = s.scalar(select(func.count(NseSwingDailyDelivery.id)))
        assert before_count == 12

    class _MalformedDeliverySource:
        def fetch_delivery_report(self, trade_date: date):
            raise SourceSchemaDriftError("Truncated CSV header corruption")

    orch_bad = IngestionOrchestrator(
        session_factory=isolated_db,
        constituent_source=fx,
        market_provider=fx,
        delivery_source=_MalformedDeliverySource(),
        require_postgres=False,
    )
    r2 = orch_bad.create_or_get_run("DAILY_INCREMENTAL", fx.end_date, window_sessions=30, force_new=True)
    rep2 = orch_bad.execute_run(r2.id, delivery_days=1, include_auxiliary=False)
    assert rep2["status"] == "PARTIAL"
    with isolated_db() as s:
        after_count = s.scalar(select(func.count(NseSwingDailyDelivery.id)))
        assert after_count == before_count  # Prior valid delivery records untouched!
        quarantined = s.scalars(select(NseSwingSourceFile).where(NseSwingSourceFile.status == "QUARANTINED")).all()
        assert len(quarantined) >= 1


def test_f07_mid_batch_worker_kill_and_checkpoint_resume(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=10, sessions=30)
    orch = IngestionOrchestrator(
        session_factory=isolated_db,
        constituent_source=fx,
        market_provider=fx,
        delivery_source=fx,
        require_postgres=False,
        batch_size=5,
    )
    run = orch.create_or_get_run("INITIAL_BACKFILL", fx.end_date, window_sessions=30)
    win = default_calendar.get_last_n_trading_days(fx.end_date, 30)
    with isolated_db() as s:
        refresh_all_ten_indices(s, fx, ingestion_run_id=run.id)
        resolve_provider_mappings(s, fx.get_instrument_master(), ingestion_run_id=run.id)
        members = get_active_universe_members(s)
        # Simulate crashed worker holding expired RUNNING leases on 4 tasks
        for m in members[:4]:
            s.add(
                NseSwingIngestionTask(
                    run_id=run.id,
                    task_key=f"stock_bars:{m['instrument_id']}:{win[0]}:{win[-1]}",
                    stage="STOCK_BARS",
                    target_ref=m["instrument_id"],
                    status="RUNNING",
                    lease_owner="dead-worker-99",
                    lease_expires_at=datetime.now(timezone.utc) - timedelta(minutes=10),
                )
            )
        s.commit()

    report = orch.execute_run(run.id, delivery_days=1, include_auxiliary=False, owner_id="recovery-worker-1")
    assert report["status"] == "COMPLETED"
    assert report["completed_count"] == 20  # 10 indices + 10 stocks (all 4 stale tasks reclaimed and completed!)


def test_f08_db_disconnect_fail_closed(isolated_db, monkeypatch):
    import app.services.nse_swing.ingestion_orchestrator as orch_mod

    monkeypatch.setattr(orch_mod, "_using_sqlite_fallback", True)
    fx = SyntheticFixtureProvider(num_stocks=5, sessions=20)
    orch = IngestionOrchestrator(
        session_factory=isolated_db,
        constituent_source=fx,
        market_provider=fx,
        delivery_source=fx,
        require_postgres=True,
    )
    with pytest.raises(RuntimeError, match="WAITING_FOR_DATABASE"):
        orch.create_or_get_run("INITIAL_BACKFILL", fx.end_date)


def test_f09_duplicate_scheduler_lease_rejected(isolated_db):
    fx = SyntheticFixtureProvider(num_stocks=5, sessions=20)
    orch = IngestionOrchestrator(
        session_factory=isolated_db,
        constituent_source=fx,
        market_provider=fx,
        delivery_source=fx,
        require_postgres=False,
    )
    run = orch.create_or_get_run("DAILY_INCREMENTAL", fx.end_date, window_sessions=20)
    lease_key = f"nse_swing_ingestion:DAILY_INCREMENTAL:{fx.end_date.isoformat()}"
    with isolated_db() as s:
        assert acquire_scheduler_lease(s, lease_key, "worker-A", ttl_seconds=600) is True

    # Worker B must be rejected cleanly without executing!
    res_b = orch.execute_run(run.id, owner_id="worker-B")
    assert res_b["status"] == "LEASE_HELD_BY_ANOTHER_WORKER"

    with isolated_db() as s:
        release_scheduler_lease(s, lease_key, "worker-A")


def test_f10_stale_worker_lease_reclaimed(isolated_db):
    lease_key = "nse_swing_ingestion:TEST:2026-11-27"
    with isolated_db() as s:
        s.add(
            NseSwingSchedulerLease(
                lease_key=lease_key,
                owner_id="crashed-worker",
                acquired_at=datetime.now(timezone.utc) - timedelta(hours=2),
                expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
            )
        )
        s.commit()
        assert acquire_scheduler_lease(s, lease_key, "fresh-worker", ttl_seconds=300) is True
        lease = s.get(NseSwingSchedulerLease, lease_key)
        assert lease is not None and lease.owner_id == "fresh-worker"


def test_f11_zero_row_and_drastic_drop_index_snapshot_rejected(isolated_db):
    adapter = NiftyIndicesConstituentAdapter()
    initial_rows = [(f"Co {i}", "IT", f"SYM{i:02d}", "EQ", f"INE500A010{i:02d}") for i in range(1, 21)]
    with isolated_db() as s:
        r1 = import_index_snapshot(
            s,
            adapter.parse_csv_bytes("NIFTY_IT", _sample_csv(initial_rows), source_uri="fixture://v1", as_of_date=date(2026, 11, 20)),
        )
        s.commit()
        assert r1["status"] == "IMPORTED"

        # 1. Zero-row snapshot must be rejected
        empty_fetch = ConstituentFetchResult(
            index_code="NIFTY_IT",
            source_name="test",
            source_uri="fixture://empty",
            as_of_date=date(2026, 11, 27),
            observed_at=datetime.now(timezone.utc),
            checksum="empty000",
            parser_version="v1",
            file_size_bytes=0,
            rows=[],
        )
        r_zero = import_index_snapshot(s, empty_fetch)
        assert r_zero["status"] == "FAILED"

        # 2. Sudden 75% constituent drop (20 -> 5) -> REVIEW_REQUIRED, previous active snapshot preserved!
        shrunk = adapter.parse_csv_bytes("NIFTY_IT", _sample_csv(initial_rows[:5]), source_uri="fixture://v2", as_of_date=date(2026, 11, 27))
        r_drop = import_index_snapshot(s, shrunk)
        s.commit()
        assert r_drop["status"] == "REVIEW_REQUIRED"

        active_members = get_active_universe_members(s)
        assert len(active_members) == 20  # Previous verified 20-stock snapshot remained active!


def test_f12_schema_drift_alert_raised(isolated_db):
    adapter = NiftyIndicesConstituentAdapter()
    bad_csv = b"WrongCol1,WrongCol2\nFoo,Bar\n"
    with pytest.raises(SourceSchemaDriftError, match="Schema drift"):
        adapter.parse_csv_bytes("NIFTY_50", bad_csv, source_uri="fixture://bad")

    class _DriftSource:
        def fetch_constituents(self, index_code: str):
            if index_code == "NIFTY_METAL":
                raise SourceSchemaDriftError("Header drift detected in NIFTY_METAL CSV")
            return SyntheticFixtureProvider(num_stocks=6, sessions=20).fetch_constituents(index_code)

    with isolated_db() as s:
        res = refresh_all_ten_indices(s, _DriftSource())
        s.commit()
        assert res["succeeded_count"] == 9
        assert res["failed_indices"] == ["NIFTY_METAL"]
        dq = s.scalars(
            select(NseSwingDataQualityEvent).where(NseSwingDataQualityEvent.quality_code == "INDEX_MEMBERSHIP_PARSE_FAILED")
        ).all()
        assert len(dq) == 1


# =============================================================================
# 15.4 SCALE & PERFORMANCE TEST — 600 INSTRUMENTS × 250 SESSIONS
# =============================================================================


def test_s01_600_instrument_scale_backfill_and_incremental(isolated_db):
    """Verify full 600-constituent 250-session backfill + incremental update bounds, memory & idempotency."""
    fx = SyntheticFixtureProvider(num_stocks=600, sessions=250)
    orch = IngestionOrchestrator(
        session_factory=isolated_db,
        constituent_source=fx,
        market_provider=fx,
        delivery_source=fx,
        require_postgres=False,
        max_workers=4,
        batch_size=50,
    )

    tracemalloc.start()
    t0 = time.perf_counter()
    run_bf = orch.create_or_get_run("INITIAL_BACKFILL", fx.end_date, window_sessions=250)
    rep_bf = orch.execute_run(run_bf.id, delivery_days=5, include_auxiliary=False)
    bf_elapsed_s = time.perf_counter() - t0
    _cur_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert rep_bf["status"] == "COMPLETED"
    assert rep_bf["expected_count"] == 610  # 10 indices + 600 deduplicated stocks
    assert rep_bf["completed_count"] == 610
    assert rep_bf["failed_count"] == 0

    with isolated_db() as s:
        stock_bars_cnt = s.scalar(select(func.count(NseSwingDailyStockBar.id)))
        idx_bars_cnt = s.scalar(select(func.count(NseSwingDailyIndexBar.id)))
        deliv_cnt = s.scalar(select(func.count(NseSwingDailyDelivery.id)))
        assert stock_bars_cnt == 600 * 250  # 150,000 daily stock bars!
        assert idx_bars_cnt == 10 * 250     # 2,500 daily index bars!
        assert deliv_cnt == 600 * 5         # 3,000 delivery rows!

    # Now execute DAILY_INCREMENTAL and verify incremental window + zero duplicates!
    t1 = time.perf_counter()
    run_inc = orch.create_or_get_run("DAILY_INCREMENTAL", fx.end_date, window_sessions=250)
    rep_inc = orch.execute_run(run_inc.id, delivery_days=2, include_auxiliary=False)
    inc_elapsed_s = time.perf_counter() - t1

    assert rep_inc["status"] == "COMPLETED"
    assert rep_inc["source_coverage"]["date_window"]["sessions"] <= 6  # Only recent overlap fetched, not 250!
    assert inc_elapsed_s < bf_elapsed_s

    with isolated_db() as s:
        assert s.scalar(select(func.count(NseSwingDailyStockBar.id))) == 600 * 250  # Zero duplicate bars!

    # Print measured scale benchmarks for test report evidence
    print(
        f"\n[SCALE_BENCHMARK] 600 stocks x 250 sessions (152,500 bars): "
        f"backfill={bf_elapsed_s:.2f}s, incremental={inc_elapsed_s:.2f}s, "
        f"peak_mem={peak_mem / (1024 * 1024):.1f} MiB"
    )
