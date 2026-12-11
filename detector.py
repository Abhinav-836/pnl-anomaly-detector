"""Rule-based anomaly / fraud detector for P&L transactions.

One engine does both jobs:
  * real-time: Detector.score(txn) checks one new transaction against
    everything seen so far, then learns from it.
  * batch: Detector.score_batch(df) replays a whole file through the same
    engine in time order, so batch and real-time always agree.

Amounts are never compared with one fixed number. Every vendor gets its own
baseline (median and spread of its own past payments, on a log scale, which is
robust to the occasional huge or tiny payment). A $2,000,000 payment to a
vendor that always bills millions is normal; a $9,000 payment to a vendor that
always bills ~$300 is not.
"""
from __future__ import annotations

import json
import math
from bisect import insort
from collections import Counter, deque
from dataclasses import asdict
from datetime import datetime, timedelta
from statistics import median

from config import Config

REQUIRED = ("txn_id", "posted_at", "vendor_id", "gl_account", "invoice_no", "amount")


def _money(x: float) -> str:
    return f"${x:,.2f}" if x < 100 else f"${x:,.0f}"


def _ts(value) -> datetime:
    if isinstance(value, datetime):
        return value
    if hasattr(value, "to_pydatetime"):          # pandas Timestamp
        return value.to_pydatetime()
    return datetime.fromisoformat(str(value))


class _Vendor:
    """Everything the detector remembers about one vendor."""

    def __init__(self, window: int):
        self.logs: deque = deque(maxlen=window)     # log(amount) of recent payments
        self.n = 0
        self.round_n = 0
        self.accounts: Counter = Counter()
        self.invoices: dict = {}                   # invoice_no -> first txn_id
        self.recent: deque = deque()               # (ts, amount, invoice, txn_id), last few days
        self.day_counts: Counter = Counter()       # date -> number of payments
        self.just_below: deque = deque()           # (ts, txn_id)

    # -- baseline ------------------------------------------------------------
    def baseline(self, cfg: Config):
        logs = list(self.logs)
        med = median(logs)
        mad = median(abs(v - med) for v in logs)
        # With few payments the MAD tends to under-estimate the true spread,
        # so widen it a little for young vendors (factor -> 1 as history grows).
        spread = max(1.4826 * mad, cfg.min_log_spread) * (1 + 3 / len(logs))
        s = sorted(logs)
        p10 = s[int(0.10 * (len(s) - 1))]
        p90 = s[int(0.90 * (len(s) - 1))]
        return {
            "median": math.exp(med),
            "usual_low": math.exp(p10),
            "usual_high": math.exp(p90),
            "flag_above": math.exp(med + cfg.robust_z_high * spread),
            "flag_below": math.exp(med - cfg.robust_z_high * spread),
            "log_median": med,
            "log_spread": spread,
            "history": len(logs),
        }

    def busiest_normal_day(self) -> int:
        counts = sorted(self.day_counts.values())
        if not counts:
            return 1
        return counts[int(0.90 * (len(counts) - 1))]

    # -- state as JSON --------------------------------------------------------
    def to_dict(self):
        return {
            "logs": list(self.logs), "n": self.n, "round_n": self.round_n,
            "accounts": dict(self.accounts), "invoices": self.invoices,
            "recent": [(t.isoformat(), a, i, x) for t, a, i, x in self.recent],
            "day_counts": {d: c for d, c in self.day_counts.items()},
            "just_below": [(t.isoformat(), x) for t, x in self.just_below],
        }

    @classmethod
    def from_dict(cls, d, window):
        v = cls(window)
        v.logs.extend(d["logs"])
        v.n, v.round_n = d["n"], d["round_n"]
        v.accounts = Counter(d["accounts"])
        v.invoices = dict(d["invoices"])
        v.recent = deque((datetime.fromisoformat(t), a, i, x) for t, a, i, x in d["recent"])
        v.day_counts = Counter(d["day_counts"])
        v.just_below = deque((datetime.fromisoformat(t), x) for t, x in d["just_below"])
        return v


class Detector:
    def __init__(self, cfg: Config | None = None):
        self.cfg = cfg or Config()
        self.vendors: dict[str, _Vendor] = {}
        self.account_amounts: dict[str, list] = {}   # sorted amounts per P&L account
        self.seen_ids: set = set()
        self.first_ts: datetime | None = None

    # ======================================================================
    # Real-time: score one transaction
    # ======================================================================
    def score(self, txn: dict, learn: bool = True) -> dict:
        missing = [k for k in REQUIRED if txn.get(k) in (None, "")]
        if missing:
            raise ValueError(f"transaction is missing: {', '.join(missing)}")

        cfg = self.cfg
        ts = _ts(txn["posted_at"])
        amount = round(float(txn["amount"]), 2)
        vid = str(txn["vendor_id"])
        vname = txn.get("vendor_name") or vid
        gl = str(txn["gl_account"])
        inv = str(txn["invoice_no"])
        tid = str(txn["txn_id"])
        v = self.vendors.get(vid)
        flags = []
        base = None

        def flag(rule, reason, related=None, weight=None):
            flags.append({"rule": rule, "reason": reason,
                          "related": related or [],
                          "points": weight if weight is not None else cfg.weights[rule]})

        if amount <= 0:
            # Credits / reversals are out of scope for the amount rules.
            pass

        # Drop memory older than the longest look-back we need.
        if v is not None:
            keep = timedelta(days=max(cfg.duplicate_amount_days, cfg.split_window_days, 2))
            while v.recent and ts - v.recent[0][0] > keep:
                v.recent.popleft()
            while v.just_below and ts - v.just_below[0][0] > timedelta(days=cfg.split_window_days):
                v.just_below.popleft()

        established = v is not None and len(v.logs) >= cfg.min_history

        # 1. Amount vs this vendor's own normal --------------------------------
        if established and amount > 0:
            base = v.baseline(cfg)
            z = (math.log(amount) - base["log_median"]) / base["log_spread"]
            if z > cfg.robust_z_high:
                ratio = amount / base["median"]
                flag("amount_outlier",
                     f"{_money(amount)} is {ratio:,.1f}x {vname}'s usual payment "
                     f"(median {_money(base['median'])}, normally "
                     f"{_money(base['usual_low'])} to {_money(base['usual_high'])}, "
                     f"based on its last {base['history']} payments).",
                     # the further from normal, the more points
                     weight=cfg.weights["amount_outlier"] + (15 if z > 2 * cfg.robust_z_high else 0))
            elif z < -cfg.robust_z_low:
                flag("amount_outlier",
                     f"{_money(amount)} is far below {vname}'s usual payment "
                     f"(median {_money(base['median'])}). Check it is not a test or "
                     f"a mis-keyed amount.", weight=15)

        # 2. New vendor: no baseline yet, so compare with the P&L account --------
        if self.first_ts is None:
            self.first_ts = ts
        warm = (ts - self.first_ts).days >= cfg.warmup_days
        seen = 0 if v is None else v.n
        if warm and seen < cfg.new_vendor_max_seen and amount > 0:
            acct = self.account_amounts.get(gl, [])
            if len(acct) >= 30:
                cut = acct[int(cfg.new_vendor_account_pct * (len(acct) - 1))]
                if amount > cut:
                    flag("new_vendor_large",
                         f"{vname} is new ("
                         + ("no earlier payments" if seen == 0 else
                            f"only {seen} earlier payment{'s' if seen != 1 else ''}")
                         + ") "
                         f"and {_money(amount)} is above {int(cfg.new_vendor_account_pct*100)}% "
                         f"of all '{gl}' payments (cut-off {_money(cut)}).")

        if v is not None:
            # 3. Same invoice number again -------------------------------------
            if inv in v.invoices:
                flag("duplicate_invoice",
                     f"Invoice {inv} from {vname} was already paid in {v.invoices[inv]}.",
                     related=[v.invoices[inv]])
            else:
                # 4. Same amount, different invoice, within a few days ---------
                dupes = [x for t, a, i, x in v.recent
                         if abs(a - amount) < 0.005 and i != inv
                         and ts - t <= timedelta(days=cfg.duplicate_amount_days)]
                if dupes:
                    flag("duplicate_amount",
                         f"Same amount ({_money(amount)}) paid to {vname} within "
                         f"{cfg.duplicate_amount_days} days under a different invoice "
                         f"({', '.join(dupes)}).", related=dupes)

            # 5. Burst of payments to one vendor -----------------------------
            window = timedelta(hours=cfg.burst_window_hours)
            in_window = [x for t, _, _, x in v.recent if ts - t <= window]
            count = len(in_window) + 1
            normal_day = v.busiest_normal_day()
            need = max(cfg.burst_min_count, math.ceil(cfg.burst_vs_normal * normal_day))
            if established and count >= need:
                flag("burst",
                     f"{count} payments to {vname} in {cfg.burst_window_hours} hours; "
                     f"its busiest normal day has {normal_day}.", related=in_window)

            # 6. Account this vendor has never been booked to ----------------
            if established and gl not in v.accounts:
                usual = ", ".join(a for a, _ in v.accounts.most_common(2))
                flag("unusual_account",
                     f"{vname} is normally booked to {usual}; never to '{gl}' before.")

        # 7. Round amount from a vendor that does not bill round amounts -------
        if amount >= cfg.round_min_amount and amount % cfg.round_unit == 0:
            share = (v.round_n / v.n) if v and v.n else 0.0
            if share <= cfg.round_vendor_max_share:
                flag("round_amount",
                     f"Exact round amount {_money(amount)}; only {share:.0%} of "
                     f"{vname}'s past payments were round.")

        # 8. Just under the approval limit, more than once -> split payment ---
        low = cfg.approval_limit * (1 - cfg.just_below_pct)
        if low <= amount < cfg.approval_limit:
            earlier = [x for _, x in v.just_below] if v else []
            if earlier:
                flag("split_below_limit",
                     f"{len(earlier) + 1} payments to {vname} just under the "
                     f"{_money(cfg.approval_limit)} approval limit within "
                     f"{cfg.split_window_days} days ({', '.join(earlier + [tid])}). "
                     f"Looks like one payment split to avoid approval.", related=earlier)

        # 9. Posted outside office hours --------------------------------------
        weekend = ts.weekday() >= 5
        night = ts.hour < cfg.office_start_hour or ts.hour >= cfg.office_end_hour
        if weekend or night:
            when = ts.strftime("%A %H:%M")
            flag("off_hours", f"Posted {when}, outside normal office hours.")

        score = min(100, sum(f["points"] for f in flags))
        severity = ("high" if score >= cfg.high_at else
                    "medium" if score >= cfg.medium_at else
                    "low" if score > 0 else "ok")

        result = {
            "txn_id": tid, "posted_at": ts.isoformat(timespec="minutes"),
            "vendor_id": vid, "vendor_name": vname, "gl_account": gl,
            "invoice_no": inv, "amount": amount,
            "risk_score": score, "severity": severity, "flags": flags,
            "vendor_baseline": None if base is None else {
                "median": round(base["median"], 2),
                "usual_low": round(base["usual_low"], 2),
                "usual_high": round(base["usual_high"], 2),
                "flag_above": round(base["flag_above"], 2),
                "history": base["history"],
            },
        }
        if learn:
            self._learn(txn, ts, amount, vid, gl, inv, tid)
        return result

    def _learn(self, txn, ts, amount, vid, gl, inv, tid):
        cfg = self.cfg
        v = self.vendors.setdefault(vid, _Vendor(cfg.baseline_window))
        if amount > 0:
            v.logs.append(math.log(amount))
            insort(self.account_amounts.setdefault(gl, []), amount)
        v.n += 1
        if amount >= cfg.round_min_amount and amount % cfg.round_unit == 0:
            v.round_n += 1
        v.accounts[gl] += 1
        v.invoices.setdefault(inv, tid)
        v.recent.append((ts, amount, inv, tid))
        v.day_counts[ts.date().isoformat()] += 1
        if cfg.approval_limit * (1 - cfg.just_below_pct) <= amount < cfg.approval_limit:
            v.just_below.append((ts, tid))
        self.seen_ids.add(tid)

    def learn(self, df):
        """Load past transactions as history (no scoring). Use this to seed the
        real-time service with last year's data so every vendor has a baseline."""
        import pandas as pd
        df = df.copy()
        df["posted_at"] = pd.to_datetime(df["posted_at"])
        for r in df.sort_values("posted_at", kind="stable").to_dict("records"):
            ts = _ts(r["posted_at"])
            if self.first_ts is None:
                self.first_ts = ts
            self._learn(r, ts, round(float(r["amount"]), 2), str(r["vendor_id"]),
                        str(r["gl_account"]), str(r["invoice_no"]), str(r["txn_id"]))
        return self

    # ======================================================================
    # Batch: every transaction in a file, same engine, in time order
    # ======================================================================
    def score_batch(self, df):
        """df: pandas DataFrame with the REQUIRED columns. Returns a DataFrame
        with one row per transaction: risk_score, severity, rules, reasons."""
        import pandas as pd

        df = df.copy()
        df["posted_at"] = pd.to_datetime(df["posted_at"])
        df = df.sort_values("posted_at", kind="stable")
        results = [self.score(r) for r in df.to_dict("records")]

        # In batch we can see the whole pattern, so the earlier members of a
        # split payment or burst get marked too (real time can only flag the
        # transaction that completes the pattern).
        by_id = {r["txn_id"]: r for r in results}
        for r in results:
            for f in r["flags"]:
                if f["rule"] in ("split_below_limit", "burst"):
                    for rid in f["related"]:
                        other = by_id.get(rid)
                        if other and not any(g["rule"] == f["rule"] for g in other["flags"]):
                            other["flags"].append({
                                "rule": f["rule"], "points": f["points"], "related": [r["txn_id"]],
                                "reason": f"Part of the pattern flagged on {r['txn_id']}: {f['reason']}"})
        cfg = self.cfg
        for r in results:
            s = min(100, sum(f["points"] for f in r["flags"]))
            r["risk_score"] = s
            r["severity"] = ("high" if s >= cfg.high_at else "medium" if s >= cfg.medium_at
                             else "low" if s > 0 else "ok")

        out = pd.DataFrame([{
            "txn_id": r["txn_id"], "risk_score": r["risk_score"], "severity": r["severity"],
            "rules": ";".join(f["rule"] for f in r["flags"]),
            "reasons": " | ".join(f["reason"] for f in r["flags"]),
            "vendor_median": (r["vendor_baseline"] or {}).get("median"),
        } for r in results])
        return df.merge(out, on="txn_id", how="left"), results

    # ======================================================================
    # Save / load state so the real-time service survives restarts
    # ======================================================================
    def save(self, path):
        state = {
            "config": asdict(self.cfg),
            "vendors": {k: v.to_dict() for k, v in self.vendors.items()},
            "account_amounts": self.account_amounts,
            "seen_ids": sorted(self.seen_ids),
            "first_ts": self.first_ts.isoformat() if self.first_ts else None,
        }
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(state, fh)

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as fh:
            state = json.load(fh)
        d = cls(Config(**state["config"]))
        d.vendors = {k: _Vendor.from_dict(v, d.cfg.baseline_window)
                     for k, v in state["vendors"].items()}
        d.account_amounts = state["account_amounts"]
        d.seen_ids = set(state["seen_ids"])
        d.first_ts = datetime.fromisoformat(state["first_ts"]) if state["first_ts"] else None
        return d
