"""NSE Equity Instrument Master, Universe Definitions, and Watchlist Management for Swing Trading."""
from __future__ import annotations

import gzip
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.schemas.market import InstrumentOut

logger = logging.getLogger("market_lab.swing.universe")

# Predefined Official NIFTY 50 and NIFTY 100 benchmark constituent symbols
NIFTY_50_SYMBOLS = (
    "RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK", "BHARTIARTL", "SBIN", "LT", "ITC", "HINDUNILVR",
    "KOTAKBANK", "AXISBANK", "TATAMOTORS", "BAJFINANCE", "MARUTI", "SUNPHARMA", "TITAN", "ASIANPAINT",
    "TATASTEEL", "NTPC", "POWERGRID", "WIPRO", "HCLTECH", "ONGC", "COALINDIA", "ADANIENT", "ADANIPORTS",
    "ULTRACEMCO", "JSWSTEEL", "NESTLEIND", "TECHM", "M&M", "BAJAJFINSV", "INDUSINDBK", "HEROMOTOCO",
    "GRASIM", "EICHERMOT", "DIVISLAB", "CIPLA", "DRREDDY", "APOLLOHOSP", "TATACONSUM", "BRITANNIA",
    "BPCL", "SBILIFE", "HDFCLIFE", "LTIM", "SHRIRAMFIN", "HINDALCO", "BEL"
)

NIFTY_NEXT_50_SYMBOLS = (
    "ABB", "AMBUJACEM", "BANKBARODA", "BOSCHLTD", "CANBK", "CHOLAFIN", "COLPAL", "CUMMINSIND", "DABUR",
    "DLF", "GAIL", "HAL", "HAVELLS", "INDIGO", "IOC", "JIOFIN", "MOTHERSON", "PERSISTENT", "PIDILITIND",
    "PNB", "POLYCAB", "SHREECEM", "SIEMENS", "TRENT", "TVSMOTOR", "VBL", "VEDL", "ZOMATO", "ADANIGREEN",
    "ADANIPOWER", "ATGL", "BAJAJHLDNG", "BERGEPAINT", "DMART", "ICICIGI", "ICICIPRULI", "IRCTC", "JINDALSTEL",
    "LICI", "MARICO", "NAUKRI", "PFC", "RECLTD", "SBICARD", "SRF", "TATAPOWER", "TORNTPHARM", "UNITDSPR",
    "VARUN", "ZYDUSLIFE"
)

NIFTY_100_SYMBOLS = NIFTY_50_SYMBOLS + NIFTY_NEXT_50_SYMBOLS

SURVIVORSHIP_BIAS_DISCLOSURE = (
    "CURRENT_UNIVERSE_ONLY: Historical tests run on current index constituents; "
    "subject to survivorship bias for delisted, merged, or replaced securities prior to 2026."
)

# Known historical reconstitution events with effective dates
HISTORICAL_RECONSTITUTIONS = [
    {"effective_date": "2024-03-28", "index": "NIFTY_50", "added": ["SHRIRAMFIN"], "removed": ["UPL"]},
    {"effective_date": "2024-09-30", "index": "NIFTY_50", "added": ["BEL", "TRENT"], "removed": ["DIVISLAB", "LTIM"]},
    {"effective_date": "2023-07-13", "index": "NIFTY_50", "added": ["LTIM"], "removed": ["HDFC"]},
]


@dataclass
class SwingStockInfo:
    instrument_key: str = ""
    symbol: str = ""
    name: str = ""
    isin: str = ""
    exchange: str = "NSE"
    segment: str = "EQUITY"
    lot_size: int = 1
    tick_size: float = 0.05
    is_nifty50: bool = False
    is_nifty100: bool = False
    is_active: bool = True
    last_close: float | None = None
    median_turnover_20d: float | None = None  # in INR (Price * Volume)
    sector: str = ""
    market_cap_tier: str = "LARGE_CAP"

    def __post_init__(self):
        if not self.instrument_key and self.symbol:
            self.instrument_key = f"NSE_EQ|{self.symbol}"
        if not self.name and self.symbol:
            self.name = self.symbol

    @property
    def company_name(self) -> str:
        return self.name

# Backward compatibility alias
StockInstrument = SwingStockInfo



@dataclass
class Watchlist:
    id: str
    name: str
    description: str = ""
    instrument_keys: list[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "symbols": [universe_manager.get_stock(k).symbol for k in self.instrument_keys if universe_manager.get_stock(k)] if self.instrument_keys else [],
            "created_at": int(self.created_at.timestamp()),
            "is_system": self.id in ("wl_nifty50", "wl_nifty100"),
        }


class SwingUniverseManager:
    """Singleton manager for NSE equity universe, watchlists, and search."""

    def __init__(self, cache_file_path: Path | None = None):
        self._cache_path = cache_file_path or (Path(__file__).resolve().parents[3] / ".cache" / "NSE.json.gz")
        self._stocks: dict[str, SwingStockInfo] = {}  # instrument_key -> info
        self._by_symbol: dict[str, SwingStockInfo] = {}  # symbol.upper() -> info
        self._by_isin: dict[str, SwingStockInfo] = {}  # isin.upper() -> info
        self._watchlists: dict[str, Watchlist] = {}
        self._initialized = False

    def load_master(self, force_reload: bool = False) -> None:
        if self._initialized and not force_reload:
            return

        if not self._cache_path.exists():
            logger.warning("Upstox NSE cache path %s does not exist", self._cache_path)
            return

        try:
            raw = self._cache_path.read_bytes()
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            records = json.loads(raw.decode("utf-8-sig"))
            if isinstance(records, dict):
                records = records.get("data", records.get("instruments", []))

            stocks: dict[str, SwingStockInfo] = {}
            by_sym: dict[str, SwingStockInfo] = {}
            by_isin: dict[str, SwingStockInfo] = {}

            nifty50_set = set(NIFTY_50_SYMBOLS)
            nifty100_set = set(NIFTY_100_SYMBOLS)

            for item in records:
                if not isinstance(item, dict):
                    continue
                if item.get("segment") != "NSE_EQ" or item.get("instrument_type") != "EQ":
                    continue
                key = str(item.get("instrument_key") or "")
                symbol = str(item.get("trading_symbol") or "").upper().strip()
                isin = str(item.get("isin") or "").upper().strip()
                name = str(item.get("name") or symbol).strip()
                lot_size = int(item.get("lot_size") or 1)
                tick_size = float(item.get("tick_size") or 0.05)

                if not key or not symbol:
                    continue

                info = SwingStockInfo(
                    instrument_key=key,
                    symbol=symbol,
                    name=name,
                    isin=isin,
                    exchange="NSE",
                    segment="EQUITY",
                    lot_size=lot_size,
                    tick_size=tick_size,
                    is_nifty50=symbol in nifty50_set,
                    is_nifty100=symbol in nifty100_set,
                    is_active=True,
                )
                stocks[key] = info
                by_sym[symbol] = info
                if isin:
                    by_isin[isin] = info

            self._stocks = stocks
            self._by_symbol = by_sym
            self._by_isin = by_isin
            self._initialized = True
            logger.info("SwingUniverseManager loaded %d active NSE cash equities", len(self._stocks))
            self._seed_default_watchlists()
        except Exception as exc:
            logger.error("Failed to load NSE equity master for swing module: %s", exc, exc_info=True)

    def _seed_default_watchlists(self) -> None:
        if "wl_nifty50" not in self._watchlists:
            keys_50 = [self._by_symbol[s].instrument_key for s in NIFTY_50_SYMBOLS if s in self._by_symbol]
            self._watchlists["wl_nifty50"] = Watchlist(
                id="wl_nifty50",
                name="NIFTY 50 Bluechips",
                description="Top 50 high-liquidity large-cap benchmark stocks on the National Stock Exchange.",
                instrument_keys=keys_50,
            )
        if "wl_nifty100" not in self._watchlists:
            keys_100 = [self._by_symbol[s].instrument_key for s in NIFTY_100_SYMBOLS if s in self._by_symbol]
            self._watchlists["wl_nifty100"] = Watchlist(
                id="wl_nifty100",
                name="NIFTY 100 Leaders",
                description="Top 100 market capitalization liquid equities across key Indian growth sectors.",
                instrument_keys=keys_100,
            )

    def get_stock(self, key_or_symbol: str) -> SwingStockInfo | None:
        self.load_master()
        if key_or_symbol in self._stocks:
            return self._stocks[key_or_symbol]
        sym = key_or_symbol.upper().strip()
        if sym in self._by_symbol:
            return self._by_symbol[sym]
        if sym in self._by_isin:
            return self._by_isin[sym]
        return None

    def search_stocks(self, query: str, limit: int = 25) -> list[SwingStockInfo]:
        self.load_master()
        q = query.strip().upper()
        if not q:
            # Return top Nifty 50 stocks by default
            return [self._by_symbol[s] for s in NIFTY_50_SYMBOLS if s in self._by_symbol][:limit]

        matches: list[SwingStockInfo] = []
        # Exact symbol match first
        if q in self._by_symbol:
            matches.append(self._by_symbol[q])

        for stock in self._stocks.values():
            if stock.symbol == q:
                continue
            if stock.symbol.startswith(q) or q in stock.name.upper() or q in stock.isin:
                matches.append(stock)
                if len(matches) >= limit:
                    break
        return matches

    def get_universe_stocks(self, universe_name: str) -> list[SwingStockInfo]:
        self.load_master()
        u = universe_name.upper().strip()
        if u in ("NIFTY_50", "NIFTY50", "NIFTY 50"):
            return [self._by_symbol[s] for s in NIFTY_50_SYMBOLS if s in self._by_symbol]
        if u in ("NIFTY_100", "NIFTY100", "NIFTY 100"):
            return [self._by_symbol[s] for s in NIFTY_100_SYMBOLS if s in self._by_symbol]
        if u in ("NIFTY_200", "NIFTY200", "NIFTY_500", "NIFTY500", "ALL_EQUITIES"):
            return list(self._stocks.values())[:500]
        # Check custom watchlist
        if universe_name in self._watchlists:
            wl = self._watchlists[universe_name]
            return [self._stocks[k] for k in wl.instrument_keys if k in self._stocks]
        # Default to Nifty 50
        return [self._by_symbol[s] for s in NIFTY_50_SYMBOLS if s in self._by_symbol]

    def list_watchlists(self) -> list[Watchlist]:
        self.load_master()
        return list(self._watchlists.values())

    def get_watchlist(self, watchlist_id: str) -> Watchlist | None:
        self.load_master()
        return self._watchlists.get(watchlist_id)

    def create_watchlist(self, name: str, description: str = "", instrument_keys: list[str] | None = None) -> Watchlist:
        self.load_master()
        wl_id = f"wl_{len(self._watchlists) + 1}_{int(datetime.now(timezone.utc).timestamp())}"
        valid_keys = [k for k in (instrument_keys or []) if k in self._stocks]
        wl = Watchlist(
            id=wl_id,
            name=name.strip(),
            description=description.strip(),
            instrument_keys=valid_keys,
        )
        self._watchlists[wl_id] = wl
        return wl

    def update_watchlist(self, watchlist_id: str, name: str | None = None, description: str | None = None, instrument_keys: list[str] | None = None) -> Watchlist | None:
        self.load_master()
        wl = self._watchlists.get(watchlist_id)
        if not wl:
            return None
        if name is not None:
            wl.name = name.strip()
        if description is not None:
            wl.description = description.strip()
        if instrument_keys is not None:
            wl.instrument_keys = [k for k in instrument_keys if k in self._stocks]
        wl.updated_at = datetime.now(timezone.utc)
        return wl

    def delete_watchlist(self, watchlist_id: str) -> bool:
        self.load_master()
        if watchlist_id in ("wl_nifty50", "wl_nifty100"):
            return False  # System default watchlists cannot be deleted
        return self._watchlists.pop(watchlist_id, None) is not None

    def get_universe_symbols(self, universe_name: str) -> list[str]:
        return [s.symbol for s in self.get_universe_stocks(universe_name)]

    def list_universes(self) -> list[dict[str, Any]]:
        self.load_master()
        return [
            {
                "key": "NIFTY_50",
                "name": "NIFTY 50 Benchmark",
                "description": "Top 50 high-liquidity bluechip leaders on NSE",
                "count": len([s for s in NIFTY_50_SYMBOLS if s in self._by_symbol]),
                "sample_symbols": list(NIFTY_50_SYMBOLS[:8]),
            },
            {
                "key": "NIFTY_100",
                "name": "NIFTY 100 Leaders",
                "description": "Top 100 large and upper mid-cap equities",
                "count": len([s for s in NIFTY_100_SYMBOLS if s in self._by_symbol]),
                "sample_symbols": list(NIFTY_100_SYMBOLS[:8]),
            },
            {
                "key": "ALL_EQUITIES",
                "name": "All NSE Cash Equities",
                "description": "Complete active NSE cash market equity universe",
                "count": len(self._stocks),
                "sample_symbols": ["RELIANCE", "TCS", "INFY", "HDFCBANK", "ITC"],
            },
        ]

    def get_watchlists(self) -> list[dict[str, Any]]:
        self.load_master()
        res = []
        for wl in self._watchlists.values():
            syms = []
            for k in wl.instrument_keys:
                stk = self.get_stock(k)
                if stk:
                    syms.append(stk.symbol)
            res.append({
                "id": wl.id,
                "name": wl.name,
                "description": wl.description,
                "symbols": syms,
                "created_at": int(wl.created_at.timestamp()),
                "is_system": wl.id in ("wl_nifty50", "wl_nifty100"),
            })
        return res

    def add_to_watchlist(self, watchlist_id: str, symbol: str) -> bool:
        self.load_master()
        wl = self._watchlists.get(watchlist_id)
        if not wl:
            return False
        stk = self.get_stock(symbol)
        if not stk:
            return False
        if stk.instrument_key not in wl.instrument_keys:
            wl.instrument_keys.append(stk.instrument_key)
            wl.updated_at = datetime.now(timezone.utc)
        return True

    def remove_from_watchlist(self, watchlist_id: str, symbol: str) -> bool:
        self.load_master()
        wl = self._watchlists.get(watchlist_id)
        if not wl:
            return False
        stk = self.get_stock(symbol)
        if not stk:
            return False
        if stk.instrument_key in wl.instrument_keys:
            wl.instrument_keys.remove(stk.instrument_key)
            wl.updated_at = datetime.now(timezone.utc)
        return True


# Global singleton instance
universe_manager = SwingUniverseManager()


def get_universe_manager() -> SwingUniverseManager:
    return universe_manager

