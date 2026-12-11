# P&L Transaction Anomaly Detector

A rule-based Python tool that checks **every** business transaction for signs of
fraud or error, in **batch** (a whole CSV) or **real time** (one transaction at a
time, through a function or a FastAPI endpoint). Every flag comes with a
plain-English reason.

**No fixed amount threshold.** Vendors bill very different amounts (a steel
supplier bills millions, a taxi firm bills $50), so each vendor is judged
against **its own** normal range, learned from its own past payments.

![report](docs/report.png)

## What it checks

| Rule | What it catches |
|---|---|
| Amount unusual for this vendor | Payment far outside this vendor's own normal range (robust median/MAD on log amounts, so one odd payment doesn't distort the baseline) |
| New vendor, large payment | A vendor with almost no history receiving a payment larger than 97% of payments in that P&L account |
| Same invoice paid twice | Invoice number already paid to that vendor |
| Same amount, new invoice | Same vendor + same amount within 5 days under a different invoice number |
| Burst of payments | Many payments to one vendor within 24 hours, compared with its usual busiest day |
| Split below approval limit | 2+ payments just under the approval limit to one vendor within 3 days |
| Unusual account | Vendor booked to a P&L account it has never used |
| Round amount | Exact round amount from a vendor that rarely bills round amounts |
| Off-hours | Posted at night or on a weekend |

Each rule adds points; the total (max 100) gives **high / medium / low** risk.
All settings live in [`config.py`](config.py).

## Run it

```bash
pip install -r requirements.txt

python generate_data.py                      # demo data: 1,919 transactions, 48 vendors, $14 to $3.4M
python run_batch.py data/transactions.csv    # batch: every transaction -> output/report.html
python realtime_demo.py                      # real time: score new transactions one by one
uvicorn api:app --port 8000                  # real time over HTTP: POST /score
python -m pytest -q                          # tests
```

Your own data: any CSV with `txn_id, posted_at, vendor_id, gl_account, invoice_no, amount`
(`vendor_name` optional). Load last year as history so every vendor starts with a baseline:

```bash
python run_batch.py this_year.csv --history last_year.csv --approval-limit 25000
```

## Result on the demo data

48 problems were planted in the demo file (the detector never sees the labels).

| | One fixed limit (> $10,000) | This tool |
|---|---|---|
| Planted problems caught | 17 of 48 | **48 of 48** |
| Normal payments flagged | 590 | **2** medium, 13 low |

Batch and real time use the same engine (`Detector.score`), so they always give
the same answer. 1,919 transactions are scanned in under 0.1 s.

## Files

```
config.py          all rule settings
detector.py        the engine: score() for one transaction, score_batch() for a file
run_batch.py       CLI for batch mode, writes CSVs + HTML report + saved baselines
realtime_demo.py   real-time example
api.py             FastAPI service for real-time scoring
report.py          HTML report
generate_data.py   synthetic P&L data with planted problems
```

Built by Abhinav Ashutosh.
