"""Make a realistic synthetic P&L transaction file for the demo.

46 vendors whose normal payment sizes range from ~$40 to ~$2.5 million,
11 months of postings, and a set of planted problems (labelled in the
`planted_issue` column so we can measure how well the detector finds them;
the detector itself never reads that column).

    python generate_data.py            -> data/transactions.csv
"""
import os
import random
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

SEED = 7
START = datetime(2026, 1, 1)
END = datetime(2026, 11, 30)

# name, P&L account, median amount, spread (log), payments per month, fixed amount?
VENDORS = [
    ("Northwind Steel Supply", "Cost of Goods Sold", 1_850_000, 0.30, 3, False),
    ("Harbor Freight Logistics", "Cost of Goods Sold", 640_000, 0.35, 4, False),
    ("Pacific Resin Co", "Cost of Goods Sold", 2_400_000, 0.25, 2, False),
    ("Granite Packaging Inc", "Cost of Goods Sold", 185_000, 0.40, 6, False),
    ("Bluewater Components", "Cost of Goods Sold", 72_000, 0.45, 8, False),
    ("Summit Electrical Parts", "Cost of Goods Sold", 31_500, 0.50, 10, False),
    ("Delta Fasteners", "Cost of Goods Sold", 4_200, 0.45, 12, False),
    ("Keystone Labels", "Cost of Goods Sold", 2_850, 0.40, 8, False),
    ("Riverside Plaza LLC", "Rent", 48_500, 0.0, 1, True),
    ("Midtown Storage Units", "Rent", 3_250, 0.0, 1, True),
    ("Metro Power & Light", "Utilities", 21_000, 0.20, 1, False),
    ("City Water Dept", "Utilities", 2_300, 0.18, 1, False),
    ("FiberLink Internet", "Utilities", 899, 0.0, 1, True),
    ("Cloudnest Hosting", "Software & IT", 14_800, 0.12, 1, False),
    ("Ledgerly Accounting SaaS", "Software & IT", 1_150, 0.0, 1, True),
    ("Pixelcraft Design Tools", "Software & IT", 79, 0.0, 1, True),
    ("SecureVault Backup", "Software & IT", 640, 0.05, 1, False),
    ("Byteforce IT Services", "Software & IT", 6_400, 0.35, 3, False),
    ("Orion Payroll Services", "Payroll", 412_000, 0.06, 2, False),
    ("StateCare Benefits", "Payroll", 58_700, 0.08, 1, False),
    ("Brightline Marketing", "Marketing", 26_000, 0.50, 2, False),
    ("AdReach Media", "Marketing", 9_800, 0.60, 4, False),
    ("Printhouse Express", "Marketing", 1_350, 0.45, 3, False),
    ("SocialSpark Agency", "Marketing", 4_500, 0.0, 1, True),
    ("Skyways Travel Desk", "Travel", 2_100, 0.70, 6, False),
    ("Grand Stay Hotels", "Travel", 780, 0.55, 8, False),
    ("Metro Cab Co", "Travel", 46, 0.45, 20, False),
    ("Corporate Fleet Fuel", "Travel", 1_900, 0.30, 4, False),
    ("Office Depot Plus", "Office Supplies", 310, 0.55, 10, False),
    ("Paperworks Stationery", "Office Supplies", 145, 0.50, 6, False),
    ("CleanSweep Janitorial", "Facilities", 3_600, 0.0, 1, True),
    ("SafeGuard Security", "Facilities", 7_900, 0.0, 1, True),
    ("CoolAir HVAC Repair", "Facilities", 1_250, 0.60, 1, False),
    ("Hartley & Moss LLP", "Legal & Professional", 18_000, 0.55, 1, False),
    ("Crestview Auditors", "Legal & Professional", 36_000, 0.30, 1, False),
    ("Atlas Consulting Group", "Consulting", 45_000, 0.35, 2, False),
    ("Northstar Advisory", "Consulting", 12_500, 0.40, 2, False),
    ("Shield Insurance Co", "Insurance", 23_400, 0.0, 1, True),
    ("Fleetwise Leasing", "Equipment Lease", 8_750, 0.0, 1, True),
    ("Precision Calibration", "Maintenance", 2_700, 0.45, 2, False),
    ("Ironclad Machine Repair", "Maintenance", 9_200, 0.40, 3, False),
    ("Quickship Couriers", "Shipping", 380, 0.55, 15, False),
    ("Oceanic Freight Lines", "Shipping", 128_000, 0.40, 2, False),
    ("Eastgate Training Co", "Training", 3_900, 0.50, 1, False),
    ("Café Crema Catering", "Meals & Entertainment", 620, 0.50, 3, False),
    ("TeleConnect Mobile", "Utilities", 2_480, 0.10, 1, False),
]
CLERKS = ["j.martin", "a.chen", "r.okafor", "s.patel", "l.gomez"]


def office_time(rng, day):
    """A business-hours timestamp on `day` (moved to Monday if weekend)."""
    while day.weekday() >= 5:
        day += timedelta(days=1)
    minute = int(rng.normal(13 * 60, 120))
    minute = min(max(minute, 8 * 60), 18 * 60 + 50)
    return day.replace(hour=minute // 60, minute=minute % 60)


def build():
    rng = np.random.default_rng(SEED)
    random.seed(SEED)
    rows = []
    inv_counter = {}

    def invoice(vid):
        inv_counter[vid] = inv_counter.get(vid, 1000 + vid * 37) + 1
        return f"INV-{vid:03d}-{inv_counter[vid]}"

    def add(vid, ts, amount, gl=None, inv=None, issue=""):
        name, acct, *_ = VENDORS[vid]
        rows.append({
            "posted_at": ts, "vendor_id": f"V{vid:03d}", "vendor_name": name,
            "gl_account": gl or acct, "invoice_no": inv or invoice(vid),
            "amount": round(float(amount), 2), "posted_by": random.choice(CLERKS),
            "planted_issue": issue,
        })

    def normal_amount(vid):
        _, _, med, sd, _, fixed = VENDORS[vid]
        if fixed:
            return med
        amt = med * float(np.exp(rng.normal(0, sd)))
        return amt if amt < 100 else round(amt, 2)

    # --- normal activity -------------------------------------------------
    days = (END - START).days + 1
    for vid, (_, _, med, sd, per_month, fixed) in enumerate(VENDORS):
        if per_month == 1:
            # monthly bill around the same day each month
            pay_day = int(rng.integers(1, 26))
            d = START.replace(day=pay_day)
            while d <= END:
                add(vid, office_time(rng, d + timedelta(days=int(rng.integers(-1, 3)))),
                    normal_amount(vid))
                m = d.month + 1
                d = d.replace(year=d.year + (m > 12), month=(m - 1) % 12 + 1)
        else:
            n = int(rng.poisson(per_month * days / 30.4))
            for _ in range(n):
                d = START + timedelta(days=int(rng.integers(0, days)))
                add(vid, office_time(rng, d), normal_amount(vid))

    # a few genuine late or weekend postings (real life has some noise)
    for _ in range(12):
        vid = int(rng.integers(0, len(VENDORS)))
        d = START + timedelta(days=int(rng.integers(0, days)))
        add(vid, d.replace(hour=int(rng.choice([6, 20, 21])), minute=int(rng.integers(0, 60))),
            normal_amount(vid))

    # --- planted problems (all after 1 Apr, once vendors have history) -------
    def when(month, day, hour=11, minute=20):
        return datetime(2026, month, day, hour, minute)

    V = {name: i for i, (name, *_ ) in enumerate(VENDORS)}

    # 1. amount far above THIS vendor's normal (most are under $10k!)
    add(V["Office Depot Plus"], when(4, 14), 6_840.00, issue="amount_spike")
    add(V["Metro Cab Co"], when(5, 6, 15, 5), 1_275.40, issue="amount_spike")
    add(V["Paperworks Stationery"], when(6, 9), 3_960.55, issue="amount_spike")
    add(V["Grand Stay Hotels"], when(7, 22, 10, 2), 9_412.00, issue="amount_spike")
    add(V["Quickship Couriers"], when(8, 18), 7_385.90, issue="amount_spike")
    add(V["Cloudnest Hosting"], when(9, 3), 96_500.00, issue="amount_spike")
    add(V["Keystone Labels"], when(9, 24), 38_250.75, issue="amount_spike")
    add(V["Granite Packaging Inc"], when(10, 13), 2_950_000.00, issue="amount_spike")

    # 2. same invoice paid twice
    for vname, m, d in [("Bluewater Components", 4, 20), ("Atlas Consulting Group", 6, 2),
                        ("Northwind Steel Supply", 7, 15), ("Byteforce IT Services", 8, 27),
                        ("Hartley & Moss LLP", 10, 6)]:
        vid = V[vname]
        amt = normal_amount(vid)
        inv = invoice(vid)
        add(vid, when(m, d), amt, inv=inv)
        add(vid, when(m, d + 3, 16, 40), amt, inv=inv, issue="duplicate_invoice")

    # 3. same amount, new invoice number, a couple of days later
    for vname, m, d in [("Summit Electrical Parts", 5, 12), ("AdReach Media", 6, 23),
                        ("Ironclad Machine Repair", 8, 4), ("Harbor Freight Logistics", 9, 15),
                        ("Delta Fasteners", 11, 3)]:
        vid = V[vname]
        amt = normal_amount(vid)
        add(vid, when(m, d), amt)
        add(vid, when(m, d + 2, 14, 10), amt, issue="duplicate_amount")

    # 4. burst of payments to one vendor in a few hours
    for vname, m, d in [("Printhouse Express", 7, 8), ("Precision Calibration", 10, 21)]:
        vid = V[vname]
        for k in range(6):
            add(vid, when(m, d, 9 + k, 5 + 7 * k), normal_amount(vid), issue="burst")

    # 5. one payment split to stay under the $10,000 approval limit
    for vname, m, d, parts in [("Byteforce IT Services", 5, 26, [9_850.00, 9_720.00, 9_640.00]),
                               ("Northstar Advisory", 8, 11, [9_900.00, 9_870.00]),
                               ("CoolAir HVAC Repair", 10, 28, [9_480.00, 9_960.00, 9_390.00])]:
        vid = V[vname]
        for k, amt in enumerate(parts):
            add(vid, when(m, d + k // 2, 10 + 3 * k, 12), amt, issue="split_below_limit")

    # 6. brand-new vendor, large first payments
    VENDORS.append(("Apex Global Solutions LLC", "Office Supplies", 0, 0, 0, False))
    VENDORS.append(("Meridian Data Partners", "Consulting", 0, 0, 0, False))
    add(len(VENDORS) - 2, when(6, 30, 18, 55), 48_600.00, issue="new_vendor_large")
    add(len(VENDORS) - 2, when(7, 14), 52_300.00, issue="new_vendor_large")
    add(len(VENDORS) - 1, when(9, 29), 186_000.00, issue="new_vendor_large")

    # 7. vendor booked to an account it never uses
    add(V["Café Crema Catering"], when(5, 19), 640.00, gl="Consulting", issue="unusual_account")
    add(V["Skyways Travel Desk"], when(8, 7), 2_350.00, gl="Cost of Goods Sold",
        issue="unusual_account")
    add(V["Precision Calibration"], when(11, 10), 2_480.00, gl="Legal & Professional",
        issue="unusual_account")

    # 8. exact round amounts from vendors that never bill round numbers
    add(V["Ironclad Machine Repair"], when(6, 17), 25_000.00, issue="round_amount")
    add(V["Brightline Marketing"], when(9, 8), 60_000.00, issue="round_amount")

    # 9. posted at 2-3 am on a Sunday
    add(V["Atlas Consulting Group"], datetime(2026, 7, 26, 2, 41), 51_840.25, issue="off_hours")
    add(V["Bluewater Components"], datetime(2026, 10, 11, 3, 12), 68_215.60, issue="off_hours")

    df = pd.DataFrame(rows).sort_values("posted_at").reset_index(drop=True)
    df.insert(0, "txn_id", [f"T{i:05d}" for i in range(1, len(df) + 1)])
    return df


if __name__ == "__main__":
    os.makedirs("data", exist_ok=True)
    df = build()
    df.to_csv("data/transactions.csv", index=False)
    print(f"{len(df):,} transactions, {df.vendor_id.nunique()} vendors, "
          f"{(df.planted_issue != '').sum()} planted issues -> data/transactions.csv")
    print(f"Amounts range from ${df.amount.min():,.2f} to ${df.amount.max():,.2f}")
