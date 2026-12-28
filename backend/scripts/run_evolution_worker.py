"""Standalone CLI & Background Runner for Market Lab's 4-Domain Strategy Evolution Lab.

Usage:
  python backend/scripts/run_evolution_worker.py --mode bootstrap
  python backend/scripts/run_evolution_worker.py --mode nightly
  python backend/scripts/run_evolution_worker.py --mode shadow-tick
"""
from __future__ import annotations

import argparse
import json
import time

from app.storage import database as db
from app.strategy_evolution.context_enricher import bootstrap_historical_memory
from app.strategy_evolution.intelligence import run_attribution_and_hypotheses
from app.strategy_evolution.live_shadow import run_nightly_evolution_cycle, run_shadow_observation_tick
from app.strategy_evolution.spec import VALID_DOMAINS


def main() -> None:
    parser = argparse.ArgumentParser(description="Market Lab Strategy Evolution Lab Runner")
    parser.add_argument("--mode", choices=("bootstrap", "nightly", "shadow-tick"), default="bootstrap")
    parser.add_argument("--domains", nargs="*", default=None)
    parser.add_argument("--max-trades", type=int, default=1200)
    parser.add_argument("--use-ollama", action="store_true")
    args = parser.parse_args()

    t0 = time.time()
    db.initialize_database()
    with db.SessionLocal() as s:
        if args.mode == "bootstrap":
            ing = bootstrap_historical_memory(s, domains=args.domains, max_trades_per_domain=args.max_trades)
            attr = {}
            for dom in (args.domains or list(VALID_DOMAINS)):
                if dom in VALID_DOMAINS:
                    attr[dom] = run_attribution_and_hypotheses(s, domain=dom, use_ollama=args.use_ollama)
            print(json.dumps({"mode": "bootstrap", "elapsed_s": round(time.time() - t0, 1), "ingest": ing, "intelligence": attr}, indent=2))
        elif args.mode == "nightly":
            res = run_nightly_evolution_cycle(s, domains=args.domains, trigger_source="CLI_NIGHTLY", use_ollama=args.use_ollama)
            print(json.dumps({"mode": "nightly", "elapsed_s": round(time.time() - t0, 1), **res}, indent=2, default=str))
        else:
            res = run_shadow_observation_tick(s)
            print(json.dumps({"mode": "shadow-tick", "elapsed_s": round(time.time() - t0, 1), **res}, indent=2))


if __name__ == "__main__":
    main()
