"""python -m kit.cli <stage> [--runs N]

Stages: directory, candidates, sites, icp, tam, score, signals, outbound, summary, all-model
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone

from . import llm, pipeline as p, sources


def candidates() -> None:
    """Stand-in customers: recent B2B startups whose own description says they sell to startups."""
    d = sources.load_directory(p.DIRECTORY)
    rows = []
    for c in d:
        y, s = sources.batch_key(c.get("batch"))
        text = ((c.get("one_liner") or "") + " " + (c.get("long_description") or "")).lower()
        if (c.get("status") or "").lower() != "active" or c.get("industry") != "B2B" or (y, s) < (2025, 2):
            continue
        if "startups" not in text and "early-stage" not in text and "seed" not in text:
            continue
        rows.append({"slug": c["slug"], "name": c["name"], "batch": c["batch"], "sub": c.get("subindustry"),
                     "team": c.get("team_size"), "site": c.get("website"), "one_liner": c.get("one_liner")})
    p.write(p.DATA / "customer_candidates.json", rows)
    print(len(rows), "candidates")


def sites() -> None:
    d = {c["slug"]: c for c in sources.load_directory(p.DIRECTORY)}
    for c in p.customers():
        site = sources.fetch_site(d[c["slug"]]["website"])
        p.write(p.DATA / "customers" / c["slug"] / "site.json", site)
        print(c["slug"], site["pages"], len(site["text"]))


def summary() -> None:
    out = {"generated_at": datetime.now(timezone.utc).isoformat(), "customers": []}
    for c in p.customers():
        base = p.RUNS / c["slug"]
        tiers = p.read(base / "tiers.json")
        sig = p.read(base / "signals.json")
        ob = p.read(base / "outbound.json")
        raw = p.read(base / "scores_raw.json")
        tc = Counter(t["tier"] for t in tiers)
        ab = [s for s in sig]
        out["customers"].append({
            "slug": c["slug"], "name": c["name"],
            "funnel": p.read(base / "funnel.json"),
            "tiers": dict(tc), "held": sum(t["held"] for t in tiers),
            "unanimous": sum(t["unanimous"] for t in tiers), "scored": len(tiers),
            "errored_chunks": raw["errored_chunks"],
            "ab": len(ab), "with_board": sum(1 for s in ab if s["board_confirmed_by"]),
            "board_unconfirmed": sum(1 for s in ab if s["board"] and not s["board_confirmed_by"]),
            "hiring_signal": sum(1 for s in ab if s["hiring"]["matched"]),
            "funding_signal": sum(1 for s in ab if s["form_d"]),
            "live_signal": sum(1 for s in ab if s["live_signal"]),
            "split": tc.get("held", 0), "held_unsure": sum(t["held"] for t in tiers) - tc.get("held", 0),
            "ab_unheld": sum(1 for s in ab if not s["held"]),
            "live_signal_unheld": sum(1 for s in ab if s["live_signal"] and not s["held"]),
            "kickoff_questions": len(p.read(base / "icp.json")["kickoff_questions"]),
            "openers": len(ob["openers"]), "openers_flagged": sum(1 for o in ob["openers"] if o["problems"]),
        })
    raw = p.read(p.DATA / "signals_raw.json")
    tops = Counter(s for c in p.customers() for s in p.read(p.RUNS / c["slug"] / "outbound.json")["account_slugs"])
    out["openers_on_shared_accounts"] = {s: n for s, n in tops.most_common() if n > 1}
    out["distinct"] = {
        "fit_accounts": len(raw["boards"]),
        "board_site_link": sum(1 for b in raw["boards"].values() if b["confirmed_by"] == "site link"),
        "board_domain_in_posting": sum(1 for b in raw["boards"].values() if b["confirmed_by"] == "domain in posting"),
        "board_set_aside": sum(1 for b in raw["boards"].values() if b["board"] and not b["confirmed_by"]),
        "form_d": sum(1 for f in raw["form_d"].values() if f),
        "form_d_possible_only": sum(1 for d in raw["form_d_diag"].values() if d.get("possible_only")),
    }
    p.write(p.ROOT / "results" / "summary.json", out)
    print(json.dumps(out, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage")
    ap.add_argument("--runs", type=int, default=3)
    a = ap.parse_args()
    tally = llm.Tally()
    if a.stage == "directory":
        print(sources.fetch_directory(p.DIRECTORY), "companies")
    elif a.stage == "candidates":
        candidates()
    elif a.stage == "sites":
        sites()
    elif a.stage == "icp":
        p.stage_icp(tally)
    elif a.stage == "tam":
        p.stage_tam()
    elif a.stage == "score":
        p.stage_score(tally, a.runs)
    elif a.stage == "signals":
        p.stage_signals()
    elif a.stage == "outbound":
        p.stage_outbound(tally)
    elif a.stage == "summary":
        summary()
    else:
        raise SystemExit(f"unknown stage {a.stage}")
    if tally.calls:
        log = p.ROOT / "results" / "cost_log.jsonl"
        log.parent.mkdir(exist_ok=True)
        with log.open("a") as f:
            f.write(json.dumps({"stage": a.stage, "runs": a.runs, "at": datetime.now(timezone.utc).isoformat(),
                                **tally.as_dict()}) + "\n")
        print("cost", tally.as_dict())


if __name__ == "__main__":
    main()
