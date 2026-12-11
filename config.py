"""All rule settings in one place.

Every number here is a setting, not a hard-coded truth. Change them to match
the business's own policies (approval limit, office hours, how strict to be).
None of them is a fixed amount threshold: amounts are always judged against
each vendor's own history.
"""
from dataclasses import dataclass


@dataclass
class Config:
    # --- Per-vendor amount baseline ---------------------------------------
    # How many past payments a vendor needs before we trust its own baseline.
    min_history: int = 8
    # Only the most recent N payments form the baseline, so it follows real
    # price changes (a vendor that raises prices slowly is not flagged forever).
    baseline_window: int = 60
    # Robust z-score cut-off (median + MAD on log amount). 3.5 is the textbook
    # Iglewicz-Hoaglin cut-off; 4.0 is a little stricter, so fewer false alarms.
    robust_z_high: float = 4.0
    # Unusually SMALL payments are lower risk, so the bar is higher.
    robust_z_low: float = 5.0
    # Never treat a vendor's spread as tighter than this (log scale). Stops a
    # vendor that always bills the exact same amount from flagging a 2% change.
    min_log_spread: float = 0.10

    # --- New vendors (not enough history yet) -----------------------------
    # A new vendor's payment is compared with all payments in the same
    # P&L account; above this percentile of that account it is flagged.
    new_vendor_account_pct: float = 0.97
    # "New" means fewer than this many earlier payments.
    new_vendor_max_seen: int = 3
    # When the detector starts with no history at all, every vendor is "new".
    # The new-vendor rule waits this many days. (In production, load last
    # year's transactions first with Detector.learn() and this never matters.)
    warmup_days: int = 60

    # --- Duplicates ---------------------------------------------------------
    duplicate_amount_days: int = 5   # same vendor + same amount within N days

    # --- Bursts -------------------------------------------------------------
    burst_window_hours: int = 24
    burst_min_count: int = 4         # never flag fewer than this in the window
    burst_vs_normal: float = 3.0     # ... and at least 3x the vendor's usual busiest day

    # --- Round amounts ------------------------------------------------------
    round_unit: float = 1000.0
    round_min_amount: float = 1000.0
    # Flag only if this vendor normally bills round amounts less often than this.
    round_vendor_max_share: float = 0.15

    # --- Approval limit (company policy, not a fraud threshold) ------------
    approval_limit: float = 10_000.0
    just_below_pct: float = 0.08     # within 8% under the limit
    split_window_days: int = 3       # 2+ just-below payments to one vendor in N days

    # --- Timing -------------------------------------------------------------
    office_start_hour: int = 7
    office_end_hour: int = 20        # posting at 20:00 or later is off-hours

    # --- Scoring ------------------------------------------------------------
    # Points per rule; a transaction's risk score is the sum (capped at 100).
    weights: dict = None
    high_at: int = 60
    medium_at: int = 30

    def __post_init__(self):
        if self.weights is None:
            self.weights = {
                "amount_outlier": 55,
                "duplicate_invoice": 80,
                "duplicate_amount": 45,
                "burst": 40,
                "split_below_limit": 60,
                "new_vendor_large": 45,
                "unusual_account": 35,
                "round_amount": 20,
                "off_hours": 15,
            }
