"""Build a single self-contained HTML report from a batch scan."""
from __future__ import annotations

import html
import json
import math
from collections import Counter
from dataclasses import asdict

RULE_LABELS = {
    "amount_outlier": "Amount unusual for this vendor",
    "duplicate_invoice": "Same invoice paid twice",
    "duplicate_amount": "Same amount, new invoice, within days",
    "burst": "Burst of payments to one vendor",
    "split_below_limit": "Split to stay under approval limit",
    "new_vendor_large": "New vendor, large payment",
    "unusual_account": "Booked to an account the vendor never uses",
    "round_amount": "Round amount from a non-round vendor",
    "off_hours": "Posted outside office hours",
}


def _m(x):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "–"
    return f"${x:,.2f}" if x < 100 else f"${x:,.0f}"


def vendor_baselines(detector):
    rows = []
    for vid, v in detector.vendors.items():
        if len(v.logs) < detector.cfg.min_history:
            continue
        b = v.baseline(detector.cfg)
        rows.append({"vid": vid, "n": v.n, **{k: b[k] for k in
                     ("median", "usual_low", "usual_high", "flag_above")}})
    return sorted(rows, key=lambda r: -r["median"])


def build_report(scored, results, detector, source_name, seconds, path):
    cfg = detector.cfg
    names = dict(zip(scored.vendor_id, scored.vendor_name))
    n = len(scored)
    sev = Counter(r["severity"] for r in results)
    flagged = [r for r in results if r["severity"] != "ok"]
    flagged.sort(key=lambda r: (-r["risk_score"], r["posted_at"]))
    rule_counts = Counter(f["rule"] for r in flagged for f in r["flags"])
    start, end = scored.posted_at.min(), scored.posted_at.max()

    # ---- one fixed threshold vs per-vendor baselines ---------------------
    has_truth = "planted_issue" in scored.columns
    fixed = cfg.approval_limit
    over = scored[scored.amount > fixed]
    compare = None
    if has_truth:
        planted = scored[scored.planted_issue != ""]
        normal = scored[scored.planted_issue == ""]
        caught_ids = {r["txn_id"] for r in flagged}
        compare = {
            "fixed_false": int((normal.amount > fixed).sum()),
            "fixed_caught": int((planted.amount > fixed).sum()),
            "fixed_missed": int((planted.amount <= fixed).sum()),
            "planted": len(planted),
            "ours_caught": int(planted.txn_id.isin(caught_ids).sum()),
            "ours_false_mh": int(sum(1 for r in flagged if r["severity"] in ("high", "medium")
                                     and r["txn_id"] in set(normal.txn_id))),
            "ours_false_low": int(sum(1 for r in flagged if r["severity"] == "low"
                                      and r["txn_id"] in set(normal.txn_id))),
        }
        by_issue = []
        for issue, g in planted.groupby("planted_issue"):
            by_issue.append((issue, len(g), int(g.txn_id.isin(caught_ids).sum())))

    bases = vendor_baselines(detector)
    for b in bases:
        b["name"] = names.get(b["vid"], b["vid"])

    # Pick a few vendors that show the point: very different "normal" sizes.
    examples = []
    for want in (2_000_000, 150_000, 9_000, 300, 50):
        best = min(bases, key=lambda b: abs(math.log(b["median"]) - math.log(want)))
        if best not in examples:
            examples.append(best)

    truth = dict(zip(scored.txn_id, scored.planted_issue)) if has_truth else {}
    table = [{
        "id": r["txn_id"], "t": r["posted_at"].replace("T", " "), "v": r["vendor_name"],
        "gl": r["gl_account"], "inv": r["invoice_no"], "amt": r["amount"],
        "score": r["risk_score"], "sev": r["severity"],
        "rules": [f["rule"] for f in r["flags"]], "why": [f["reason"] for f in r["flags"]],
        "truth": truth.get(r["txn_id"], ""),
    } for r in flagged]

    maxc = max(rule_counts.values()) if rule_counts else 1
    rule_rows = "".join(
        f'<div class="bar"><span class="bl">{RULE_LABELS[k]}</span>'
        f'<span class="bt"><i style="width:{100*c/maxc:.0f}%"></i></span><b>{c}</b></div>'
        for k, c in rule_counts.most_common())

    ex_rows = "".join(
        f"<tr><td>{html.escape(b['name'])}</td><td class=r>{_m(b['median'])}</td>"
        f"<td class=r>{_m(b['usual_low'])} – {_m(b['usual_high'])}</td>"
        f"<td class=r><b>{_m(b['flag_above'])}</b></td></tr>" for b in examples)

    base_rows = "".join(
        f"<tr><td>{html.escape(b['name'])}</td><td class=r>{b['n']}</td>"
        f"<td class=r>{_m(b['median'])}</td><td class=r>{_m(b['usual_low'])} – {_m(b['usual_high'])}</td>"
        f"<td class=r>{_m(b['flag_above'])}</td></tr>" for b in bases)

    cmp_html = ""
    if compare:
        cmp_html = f"""
      <div class="cmp">
        <div class="cmpbox bad"><h4>One fixed limit (amount &gt; {_m(fixed)})</h4>
          <p class="big">{compare['fixed_false']}</p><p>normal payments flagged for no reason (every big supplier, every month)</p>
          <p class="big">{compare['fixed_missed']} of {compare['planted']}</p><p>planted problems missed because they were under {_m(fixed)}</p></div>
        <div class="cmpbox good"><h4>Per-vendor baselines + rules (this tool)</h4>
          <p class="big">{compare['ours_false_mh']}</p><p>normal payments flagged medium or high ({compare['ours_false_low']} more as low, mostly genuine late-evening postings)</p>
          <p class="big">{compare['ours_caught']} of {compare['planted']}</p><p>planted problems caught, each with a written reason</p></div>
      </div>"""
        truth_rows = "".join(
            f"<tr><td>{RULE_LABELS.get(i, i)}</td><td class=r>{c} of {t}</td></tr>"
            for i, t, c in by_issue)
        cmp_html += f"""
      <details class="truth"><summary>Detection check on the planted problems (synthetic data only)</summary>
        <table><tr><th>Planted problem</th><th class=r>Caught</th></tr>{truth_rows}</table>
        <p class="muted">The demo file has {compare['planted']} problems planted on purpose so the result can be measured.
        The detector never reads that label. On real data there is no label: the reasons column is what a reviewer reads.</p>
      </details>"""

    settings = asdict(cfg)
    weights = settings.pop("weights")
    settings_rows = "".join(f"<tr><td>{k}</td><td class=r>{v}</td></tr>" for k, v in settings.items())
    weight_rows = "".join(f"<tr><td>{RULE_LABELS[k]}</td><td class=r>{v}</td></tr>" for k, v in weights.items())

    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>P&amp;L transaction anomaly scan</title>
<style>
:root{{--ink:#17202a;--mut:#5d6b78;--line:#e3e7eb;--bg:#f6f7f9;--card:#fff;--hi:#c0392b;--md:#d68910;--lo:#2e86c1;--ok:#1e8449;--acc:#1b4f72}}
*{{box-sizing:border-box}}body{{margin:0;font:14px/1.5 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:var(--ink);background:var(--bg)}}
header{{background:var(--acc);color:#fff;padding:28px 32px}}header h1{{margin:0 0 4px;font-size:22px}}header p{{margin:0;opacity:.85}}
main{{max-width:1180px;margin:0 auto;padding:24px 20px 60px}}
section{{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:20px 22px;margin-bottom:18px}}
h2{{font-size:17px;margin:0 0 4px}}h4{{margin:0 0 8px;font-size:14px}}.muted{{color:var(--mut)}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}}
.kpi{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}}.kpi b{{display:block;font-size:24px}}.kpi span{{color:var(--mut);font-size:12px;text-transform:uppercase;letter-spacing:.04em}}
.kpi.h b{{color:var(--hi)}}.kpi.m b{{color:var(--md)}}.kpi.l b{{color:var(--lo)}}
table{{width:100%;border-collapse:collapse;margin-top:10px}}th,td{{padding:7px 9px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}}th{{font-size:12px;color:var(--mut);font-weight:600;background:#fafbfc}}.r{{text-align:right;white-space:nowrap}}
.cmp{{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:14px}}.cmpbox{{border-radius:8px;padding:14px 16px}}.cmpbox p{{margin:0 0 6px}}.cmpbox .big{{font-size:26px;font-weight:700;margin:6px 0 0}}
.bad{{background:#fdf2f0;border:1px solid #f2c9c2}}.bad .big{{color:var(--hi)}}.good{{background:#eef8f1;border:1px solid #bfe3ca}}.good .big{{color:var(--ok)}}
.bar{{display:grid;grid-template-columns:310px 1fr 40px;gap:10px;align-items:center;margin:6px 0}}.bt{{background:#eef1f4;border-radius:4px;height:12px;overflow:hidden}}.bt i{{display:block;height:100%;background:var(--acc)}}.bar b{{text-align:right}}
.controls{{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:12px 0 4px}}
.controls button,.controls select,.controls input{{font:inherit;padding:6px 11px;border:1px solid var(--line);border-radius:6px;background:#fff;cursor:pointer}}.controls input{{cursor:text;min-width:220px}}
.controls button.on{{background:var(--acc);color:#fff;border-color:var(--acc)}}
.sev{{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;font-weight:600;color:#fff}}.sev.high{{background:var(--hi)}}.sev.medium{{background:var(--md)}}.sev.low{{background:var(--lo)}}
.why{{margin:0;padding-left:16px}}.why li{{margin:2px 0}}.tag{{font-size:11px;color:var(--mut)}}
details summary{{cursor:pointer;font-weight:600;margin-top:12px}}.scroll{{max-height:420px;overflow:auto}}
@media(max-width:760px){{.cmp{{grid-template-columns:1fr}}.bar{{grid-template-columns:1fr 60px 30px}}header{{padding:20px}}}}
</style></head><body>
<header><h1>P&amp;L transaction anomaly scan</h1>
<p>{html.escape(source_name)} · {n:,} transactions · {start:%d %b %Y} to {end:%d %b %Y} · scanned in {seconds:.2f} s</p></header>
<main>
<div class="kpis" style="margin-bottom:18px">
  <div class="kpi"><span>Transactions analysed</span><b>{n:,}</b></div>
  <div class="kpi"><span>Vendors</span><b>{scored.vendor_id.nunique()}</b></div>
  <div class="kpi h"><span>High risk</span><b>{sev['high']}</b></div>
  <div class="kpi m"><span>Medium risk</span><b>{sev['medium']}</b></div>
  <div class="kpi l"><span>Low risk</span><b>{sev['low']}</b></div>
</div>

<section><h2>Each vendor is judged against its own normal</h2>
<p class="muted">Vendors here range from about $50 a payment to over $2 million, so no single amount limit can work.
The tool learns each vendor's normal range from its own past payments (median and spread on a log scale, which ignores the odd extreme payment)
and flags only what is unusual <em>for that vendor</em>.</p>
<table><tr><th>Vendor</th><th class=r>Typical payment</th><th class=r>Usual range</th><th class=r>Flagged above</th></tr>{ex_rows}</table>
{cmp_html}
</section>

<section><h2>What was flagged, by rule</h2><p class="muted">One transaction can trip several rules; its risk score is the sum of the rule points (max 100). High ≥ {cfg.high_at}, medium ≥ {cfg.medium_at}.</p>
{rule_rows}</section>

<section><h2>Flagged transactions ({len(flagged)})</h2>
<div class="controls">
  <button data-sev="all" class="on">All</button><button data-sev="high">High</button><button data-sev="medium">Medium</button><button data-sev="low">Low</button>
  <select id="rule"><option value="">Any rule</option>{''.join(f'<option value="{k}">{v}</option>' for k, v in RULE_LABELS.items() if k in rule_counts)}</select>
  <input id="q" placeholder="Search vendor, invoice, ID…">
  <span class="muted" id="cnt"></span>
</div>
<div class="scroll" style="max-height:none"><table id="t"><thead><tr><th>Risk</th><th>Posted</th><th>Vendor / account</th><th class=r>Amount</th><th>Why it was flagged</th></tr></thead><tbody></tbody></table></div>
</section>

<section><h2>Vendor baselines</h2><p class="muted">Learned from each vendor's own last {cfg.baseline_window} payments. Vendors with fewer than {cfg.min_history} payments are checked against their P&amp;L account instead.</p>
<div class="scroll"><table><tr><th>Vendor</th><th class=r>Payments</th><th class=r>Typical</th><th class=r>Usual range</th><th class=r>Flagged above</th></tr>{base_rows}</table></div>
</section>

<section><h2>Settings used</h2><p class="muted">All rules are plain settings in <code>config.py</code>; change them to match your policies. Nothing is a hidden model.</p>
<details><summary>Rule points</summary><table>{weight_rows}</table></details>
<details><summary>All settings</summary><table>{settings_rows}</table></details>
</section>
<p class="muted" style="text-align:center">Built by Abhinav Ashutosh · rule-based P&amp;L anomaly detector · batch and real-time</p>
</main>
<script>
const ROWS={json.dumps(table)};
const LABEL={json.dumps(RULE_LABELS)};
let sev="all";
const fmt=a=>a<100?"$"+a.toLocaleString(undefined,{{minimumFractionDigits:2,maximumFractionDigits:2}}):"$"+Math.round(a).toLocaleString();
const esc=s=>String(s).replace(/[&<>"]/g,c=>({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}}[c]));
function draw(){{
  const rule=document.getElementById("rule").value,q=document.getElementById("q").value.toLowerCase();
  const rows=ROWS.filter(r=>(sev==="all"||r.sev===sev)&&(!rule||r.rules.includes(rule))&&
    (!q||(r.v+" "+r.inv+" "+r.id+" "+r.gl).toLowerCase().includes(q)));
  document.getElementById("cnt").textContent=rows.length+" shown";
  document.querySelector("#t tbody").innerHTML=rows.map(r=>`<tr>
   <td><span class="sev ${{r.sev}}">${{r.sev}}</span><div class="tag">${{r.score}} pts</div></td>
   <td style="white-space:nowrap">${{esc(r.t)}}<div class="tag">${{esc(r.id)}} · ${{esc(r.inv)}}</div></td>
   <td>${{esc(r.v)}}<div class="tag">${{esc(r.gl)}}</div></td>
   <td class="r"><b>${{fmt(r.amt)}}</b></td>
   <td><ul class="why">${{r.why.map((w,i)=>`<li><b>${{esc(LABEL[r.rules[i]])}}:</b> ${{esc(w)}}</li>`).join("")}}</ul>
   ${{r.truth?`<div class="tag">planted: ${{esc(r.truth)}}</div>`:""}}</td></tr>`).join("");
}}
document.querySelectorAll("[data-sev]").forEach(b=>b.onclick=()=>{{sev=b.dataset.sev;document.querySelectorAll("[data-sev]").forEach(x=>x.classList.toggle("on",x===b));draw();}});
document.getElementById("rule").onchange=draw;document.getElementById("q").oninput=draw;draw();
</script></body></html>"""
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(page)
