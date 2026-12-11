"""Build docs/index.html from the run outputs. Rerun after any stage: python scripts/build_demo.py"""

from __future__ import annotations

import html
import json
import sys
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"
REPO = "day-one-outbound-kit"


def clean(x):
    """No em or en dashes in visible text (page standard)."""
    if isinstance(x, str):
        x = re.sub(r"\s*—\s*", ", ", x)
        x = x.replace("–", "-")
        return x
    if isinstance(x, list):
        return [clean(v) for v in x]
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    return x


def load(p):
    return json.loads(Path(p).read_text())


def signal_text(r):
    out = []
    for m in r["hiring"]["matched"][:3]:
        out.append(f"Job post: {m['title']} ({m['posted']})")
    for d in r["form_d"][:1]:
        out.append(f"SEC Form D filed {d['filed']}")
    return out


def customer_block(c):
    base = RUNS / c["slug"]
    icp, funnel = load(base / "icp.json"), load(base / "funnel.json")
    tiers, sig, ob = load(base / "tiers.json"), load(base / "signals.json"), load(base / "outbound.json")
    site = load(ROOT / "data" / "customers" / c["slug"] / "site.json")
    rows = {r["slug"]: r for r in sig}
    counts = {t: sum(1 for x in tiers if x["tier"] == t) for t in ("A", "B", "C", "X", "held")}
    queue = []
    for op in ob["openers"]:
        r = rows[op["slug"]]
        queue.append({"name": (r["name"].title() if r["name"].isupper() and len(r["name"]) > 3 else r["name"]), "site": r.get("website"), "votes": r["votes"], "one": r.get("one_liner"),
                      "signals": signal_text(r), "line": op["line"], "fact": op["fact_used"],
                      "checks": op["problems"]})
    return clean({
        "slug": c["slug"], "name": c["name"], "why": c["why"],
        "product": icp["product_in_one_line"], "icp": icp["icp_plain"], "buyers": icp["buyer_titles"],
        "signal_roles": icp["signal_roles"], "questions": icp["kickoff_questions"], "assumptions": icp["assumptions"],
        "pages": site["pages"], "site_chars": len(site["text"]),
        "funnel": funnel, "counts": counts, "held": sum(x["held"] for x in tiers),
        "unanimous": sum(x["unanimous"] for x in tiers),
        "ab": sum(1 for r in sig if not r["held"]), "board": sum(1 for r in sig if r["board_confirmed_by"]),
        "live": sum(1 for r in sig if r["live_signal"] and not r["held"]),
        "split": counts["held"], "held_unsure": sum(1 for x in tiers if x["held"]) - counts["held"],
        "hiring": sum(1 for r in sig if r["hiring"]["matched"]), "funding": sum(1 for r in sig if r["form_d"]),
        "queue": queue, "plays": ob["plays"], "checklist": ob["launch_checklist"],
    })


def main():
    customers = load(ROOT / "config" / "customers.json")
    data = [customer_block(c) for c in customers]
    raw = load(ROOT / "data" / "signals_raw.json")
    b = raw["boards"]
    costs = [json.loads(l) for l in (ROOT / "results" / "cost_log.jsonl").read_text().splitlines()]
    final = {}
    for c in costs:  # last run of each stage is the one shown
        final[c["stage"]] = c["usd"]
    totals = {
        "scored": sum(d["funnel"]["pool_scored"] for d in data),
        "unanimous": sum(d["unanimous"] for d in data), "held": sum(d["held"] for d in data),
        "ab": sum(d["ab"] for d in data), "live": sum(d["live"] for d in data),
        "unique_ab": len(b), "board_linked": sum(1 for v in b.values() if v["confirmed_by"]),
        "board_guessed_unconfirmed": sum(1 for v in b.values() if v["board"] and not v["confirmed_by"]),
        "form_d": sum(1 for v in raw["form_d"].values() if v),
        "form_d_loose": sum(1 for v in raw["form_d_diag"].values() if v.get("possible_only")),
        "split": sum(d["split"] for d in data), "held_unsure": sum(d["held_unsure"] for d in data),
        "shared": sum(1 for n in __import__("collections").Counter(q["name"] for d in data for q in d["queue"]).values() if n > 1),
        "questions": sum(len(d["questions"]) for d in data),
        "openers": sum(len(d["queue"]) for d in data),
        "flagged": sum(1 for d in data for q in d["queue"] if q["checks"]),
        "usd_final": round(sum(final.values()), 2), "usd_all": round(sum(c["usd"] for c in costs), 2),
        "checked_at": raw["checked_at"][:10],
    }
    extra = load(ROOT / "results" / "first_draft_audit.json")
    page = TEMPLATE
    css = (ROOT / "scripts" / "_base.css").read_text()
    page = page.replace("/*BASE*/", css)
    for k, v in totals.items():
        page = page.replace("{{" + k + "}}", f"{v:,}" if isinstance(v, int) else str(v))
    for k, v in extra.items():
        page = page.replace("{{audit." + k + "}}", str(v))
    page = page.replace("{{split_text}}", "One account had no majority" if totals["split"] == 1 else f"{totals['split']} accounts had no majority")
    page = page.replace("{{pct_live}}", f"{100 * totals['live'] / totals['ab']:.1f}")
    page = page.replace("{{pct_unan}}", f"{100 * totals['unanimous'] / totals['scored']:.0f}")
    page = page.replace("{{per_customer}}", f"{totals['usd_final'] / len(data):.2f}")
    assert "{{" not in page, re.findall(r"\{\{[^}]+\}\}", page)
    page = page.replace("__DATA__", json.dumps({"customers": data, "totals": totals, "audit": extra}).replace("</", "<\\/"))
    out = ROOT / "docs" / "index.html"
    out.parent.mkdir(exist_ok=True)
    sys.path.insert(0, str(ROOT / "scripts"))
    from demo_chrome import chrome
    out.write_text(chrome(page, REPO))
    (ROOT / "docs" / ".nojekyll").write_text("")
    print("wrote", out, len(page))


TEMPLATE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Day-one outbound kit</title>
<meta name="description" content="Five real startups onboarded from their websites: ICP, a tiered target list from a public directory, live hiring and funding signals, and held outbound. {{live}} of {{ab}} fit accounts carried a live public signal.">
<style>
/*BASE*/
/* ---- page-specific ---- */
.work{margin:32px 0 0;border:1px solid var(--rule);border-radius:16px;background:#f7f7f5;overflow:hidden}
.wtop{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px 20px;padding:16px 20px;border-bottom:1px solid var(--rule)}
.wtop .seg{margin:0}
.wtop p{margin:0;color:var(--ink-2);font-size:14px}
.panes{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr)}
.pane{padding:20px 22px;min-width:0}
.pane+.pane{border-left:1px solid var(--rule);background:var(--paper)}
.pane h3{margin:0 0 8px;font:300 21px/1.2 var(--serif)}
.pane h4{margin:18px 0 6px;font:500 13px/1.3 var(--sans)}
.pane p{margin:0 0 8px;font-size:14.5px}
.pane .src{font:400 12px/1.4 var(--mono);color:var(--ink-2);word-break:break-all}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.qs{margin:0;padding-left:18px;font-size:14px}
.qs li{margin:0 0 8px}
.qs li span{display:block;color:var(--ink-2);font-size:13px;margin-top:2px}
.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:0 0 14px}
.stat{border:1px solid var(--rule);border-radius:12px;padding:10px 12px;background:#f7f7f5}
.stat b{display:block;font:300 28px/1 var(--serif);font-variant-numeric:tabular-nums}
.stat span{display:block;font-size:12.5px;color:var(--ink-2);margin-top:4px;line-height:1.3}
.q{border:1px solid var(--rule);border-radius:12px;padding:12px 14px;margin:0 0 10px}
.qh{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:4px 10px}
.qh b{font:500 15px/1.3 var(--sans)}
.votes{font:400 12px/1 var(--mono);color:var(--ink-2)}
.q .one{font-size:13px;color:var(--ink-2);margin:3px 0 8px}
.q .line{font:400 16px/1.45 var(--serif);margin:8px 0 6px}
.q .meta{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.held{font:500 11.5px/1 var(--mono);letter-spacing:.04em;padding:5px 9px;border-radius:999px;border:1.5px dashed var(--ink);color:var(--ink)}
.sig{font:400 12px/1.2 var(--mono);padding:4px 8px;border-radius:999px;background:var(--green-wash);color:var(--green-deep)}
.nosig{font:400 12px/1.2 var(--mono);padding:4px 8px;border-radius:999px;border:1px solid var(--rule);color:var(--ink-2)}
.ok{font:400 12px/1.2 var(--mono);color:var(--green)}
.bad{font:400 12px/1.2 var(--mono);color:var(--ink);font-weight:600}
.queue{max-height:880px;overflow:auto;padding-right:4px}
.funnel{width:100%;height:auto;display:block}
.funnel text{font-family:var(--sans);font-size:13px;fill:var(--ink);font-variant-numeric:tabular-nums}
.funnel .lab{fill:var(--ink-2)}
.t{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
.t th,.t td{text-align:left;padding:9px 10px;border-bottom:1px solid var(--rule-soft);vertical-align:top}
.t th{font:500 12.5px/1.3 var(--sans);color:var(--ink-2)}
.t td.r,.t th.r{text-align:right}
.scroll{overflow-x:auto}
.finds{margin:0;padding:0;list-style:none;display:grid;gap:12px}
.finds li{border:1px solid var(--rule);border-radius:14px;padding:14px 16px;background:#f7f7f5}
.finds b{display:block;font:300 20px/1.25 var(--serif);margin-bottom:4px}
.finds span{font-size:14.5px;color:var(--ink-2)}
details{border:1px solid var(--rule);border-radius:12px;padding:10px 14px;margin:0 0 10px;background:var(--paper)}
details summary{cursor:pointer;font-weight:500}
details .step{border-top:1px solid var(--rule-soft);padding:10px 0 4px;font-size:14px}
details .step .n{color:var(--ink-2)}
.step pre{white-space:pre-wrap;font:400 14px/1.5 var(--sans);margin:6px 0 0}
.steps{margin:0;padding-left:20px}
.steps li{margin:0 0 8px}
@media (max-width:1000px){.panes{grid-template-columns:minmax(0,1fr)}.pane+.pane{border-left:0;border-top:1px solid var(--rule)}}
@media (max-width:640px){.stats{grid-template-columns:repeat(2,minmax(0,1fr))}.wtop{padding:14px}.pane{padding:16px}}
</style></head><body><main>

<div class="head">
<h1>Day-one outbound kit</h1>
<p class="lead">Give it the website of a startup that just signed. It drafts the ICP, builds and tiers a target list from a public startup directory, checks each fit account for a live hiring or funding signal, and drafts the first outbound. Nothing goes out: every draft waits for a strategist and the customer to approve it on the kickoff call.</p>
</div>

<section class="work" aria-labelledby="work-h">
  <div class="wtop">
    <div class="seg" role="radiogroup" aria-label="New customer" id="pick"></div>
    <p id="work-h">Five real startups, onboarded from their public websites on {{checked_at}}</p>
  </div>
  <div class="panes">
    <div class="pane" id="left"></div>
    <div class="pane" id="right"></div>
  </div>
</section>

<div class="layout">
<div class="content">
  <h2 id="funnel">From 6,414 startups to the week-one list</h2>
  <p class="note" id="funnel-note"></p>
  <svg class="funnel" id="funnel-svg" viewBox="0 0 720 330" role="img" aria-label="Funnel"></svg>

  <h2 id="found">What five onboardings showed</h2>
  <ul class="finds">
    <li><b>Only {{live}} of {{ab}} fit accounts ({{pct_live}}%) had a live public signal.</b><span>Fit accounts here are A or B tiers that no run was unsure about. Of {{unique_ab}} distinct A or B accounts, {{board_linked}} had a job board confirmed as their own, and {{form_d}} had a Form D filed under their exact name in the last 180 days. {{form_d_loose}} more matched only once words like Labs or Technologies were dropped, which a one-word name like Twenty matches by accident, so they were set aside. Most of week one has to run on fit alone, so every setup gets a fallback play, and the kickoff call should set that expectation up front.</span></li>
    <li><b>{{audit.bad}} of {{audit.total}} job-post openers in the first draft rested on a job board guessed from the company's name.</b><span>Names like Tinfoil or Distro belong to more than one company, and a startup's site can link to its investor's portfolio jobs board. A board now counts only when the company's site links to a board under its own name, or the postings name the company's domain. {{board_guessed_unconfirmed}} boards were set aside.</span></li>
    <li><b>Three independent tiering runs agreed on {{unanimous}} of {{scored}} accounts ({{pct_unan}}%).</b><span>{{split_text}} and {{held_unsure}} more drew an unsure vote. All {{held}} wait for the strategist and stay out of the signal counts above.</span></li>
    <li><b>{{shared}} accounts made the week-one list for more than one customer.</b><span>Startups that sell to startups chase the same buyers. If two customers of one platform launch in the same week, the same founder can get both pitches, so a strategist should stagger or split shared accounts.</span></li>
    <li><b>One customer's website and directory entry described different products.</b><span>Minro's directory profile sells churn insight to startups; its current site talks about memory for robots. The kit built the ICP from the directory entry, said so, and made "which product are you selling today?" the first kickoff question, because the whole list changes with the answer.</span></li>
    <li><b>{{questions}} kickoff questions were ready before the first call.</b><span>About nine per customer: deal size, existing customers to exclude, who sends, and claims the copy depends on (for example whether a "free" offer really is free). The website could not answer them, so they go to the customer.</span></li>
  </ul>

  <h2 id="all">All five customers</h2>
  <div class="scroll"><table class="t"><thead><tr><th>Customer</th><th class="r">Pool scored</th><th class="r">A</th><th class="r">B</th><th class="r">Held</th><th class="r">Live signal</th><th class="r">Kickoff questions</th></tr></thead><tbody id="all-rows"></tbody></table></div>

  <h2 id="plays">First plays, held for review</h2>
  <p class="note" id="plays-note"></p>
  <div id="plays-list"></div>

  <h2 id="how">How it works</h2>
  <ol class="steps">
    <li><b>ICP.</b> Claude reads the customer's site and directory entry and writes the ICP as filters over the directory's own vocabulary, plus signal roles, kickoff questions and the assumptions it made.</li>
    <li><b>Target list.</b> Code applies the filters to 6,414 startups (no model call) and keeps the 300 best matches.</li>
    <li><b>Tiers.</b> Claude tiers every account A, B, C or not a fit, three separate times through the Batches API with the ICP cached. Majority wins; a split or an unsure vote holds the account.</li>
    <li><b>Signals.</b> Code checks each A or B account's own job board (Ashby, Greenhouse, Lever) for matching roles posted in the last 30 days, and SEC EDGAR for a Form D filed in the last 180 days.</li>
    <li><b>Outbound.</b> Claude drafts the plays and one opener per top account. Code checks that every opener rests on a fact it was given, uses only that fact's date, adds no number the facts lack, and names no other account on the list. All of it is held for sign-off.</li>
  </ol>
  <p class="note">Model: claude-opus-5-5. Model spend was ${{usd_all}} for all five customers, including the outbound drafts that later checks replaced. The runs shown cost ${{usd_final}} (about ${{per_customer}} per customer).</p>
</div>

<aside class="side" aria-label="About this build">
  <nav aria-label="On this page"><a href="#work-h">The kit</a><a href="#funnel">Funnel</a><a href="#found">What it showed</a><a href="#all">All five</a><a href="#plays">First plays</a><a href="#how">How it works</a></nav>
  <div><h3>Data</h3><p>Public sources only: the YC company directory (yc-oss), each customer's own website, public job boards on Ashby, Greenhouse and Lever, and SEC EDGAR Form D filings, pulled {{checked_at}}. The five customers are real startups used as stand-ins; none of them asked for this, and nothing was sent to anyone. Openers and plays are drafts written by Claude.</p></div>
  <div><h3>Run it yourself</h3><p>Python 3.12, an Anthropic API key, and SEC_USER_AGENT set to a name and email for EDGAR.</p><pre>pip install -r requirements.txt
python -m kit.cli directory
python -m kit.cli sites
python -m kit.cli icp
python -m kit.cli tam
python -m kit.cli score --runs 3
python -m kit.cli signals
python -m kit.cli outbound
python -m kit.cli summary
python scripts/build_demo.py</pre></div>
  <div><a class="pill" href="https://github.com/pg2342-hub/""" + REPO + r"""">Code on GitHub</a></div>
</aside>
</div>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>
const D=JSON.parse(document.getElementById('data').textContent);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmt=n=>Number(n).toLocaleString('en-US');
const pick=document.getElementById('pick');
D.customers.forEach((c,i)=>{const b=document.createElement('button');b.type='button';b.setAttribute('role','radio');b.setAttribute('aria-checked',i===1);b.dataset.i=i;b.textContent=c.name;pick.appendChild(b)});
function left(c){
 const q=c.questions.slice(0,4).map(x=>`<li>${esc(x.question)}<span>${esc(x.why_it_matters)}</span></li>`).join('');
 const more=c.questions.slice(4).map(x=>`<li>${esc(x.question)}<span>${esc(x.why_it_matters)}</span></li>`).join('');
 return `<h3>What the kit read</h3><p>${esc(c.product)}</p>
 <p class="src">${c.pages.map(esc).join(', ')} (${fmt(c.site_chars)} characters)${c.site_chars<1000?', site text was thin, so the directory entry carried most of the ICP':''}</p>
 <h4>ICP it drafted</h4><p>${esc(c.icp)}</p>
 <h4>Signal roles</h4><div class="chips">${c.signal_roles.map(r=>`<span class="tag">${esc(r)}</span>`).join('')}</div>
 <h4>Ask on the kickoff call</h4><ol class="qs">${q}</ol>${more?`<details><summary>${c.questions.length-4} more questions</summary><ol class="qs" start="5">${more}</ol></details>`:''}`;
}
function right(c){
 const items=c.queue.map(x=>`<div class="q"><div class="qh"><b>${esc(x.name)}</b><span class="votes">tier votes ${esc(x.votes.split('').join(' '))}</span></div>
 <div class="one">${esc(x.one)}</div>
 <div class="meta">${x.signals.length?x.signals.map(s=>`<span class="sig">${esc(s)}</span>`).join(''):'<span class="nosig">No live signal, fit only</span>'}</div>
 <p class="line">${esc(x.line)}</p><p class="one">Rests on: ${esc(x.fact)}</p>
 <div class="meta"><span class="held">HELD FOR SIGN-OFF</span>${x.checks.length?`<span class="bad">Check failed: ${esc(x.checks.join('; '))}</span>`:'<span class="ok">Fact check passed</span>'}</div></div>`).join('');
 return `<h3>Ready for review</h3>
 <div class="stats"><div class="stat"><b>${fmt(c.funnel.matches_icp)}</b><span>startups match the ICP</span></div>
 <div class="stat"><b>${fmt(c.counts.A)}</b><span>tier A, ${fmt(c.counts.B)} tier B</span></div>
 <div class="stat"><b>${fmt(c.live)}</b><span>A or B with a live signal</span></div>
 <div class="stat"><b>${fmt(c.held)}</b><span>held for the strategist</span></div></div>
 <div class="queue">${items}</div>`;
}
function funnel(c){
 const f=c.funnel, steps=[['Directory',f.directory],['Active',f.active],['Team size fits',f.size_fit],['Founded recently enough',f.batch_fit],['Region fits',f.region_fit],['Matches the ICP',f.matches_icp],['Scored (top 300)',f.pool_scored],['Tier A or B',c.ab],['Live signal',c.live]];
 const W=720,L=190,R=70,max=f.directory,bw=W-L-R,h=30,g=6;let s='';
 steps.forEach(([lab,n],i)=>{const y=i*(h+g)+4,w=Math.max(2,bw*n/max);
  s+=`<text class="lab" x="${L-10}" y="${y+h/2+4}" text-anchor="end">${lab}</text><rect x="${L}" y="${y}" width="${w.toFixed(1)}" height="${h}" rx="4" fill="${i>=7?'var(--green)':'var(--ink)'}" opacity="${i>=7?1:0.18+0.08*i}"/><text x="${L+w+8}" y="${y+h/2+4}">${fmt(n)}</text>`});
 const svg=document.getElementById('funnel-svg');svg.setAttribute('viewBox',`0 0 ${W} ${steps.length*(h+g)+4}`);svg.innerHTML=s;
 svg.setAttribute('aria-label',`${c.name}: ${steps.map(([l,n])=>l+' '+n).join(', ')}`);
 document.getElementById('funnel-note').textContent=`${c.name}. Bars are drawn to scale against the full directory. Each filter is a value the ICP set; the last two bars are what the model tiers and the public signal checks left.`;
}
function plays(c){
 document.getElementById('plays-note').textContent=`${c.name}: ${c.plays.length} plays written as the customer's founder, with merge fields. Launch checklist: ${c.checklist.length} items to confirm first.`;
 document.getElementById('plays-list').innerHTML=c.plays.map(p=>`<details><summary>${esc(p.name)}</summary><p class="note" style="margin:6px 0">${esc(p.trigger)}</p>${p.steps.map(s=>`<div class="step"><span class="n">Day ${s.day}, ${esc(s.channel)}</span> <b>${esc(s.subject)}</b><pre>${esc(s.body)}</pre></div>`).join('')}</details>`).join('')+
 `<details><summary>Launch checklist (${c.checklist.length})</summary><ol class="qs" style="margin-top:8px">${c.checklist.map(x=>`<li>${esc(x)}</li>`).join('')}</ol></details>`;
}
function show(i){const c=D.customers[i];document.getElementById('left').innerHTML=left(c);document.getElementById('right').innerHTML=right(c);funnel(c);plays(c);
 [...pick.children].forEach(b=>b.setAttribute('aria-checked',String(b.dataset.i==i)));}
pick.addEventListener('click',e=>{const b=e.target.closest('button');if(b)show(+b.dataset.i)});
document.getElementById('all-rows').innerHTML=D.customers.map(c=>`<tr><td>${esc(c.name)}<div class="ch">${esc(c.why)}</div></td><td class="r">${fmt(c.funnel.pool_scored)}</td><td class="r">${fmt(c.counts.A)}</td><td class="r">${fmt(c.counts.B)}</td><td class="r">${fmt(c.held)}</td><td class="r">${fmt(c.live)}</td><td class="r">${c.questions.length}</td></tr>`).join('');
show(1);
</script></body></html>"""

if __name__ == "__main__":
    main()
