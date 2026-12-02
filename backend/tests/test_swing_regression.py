from datetime import date, datetime, timezone
import json

from fastapi.testclient import TestClient

from app import config
from app.main import app
from app.schemas.market import BacktestRunOut
from app.storage.database import _normalize_swing_skipped_trades, get_backtest_run


def test_normalize_swing_skipped_trades_handles_gap_audits() -> None:
    raw = [
        {
            "symbol": "BEL",
            "date": "2023-03-31",
            "day_t_close": 91.55,
            "open_price": 94.25,
            "gap_pct": 2.95,
            "rejection_code": "ENTRY_GAP_EXCEEDED",
            "threshold_pct": 2.5,
        }
    ]
    normalized = _normalize_swing_skipped_trades(raw, date(2022, 1, 3))
    assert len(normalized) == 1
    item = normalized[0]
    assert item["symbol"] == "BEL"
    assert item["direction"] == "LONG"
    assert item["reason"] == "ENTRY_GAP_EXCEEDED"
    assert item["signal_price"] == 94.25
    assert item["stop_loss"] == 91.55
    assert item["session_date"] == "2023-03-31"
    assert "gap 2.95%" in item["details"]


def test_swing_run_report_endpoint_preserves_trade_metadata_and_normalizes_skipped(monkeypatch) -> None:
    fake_run = {
        "id": "SWING_RUN_test_001",
        "strategy_id": "VOLUME_LIQUIDITY_SWEEP",
        "strategy_name": "Volume Liquidity Sweep",
        "strategy_version": 1,
        "instrument_key": "NSE_EQ|NIFTY_50",
        "symbol": "NIFTY_50",
        "timeframe": "1d",
        "setup_timeframe": None,
        "confirmation_timeframe": None,
        "start_date": date(2022, 1, 3),
        "end_date": date(2026, 11, 9),
        "initial_capital": 100000.0,
        "config": {
            "initial_capital": 100000.0,
            "sizing_type": "fixed_capital",
            "sizing_value": 100000.0,
            "execution_model": "equity_swing",
        },
        "metrics": {
            "initial_capital": 100000.0,
            "ending_capital": 115000.0,
            "gross_pnl": 15400.0,
            "total_costs": 400.0,
            "net_pnl": 15000.0,
            "total_return_pct": 15.0,
            "total_trades": 1,
            "winning_trades": 1,
            "losing_trades": 0,
            "scratch_trades": 0,
            "win_rate_pct": 100.0,
            "break_even_win_rate_pct": 23.08,
            "profit_factor": 9.9,
            "win_loss_ratio": 1.0,
            "max_drawdown_amount": 0.0,
            "max_drawdown_pct": 0.0,
            "max_drawdown_duration_bars": 0,
            "expectancy_per_trade": 15000.0,
            "expectancy_r": 3.33,
            "sharpe_ratio": 1.5,
            "sortino_ratio": 1.5,
            "exposure_pct": 0.0,
            "avg_win": 15000.0,
            "avg_loss": 0.0,
            "avg_win_r": 3.33,
            "avg_loss_r": 0.0,
            "largest_winning_trade": 15000.0,
            "largest_losing_trade": 0.0,
            "max_consecutive_wins": 1,
            "max_consecutive_losses": 0,
            "avg_planned_rr": 3.33,
            "avg_realized_rr": 3.33,
            "avg_favorable_excursion_r": 0.0,
            "avg_adverse_excursion_r": 0.0,
            "long_trades_count": 1,
            "long_win_rate_pct": 100.0,
            "short_trades_count": 0,
            "short_win_rate_pct": 0.0,
            "raw_breakout_candidates_count": 0,
            "htf_setups_count": 0,
            "skipped_trades_count": 1,
            "false_breakouts_count": 0,
            "no_follow_through_count": 0,
            "hard_stop_exits_count": 0,
            "target_exits_count": 1,
        },
        "equity_curve": [{"time": 1667759400, "equity": 100000.0, "drawdown_pct": 0.0, "net_pnl": 0.0}],
        "daily_pnl": [{"date": "2022-11-10", "trades_count": 1, "gross_pnl": 15400.0, "costs": 400.0, "net_pnl": 15000.0, "accumulated_pnl": 15000.0}],
        "trades": [
            {
                "trade_number": 1,
                "symbol": "INFY",
                "instrument_key": "NSE_EQ|INE009A01021",
                "direction": "LONG",
                "entry_time": 1667759400,
                "exit_time": 1668018600,
                "entry_date": "2022-11-07",
                "exit_date": "2022-11-10",
                "entry_price": 1522.16,
                "exit_price": 1674.38,
                "quantity": 65,
                "stop_loss": 1491.72,
                "target": 1674.38,
                "gross_pnl": 9894.3,
                "brokerage_and_costs": 387.85,
                "net_pnl": 9506.45,
                "return_pct": 9.6,
                "exit_reason": "TARGET",
                "holding_duration_bars": 4,
                "session_date": "2022-11-07",
            }
        ],
        "skipped_trades": _normalize_swing_skipped_trades(
            [
                {
                    "symbol": "BEL",
                    "date": "2023-03-31",
                    "day_t_close": 91.55,
                    "open_price": 94.25,
                    "gap_pct": 2.95,
                    "rejection_code": "ENTRY_GAP_EXCEEDED",
                    "threshold_pct": 2.5,
                }
            ],
            date(2022, 1, 3),
        ),
        "config_snapshot": {"domain": "equity_swing", "execution_model": "equity_swing"},
        "created_at": datetime.now(timezone.utc),
    }

    monkeypatch.setattr("app.main.get_backtest_run", lambda run_id: fake_run if run_id == "SWING_RUN_test_001" else None)

    client = TestClient(app)
    resp = client.get("/api/backtest/runs/SWING_RUN_test_001")
    assert resp.status_code == 200
    body = resp.json()
    validated = BacktestRunOut.model_validate(body)
    assert validated.trades[0].instrument_key == "NSE_EQ|INE009A01021"
    assert validated.trades[0].entry_date == "2022-11-07"
    assert validated.trades[0].exit_date == "2022-11-10"
    assert len(validated.skipped_trades) == 1
    assert validated.skipped_trades[0].symbol == "BEL"


def test_demo_instrument_history_and_levels_work_in_upstox_mode(monkeypatch) -> None:
    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")
    client = TestClient(app)

    hist = client.get("/api/chart/history", params={"instrument_key": "DEMO:NIFTY50", "interval": "5m"})
    assert hist.status_code == 200
    assert hist.json()["demo_only"] is True
    assert hist.json()["candle_count"] > 0

    lvls = client.get("/api/chart/levels", params={"instrument_key": "DEMO:NIFTY50"})
    assert lvls.status_code == 200
    assert lvls.json()["demo_only"] is True
    assert len(lvls.json()["levels"]) > 0


def test_demo_chart_history_matches_backtest_candles_across_windows(monkeypatch) -> None:
    from app.services.demo_data import build_history, build_history_range
    from app.services.market_data import _L1_CACHE

    _L1_CACHE.clear()
    target_day = date(2026, 10, 1)
    # 2026-10-01 10:05 IST == 2026-10-01T04:35:00Z
    ts_1005_ist = int(datetime(2026, 10, 1, 4, 35, tzinfo=timezone.utc).timestamp())

    single = {c["time"]: c for c in build_history("DEMO:NIFTY50", "5m", target_day)}
    multi = {
        c["time"]: c
        for c in build_history_range("DEMO:NIFTY50", "5m", date(2026, 10, 1), date(2026, 10, 20))
        if c["time"] in single
    }
    assert set(multi.keys()) == set(single.keys())
    for ts, candle in single.items():
        assert multi[ts] == candle
    assert single[ts_1005_ist]["open"] == 25270.31

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")
    client = TestClient(app)

    for range_days in (1, 2, 5):
        resp = client.get(
            "/api/chart/history",
            params={
                "instrument_key": "DEMO:NIFTY50",
                "interval": "5m",
                "session_date": "2026-10-01",
                "range_days": range_days,
            },
        )
        assert resp.status_code == 200
        by_time = {c["time"]: c for c in resp.json()["candles"]}
        for ts, candle in single.items():
            assert by_time[ts] == candle


def test_market_ws_handles_demo_and_provider_errors_cleanly(monkeypatch) -> None:
    from app.providers.upstox import UpstoxProviderError

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")
    client = TestClient(app)

    # 1. Synthetic DEMO instrument must not hit Upstox resolution and closes cleanly
    with client.websocket_connect("/ws/market?instrument_key=DEMO:NIFTY50&interval=5m") as ws:
        connecting = ws.receive_json()
        assert connecting["status"] == "connecting"
        msg = ws.receive_json()
        assert msg["type"] == "connection_status"
        assert msg["status"] == "disconnected"

    # 2. Missing instrument in Upstox mode must emit error status and close without ASGI exception
    monkeypatch.setattr("app.main.upstox_client._access_token", "dummy-token")

    async def _fail_resolve(_key: str):
        raise UpstoxProviderError(404, "Instrument key was not found")

    monkeypatch.setattr("app.main.upstox_client.aresolve_instrument", _fail_resolve)
    with client.websocket_connect("/ws/market?instrument_key=NSE_EQ|MISSING&interval=5m") as ws:
        connecting = ws.receive_json()
        assert connecting["status"] == "connecting"
        err = ws.receive_json()
        assert err["status"] == "error"
        assert "not found" in err["message"].lower()



