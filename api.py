"""Real-time API: POST each new transaction, get the risk and reasons back.

    pip install fastapi uvicorn
    python run_batch.py data/transactions.csv      # builds output/detector_state.json
    uvicorn api:app --port 8000

    curl -X POST localhost:8000/score -H "Content-Type: application/json" -d '{
      "txn_id": "RT-9", "posted_at": "2026-12-01T10:16", "vendor_id": "V026",
      "vendor_name": "Metro Cab Co", "gl_account": "Travel",
      "invoice_no": "MC-1", "amount": 9000}'
"""
import os
import threading

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from detector import Detector

STATE = os.environ.get("DETECTOR_STATE", "output/detector_state.json")
app = FastAPI(title="P&L anomaly detector", version="1.0")
det = Detector.load(STATE) if os.path.exists(STATE) else Detector()
lock = threading.Lock()          # one transaction at a time keeps state consistent


class Transaction(BaseModel):
    txn_id: str
    posted_at: str               # ISO time, e.g. 2026-12-01T10:16
    vendor_id: str
    vendor_name: str | None = None
    gl_account: str
    invoice_no: str
    amount: float


@app.get("/health")
def health():
    return {"ok": True, "vendors_known": len(det.vendors)}


@app.post("/score")
def score(txn: Transaction):
    with lock:
        if txn.txn_id in det.seen_ids:
            raise HTTPException(409, f"{txn.txn_id} was already scored")
        try:
            return det.score(txn.model_dump())
        except ValueError as e:
            raise HTTPException(422, str(e))


@app.post("/save")
def save():
    with lock:
        det.save(STATE)
    return {"saved": STATE}
