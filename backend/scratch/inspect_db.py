import sqlite3, json

conn = sqlite3.connect("marketlab.db")
c = conn.cursor()
import sqlite3, json

conn = sqlite3.connect("marketlab.db")
c = conn.cursor()
runs = c.execute("SELECT id, strategy_name, timeframe, start_date, end_date, metrics_json, trades_json FROM backtest_runs").fetchall()
print(f"Total runs in db: {len(runs)}")
for r in runs:
    metrics = json.loads(r[5])
    trades = json.loads(r[6])
    print(f"\nID: {r[0]} | Strat: {r[1]} | TF: {r[2]} | Trades: {len(trades)}")
    print(f"  Aggregates: Gross={metrics.get('gross_pnl')}, Costs={metrics.get('total_costs')}, Net={metrics.get('net_pnl')}")
    discrepancies = []
    for t in trades:
        num = t.get("trade_number")
        gross = t.get("gross_pnl", 0.0)
        costs = t.get("brokerage_and_costs", 0.0)
        net = t.get("net_pnl", 0.0)
        expected_net = round(gross - costs, 2)
        if abs(expected_net - net) > 0.02:
            discrepancies.append((num, gross, costs, net, expected_net))
    if discrepancies:
        print(f"  WARNING: Discrepancies found in {len(discrepancies)} trades:")
        for d in discrepancies[:10]:
            print(f"    Trade #{d[0]}: Gross={d[1]}, Costs={d[2]}, Net={d[3]}, Expected={d[4]}")
    else:
        print("  All trades strictly satisfy: net_pnl == gross_pnl - brokerage_and_costs")
    if len(trades) >= 8:
        t8 = trades[7]
        print(f"  Trade #8 data: {t8}")

