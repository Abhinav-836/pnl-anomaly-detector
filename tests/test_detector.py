"""Run with:  python -m pytest -q"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from detector import Detector  # noqa: E402


def seeded(vendor_amounts):
    """Detector with 20 normal weekday payments per vendor."""
    det = Detector()
    det.first_ts = datetime(2025, 1, 1)
    t = datetime(2026, 1, 5, 11, 0)
    k = 0
    for i in range(20):
        for vid, (amt, gl) in vendor_amounts.items():
            day = t + timedelta(days=7 * i)
            det.score({"txn_id": f"S{k}", "posted_at": day, "vendor_id": vid, "gl_account": gl,
                       "invoice_no": f"{vid}-{i}", "amount": amt * (1 + 0.03 * ((i % 5) - 2)) + 0.37})
            k += 1
    return det


def txn(det, **kw):
    base = {"txn_id": "N1", "posted_at": datetime(2026, 6, 3, 11, 0), "vendor_id": "BIG",
            "gl_account": "COGS", "invoice_no": "NEW-1", "amount": 1.0}
    base.update(kw)
    return det.score(base)


VENDORS = {"BIG": (2_000_000, "COGS"), "SMALL": (300, "Supplies")}


def test_big_payment_normal_for_big_vendor():
    r = txn(seeded(VENDORS), amount=2_050_000.10)
    assert r["severity"] == "ok"


def test_same_size_payment_flagged_for_small_vendor():
    r = txn(seeded(VENDORS), vendor_id="SMALL", gl_account="Supplies", amount=9_400.10)
    assert "amount_outlier" in [f["rule"] for f in r["flags"]]


def test_duplicate_invoice():
    det = seeded(VENDORS)
    txn(det, txn_id="A", invoice_no="X-1", amount=1_990_000.5)
    r = txn(det, txn_id="B", invoice_no="X-1", amount=1_990_000.5)
    assert r["flags"][0]["rule"] == "duplicate_invoice"


def test_split_below_limit():
    det = seeded({"MID": (4_000, "IT")})
    txn(det, txn_id="A", vendor_id="MID", gl_account="IT", invoice_no="a", amount=9_850)
    r = txn(det, txn_id="B", vendor_id="MID", gl_account="IT", invoice_no="b", amount=9_790,
            posted_at=datetime(2026, 6, 4, 11, 0))
    assert "split_below_limit" in [f["rule"] for f in r["flags"]]


def test_real_time_matches_batch(tmp_path):
    import pandas as pd
    rows = [{"txn_id": f"T{i}", "posted_at": datetime(2026, 1, 5, 11) + timedelta(days=i),
             "vendor_id": "V", "gl_account": "G", "invoice_no": f"I{i}",
             "amount": 500 + (i % 7)} for i in range(30)]
    rows.append({**rows[-1], "txn_id": "T99", "invoice_no": "I99", "amount": 25_000,
                 "posted_at": datetime(2026, 2, 20, 11)})
    _, batch = Detector().score_batch(pd.DataFrame(rows))
    live = Detector()
    stream = [live.score(r) for r in rows]
    assert [r["risk_score"] for r in batch] == [r["risk_score"] for r in stream]


def test_state_round_trip(tmp_path):
    det = seeded(VENDORS)
    p = tmp_path / "s.json"
    det.save(p)
    again = Detector.load(p)
    a = txn(det, vendor_id="SMALL", gl_account="Supplies", amount=9_400.10)
    b = txn(again, vendor_id="SMALL", gl_account="Supplies", amount=9_400.10)
    assert a["risk_score"] == b["risk_score"]
