"""Real-time mode: score new transactions one at a time, as they are posted.

Loads the baselines saved by run_batch.py, then checks three new payments.
In production the same Detector.score() call sits behind the API in api.py.

    python run_batch.py data/transactions.csv
    python realtime_demo.py
"""
import json

from detector import Detector

det = Detector.load("output/detector_state.json")

new_transactions = [
    # A $2.3M payment to a vendor that always bills millions: normal.
    {"txn_id": "RT-1", "posted_at": "2026-12-01T10:15", "vendor_id": "V000",
     "vendor_name": "Northwind Steel Supply", "gl_account": "Cost of Goods Sold",
     "invoice_no": "INV-000-9001", "amount": 2_310_000.55},
    # A $9,000 payment to a taxi company that usually bills ~$50: flagged.
    {"txn_id": "RT-2", "posted_at": "2026-12-01T10:16", "vendor_id": "V026",
     "vendor_name": "Metro Cab Co", "gl_account": "Travel",
     "invoice_no": "MC-77810", "amount": 9_000.00},
    # Same invoice number as RT-1, posted again on a Sunday night: flagged.
    {"txn_id": "RT-3", "posted_at": "2026-12-06T23:40", "vendor_id": "V000",
     "vendor_name": "Northwind Steel Supply", "gl_account": "Cost of Goods Sold",
     "invoice_no": "INV-000-9001", "amount": 2_310_000.55},
]

for txn in new_transactions:
    r = det.score(txn)          # checks, then learns from it
    print(f"\n{r['txn_id']}  {r['vendor_name']}  ${r['amount']:,.2f}  ->  "
          f"{r['severity'].upper()} ({r['risk_score']} pts)")
    for f in r["flags"]:
        print(f"   - {f['reason']}")
    if not r["flags"]:
        b = r["vendor_baseline"]
        print(f"   normal for this vendor (typical ${b['median']:,.0f}, flagged above ${b['flag_above']:,.0f})")

print("\nFull JSON for the last one (what the API returns):")
print(json.dumps(r, indent=2))
