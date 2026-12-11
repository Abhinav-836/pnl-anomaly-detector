"""Batch mode: analyse every transaction in a CSV file.

    python run_batch.py data/transactions.csv
    python run_batch.py my_ledger.csv --history last_year.csv --approval-limit 25000

Writes:
    output/scored_transactions.csv   every row + risk_score, severity, rules, reasons
    output/flagged.csv               only the flagged rows, highest risk first
    output/report.html               the report to open in a browser
    output/detector_state.json       learned baselines, for the real-time service

Required columns: txn_id, posted_at, vendor_id, gl_account, invoice_no, amount
Optional: vendor_name (used in the reasons), anything else is kept as-is.
"""
import argparse
import os
import time

import pandas as pd

from config import Config
from detector import Detector
from report import build_report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", help="transactions to analyse")
    ap.add_argument("--history", help="optional earlier transactions to learn baselines from first")
    ap.add_argument("--approval-limit", type=float, help="company approval limit (default 10000)")
    ap.add_argument("--out", default="output")
    args = ap.parse_args()

    cfg = Config()
    if args.approval_limit:
        cfg.approval_limit = args.approval_limit
    det = Detector(cfg)

    if args.history:
        det.learn(pd.read_csv(args.history, keep_default_na=False))
        det.cfg.warmup_days = 0          # baselines already exist

    df = pd.read_csv(args.csv, keep_default_na=False)
    t0 = time.perf_counter()
    scored, results = det.score_batch(df)
    secs = time.perf_counter() - t0

    os.makedirs(args.out, exist_ok=True)
    scored.to_csv(f"{args.out}/scored_transactions.csv", index=False)
    flagged = scored[scored.severity != "ok"].sort_values(["risk_score", "posted_at"], ascending=[False, True])
    flagged.to_csv(f"{args.out}/flagged.csv", index=False)
    build_report(scored, results, det, os.path.basename(args.csv), secs, f"{args.out}/report.html")
    det.save(f"{args.out}/detector_state.json")

    counts = scored.severity.value_counts()
    print(f"Analysed {len(scored):,} transactions in {secs:.2f} s")
    print(f"  high {counts.get('high', 0)} · medium {counts.get('medium', 0)} · low {counts.get('low', 0)}")
    print(f"Report: {args.out}/report.html")


if __name__ == "__main__":
    main()
