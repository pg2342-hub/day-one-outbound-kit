"""The onboarding kit, stage by stage.

    icp      Claude reads the new customer's website and drafts the ICP as filters it can be held to,
             plus what it could not decide and must ask on the kickoff call.
    tam      Code applies those filters to the public startup directory (no model call).
    score    Claude tiers every account in the pool, three independent runs (Batches API, cached ICP).
             Majority tier wins; a split vote or an "unsure" flag holds the account for the strategist.
    signals  Code checks live hiring (public job boards) and recent funding (SEC Form D) for A/B accounts.
    outbound Claude drafts the first plays and per-account openers. Code checks every opener against
             the facts it was given. Nothing is sent: every draft is held for strategist sign-off.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import llm, sources

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RUNS = ROOT / "runs"
DIRECTORY = DATA / "directory.json.gz"
POOL_CAP = 300
CHUNK = 25


def read(p: Path):
    return json.loads(p.read_text())


def write(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def customers() -> list[dict]:
    return read(ROOT / "config" / "customers.json")


def vocab(directory: list[dict]) -> dict:
    subs = Counter(c.get("subindustry") for c in directory if c.get("subindustry"))
    tags = Counter(t for c in directory for t in (c.get("tags") or []))
    regions = Counter(r for c in directory for r in (c.get("regions") or []))
    return {
        "subindustries": sorted(subs),
        "tags": [t for t, n in tags.most_common() if n >= 8],
        "regions": [r for r, n in regions.most_common() if n >= 20],
    }

# ---------------------------------------------------------------- ICP

ICP_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["product_in_one_line", "icp_plain", "buyer_titles", "subindustries", "tags", "keywords",
                 "exclude_keywords", "team_size_min", "team_size_max", "min_batch_year", "regions",
                 "signal_roles", "why_signal_roles", "kickoff_questions", "assumptions"],
    "properties": {
        "product_in_one_line": {"type": "string"},
        "icp_plain": {"type": "string"},
        "buyer_titles": {"type": "array", "items": {"type": "string"}},
        "subindustries": {"type": "array", "items": {"type": "string"}},
        "tags": {"type": "array", "items": {"type": "string"}},
        "keywords": {"type": "array", "items": {"type": "string"}},
        "exclude_keywords": {"type": "array", "items": {"type": "string"}},
        "team_size_min": {"type": "integer"},
        "team_size_max": {"type": "integer"},
        "min_batch_year": {"type": "integer"},
        "regions": {"type": "array", "items": {"type": "string"}},
        "signal_roles": {"type": "array", "items": {"type": "string"}},
        "why_signal_roles": {"type": "string"},
        "kickoff_questions": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["question", "why_it_matters"],
            "properties": {"question": {"type": "string"}, "why_it_matters": {"type": "string"}}}},
        "assumptions": {"type": "array", "items": {"type": "string"}},
    },
}

ICP_SYSTEM = """You are onboarding a newly signed customer of an AI revenue platform. The customer is an early-stage B2B startup that sells to other startups. Your job on day one is to turn what the customer has published about itself into an ICP the platform can act on, before the kickoff call.

Write the ICP as filters over a public directory of startups. Use only values from the vocabulary you are given for subindustries, tags and regions. Keywords are matched against each company's one-line description and long description, so pick short phrases a target company would use about itself (not phrases the customer uses about its own product).

signal_roles are job-title words that, when a target account posts that job, suggest it has the problem the customer solves right now (for example a company hiring its first "account executive" may need a CRM). Use plain title words that appear in real job titles.

Be honest about what the website does not tell you. Anything a strategist must confirm before launch (deal size, which customers they already have, segments to avoid, territories, who signs) goes in kickoff_questions with why it changes the setup. Anything you inferred rather than read goes in assumptions. Do not invent customers, numbers or claims."""


def stage_icp(tally: llm.Tally) -> None:
    directory = sources.load_directory(DIRECTORY)
    v = vocab(directory)
    vocab_block = "VOCABULARY\n" + json.dumps(v)
    system = [{"type": "text", "text": ICP_SYSTEM},
              {"type": "text", "text": vocab_block, "cache_control": {"type": "ephemeral"}}]
    for c in customers():
        site = read(DATA / "customers" / c["slug"] / "site.json")
        entry = next((d for d in directory if d.get("slug") == c["slug"]), {})
        user = ("NEW CUSTOMER\n" + json.dumps({
            "name": entry.get("name"), "website": entry.get("website"), "one_liner": entry.get("one_liner"),
            "directory_description": entry.get("long_description"), "batch": entry.get("batch"),
        }) + "\n\nWEBSITE TEXT (pages: " + ", ".join(site["pages"]) + ")\n" + site["text"])
        icp = llm.call_json(system, user, ICP_SCHEMA, tally, "icp", effort="high")
        # keep only vocabulary values; record anything dropped so it is visible, not silent
        dropped = {k: [x for x in icp[k] if x not in v[k]] for k in ("subindustries", "tags", "regions")}
        for k in dropped:
            icp[k] = [x for x in icp[k] if x in v[k]]
        icp["_dropped_off_vocab"] = dropped
        write(RUNS / c["slug"] / "icp.json", icp)

# ---------------------------------------------------------------- TAM (code only)

def kw_hit(text: str, kw: str) -> bool:
    return re.search(r"\b" + re.escape(kw.lower()) + r"\b", text) is not None


def build_pool(directory: list[dict], icp: dict, self_slug: str) -> tuple[list[dict], dict]:
    funnel = {"directory": len(directory)}
    live = [d for d in directory if (d.get("status") or "").lower() == "active" and d.get("slug") != self_slug]
    funnel["active"] = len(live)
    lo, hi = icp["team_size_min"], icp["team_size_max"]
    sized = [d for d in live if d.get("team_size") and lo <= d["team_size"] <= hi]
    funnel["size_fit"] = len(sized)
    yr = icp["min_batch_year"]
    recent = [d for d in sized if sources.batch_key(d.get("batch"))[0] >= yr]
    funnel["batch_fit"] = len(recent)
    regions = set(icp["regions"])
    placed = [d for d in recent if not regions or regions & set(d.get("regions") or [])]
    funnel["region_fit"] = len(placed)
    subs, tags = set(icp["subindustries"]), set(icp["tags"])
    out = []
    for d in placed:
        text = ((d.get("one_liner") or "") + " " + (d.get("long_description") or "")).lower()
        if any(kw_hit(text, k) for k in icp["exclude_keywords"] if k.strip()):
            continue
        score = 0
        score += 2 if d.get("subindustry") in subs else 0
        score += sum(1 for t in (d.get("tags") or []) if t in tags)
        score += sum(1 for k in icp["keywords"] if k.strip() and kw_hit(text, k))
        if score > 0:
            out.append((score, d))
    funnel["matches_icp"] = len(out)
    out.sort(key=lambda x: (-x[0], -sources.batch_key(x[1].get("batch"))[0], x[1]["slug"]))
    pool = [dict(d, _match=s) for s, d in out[:POOL_CAP]]
    funnel["pool_scored"] = len(pool)
    return pool, funnel


def stage_tam() -> None:
    directory = sources.load_directory(DIRECTORY)
    for c in customers():
        icp = read(RUNS / c["slug"] / "icp.json")
        pool, funnel = build_pool(directory, icp, c["slug"])
        write(RUNS / c["slug"] / "pool.json", pool)
        write(RUNS / c["slug"] / "funnel.json", funnel)

# ---------------------------------------------------------------- scoring

SCORE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["accounts"],
    "properties": {"accounts": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["slug", "tier", "reason", "unsure"],
        "properties": {
            "slug": {"type": "string"},
            "tier": {"type": "string", "enum": ["A", "B", "C", "X"]},
            "reason": {"type": "string"},
            "unsure": {"type": "boolean"},
        }}}},
}

SCORE_SYSTEM = """You tier target accounts for a newly onboarded customer of an AI revenue platform. Each account is a startup from a public directory. Read the customer's ICP, then tier every account you are given:

A = clear fit: has the problem the customer solves and fits the ICP's size and stage; worth outbound in week one.
B = plausible fit: right shape, but the need is less certain.
C = weak fit: same broad space, unlikely buyer.
X = not a fit (competitor of the customer, wrong kind of company, or no plausible need).

Give one short reason (under 20 words) that names what in the account's own description drove the tier. Set unsure=true when the description is too thin to tell. Return every account you are given, once, by its slug."""


def score_requests(c: dict, run: int) -> list[tuple[str, list, str]]:
    icp = read(RUNS / c["slug"] / "icp.json")
    pool = read(RUNS / c["slug"] / "pool.json")
    system = [{"type": "text", "text": SCORE_SYSTEM},
              {"type": "text", "text": "CUSTOMER ICP\n" + json.dumps({k: icp[k] for k in (
                  "product_in_one_line", "icp_plain", "buyer_titles", "keywords", "exclude_keywords")}),
               "cache_control": {"type": "ephemeral"}}]
    reqs = []
    for i in range(0, len(pool), CHUNK):
        chunk = [{"slug": d["slug"], "name": d["name"], "one_liner": d.get("one_liner"),
                  "description": (d.get("long_description") or "")[:600], "team_size": d.get("team_size"),
                  "batch": d.get("batch"), "subindustry": d.get("subindustry")} for d in pool[i:i + CHUNK]]
        reqs.append((f"{c['slug']}__r{run}__{i // CHUNK:03d}", system, "ACCOUNTS\n" + json.dumps(chunk)))
    return reqs


def stage_score(tally: llm.Tally, runs: int) -> None:
    reqs = [r for c in customers() for run in range(1, runs + 1) for r in score_requests(c, run)]
    res = llm.batch_json(reqs, SCORE_SCHEMA, tally, "score", effort="medium")
    for c in customers():
        per_run: dict[int, dict] = {}
        errors = 0
        for cid, out in res.items():
            slug, run, _ = cid.split("__")
            if slug != c["slug"]:
                continue
            if "_error" in out:
                errors += 1
                continue
            for a in out["accounts"]:
                per_run.setdefault(int(run[1:]), {})[a["slug"]] = a
        write(RUNS / c["slug"] / "scores_raw.json", {"runs": per_run, "errored_chunks": errors})
        write(RUNS / c["slug"] / "tiers.json", combine(per_run, read(RUNS / c["slug"] / "pool.json")))


def combine(per_run: dict, pool: list[dict]) -> list[dict]:
    """Majority tier across runs. No majority, a missing vote, or any 'unsure' holds the account."""
    out = []
    for d in pool:
        votes = [per_run[r][d["slug"]] for r in sorted(per_run) if d["slug"] in per_run[r]]
        tiers = Counter(v["tier"] for v in votes)
        top, n = tiers.most_common(1)[0] if tiers else ("?", 0)
        majority = n * 2 > len(per_run) and len(votes) == len(per_run)
        held = (not majority) or any(v["unsure"] for v in votes)
        out.append({"slug": d["slug"], "name": d["name"], "tier": top if majority else "held",
                    "votes": "".join(v["tier"] for v in votes), "unanimous": len(tiers) == 1 and len(votes) == len(per_run),
                    "held": held, "reason": votes[0]["reason"] if votes else "",
                    "team_size": d.get("team_size"), "batch": d.get("batch"), "website": d.get("website"),
                    "one_liner": d.get("one_liner")})
    return out

# ---------------------------------------------------------------- signals (code only)

def stage_signals(now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    directory = {d["slug"]: d for d in sources.load_directory(DIRECTORY)}
    want: dict[str, dict] = {}
    for c in customers():
        for t in read(RUNS / c["slug"] / "tiers.json"):
            if t["tier"] in ("A", "B"):
                want[t["slug"]] = directory[t["slug"]]
    with ThreadPoolExecutor(16) as ex:
        boards = dict(zip(want, ex.map(sources.fetch_jobs, want.values())))
    start = (now - timedelta(days=180)).date().isoformat()
    end = now.date().isoformat()
    funding, diag = {}, {}
    for slug, d in want.items():  # SEC asks for under 10 requests a second
        diag[slug] = {}
        funding[slug] = sources.fetch_form_d(d["name"], start, end, diag[slug])
    write(DATA / "signals_raw.json", {"checked_at": now.isoformat(), "boards": boards, "form_d": funding,
                                      "form_d_diag": diag})
    for c in customers():
        icp = read(RUNS / c["slug"] / "icp.json")
        rows = []
        for t in read(RUNS / c["slug"] / "tiers.json"):
            if t["tier"] not in ("A", "B"):
                continue
            b = boards[t["slug"]]
            h = sources.hiring_signal(b["jobs"] if b["confirmed_by"] else [], icp["signal_roles"], now)
            f = funding[t["slug"]]
            rows.append(dict(t, board=b["board"], board_url=b["url"], board_confirmed_by=b["confirmed_by"], hiring=h, form_d=f,
                             live_signal=bool(h["matched"]) or bool(f)))
        write(RUNS / c["slug"] / "signals.json", rows)

# ---------------------------------------------------------------- outbound

OUT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["plays", "openers", "launch_checklist"],
    "properties": {
        "plays": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["name", "trigger", "steps"],
            "properties": {"name": {"type": "string"}, "trigger": {"type": "string"}, "steps": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["day", "channel", "subject", "body"],
                "properties": {"day": {"type": "integer"}, "channel": {"type": "string", "enum": ["email", "linkedin"]},
                               "subject": {"type": "string"}, "body": {"type": "string"}}}}}}},
        "openers": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["slug", "line", "fact_used"],
            "properties": {"slug": {"type": "string"}, "line": {"type": "string"}, "fact_used": {"type": "string"}}}},
        "launch_checklist": {"type": "array", "items": {"type": "string"}},
    },
}

OUT_SYSTEM = """You set up the first outbound for a newly onboarded customer of an AI revenue platform. Nothing you write is sent: a strategist reviews it with the customer before launch.

Write two or three plays, one per live signal type you are given (a relevant new job posting, a recent funding filing), plus a fallback play for strong-fit accounts with no signal. Each play is three short steps (email or LinkedIn) over about ten days, written as the customer's founder, using {{first_name}} and {{company}} merge fields. Keep each email under 90 words, specific to the customer's product, with one clear ask.

Then write one opening line for each account listed. The line must rest on exactly one fact from that account's FACTS list; copy that fact verbatim into fact_used. Do not use any fact that is not in the list. Do not invent metrics or customer names. Describe a job posting at its real level: an intern or junior role is not a founding or senior hire. Write plainly, the way a founder would, with no guesses about how the account feels ("I imagine", "must be busy") and no dashes.

Finish with a launch checklist: what the strategist must confirm with the customer before anything goes out."""


def display_name(name: str) -> str:
    """Directory names like KERNEL read as shouting in an email; use title case for all-caps words."""
    return name.title() if name.isupper() and len(name) > 3 else name


def _role(title: str) -> str:
    return re.sub(r"\s*[\u2013\u2014]\s*", ", ", title.strip())


def facts_for(row: dict) -> list[str]:
    f = []
    for m in row["hiring"]["matched"][:3]:
        t = _role(m["title"])
        art = "an" if t[:1].lower() in "aeiou" else "a"
        f.append(f"posted {art} {t} role on {m['posted']}")
    for d in row["form_d"][:1]:
        f.append(f"filed a Form D with the SEC on {d['filed']}")
    if row.get("one_liner"):
        f.append(f"describes itself as: {row['one_liner'].strip()}")
    return f


MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def check_opener(op: dict, allowed: dict[str, list[str]], others: dict[str, str]) -> list[str]:
    """Code checks on one drafted opener. Empty list = passes.

    The opener must rest on one of the facts it was given, and every date or number in it must come from those
    facts. `others` maps the other accounts' slugs to names, so a line that names a different account is caught.
    """
    problems = []
    used = op["fact_used"].strip()
    used_dates = set(re.findall(r"\d{4}-\d{2}-\d{2}", used))
    used_md = {(int(m), int(d)) for _, m, d in (x.split("-") for x in used_dates)}
    for mon, day in re.findall(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})\b", op["line"].lower()):
        if (MONTHS.index(mon) + 1, int(day)) not in used_md:
            problems.append(f"date {mon} {day} is not the date in fact_used")
    facts = allowed.get(op["slug"])
    if facts is None:
        return ["account was not in the list given"]
    facts = [f.strip() for f in facts]
    if op["fact_used"].strip() not in facts:
        problems.append("fact_used is not one of the facts given")
    pool = " ".join(facts).lower()
    date_parts = {str(int(x)) for d in re.findall(r"\d{4}-(\d{2})-(\d{2})", pool) for x in d}
    for date in re.findall(r"\d{4}-\d{2}-\d{2}", op["line"]):
        if date not in used_dates:
            problems.append(f"date {date} is not the date in fact_used")
    for num in re.findall(r"(?<![a-z0-9])\$?\d[\d,.]*\s?(?:%|x\b|k\b|m\b|million|billion)?", op["line"].lower()):
        core = re.sub(r"[^\d.]", "", num)
        core = core.rstrip(".")
        if core and core not in re.sub(r"[,]", "", pool) and core not in date_parts:
            problems.append(f"number {num.strip()} not in facts")
    line = op["line"].lower()
    for slug, name in others.items():
        if slug != op["slug"] and len(name) > 3 and re.search(r"\b" + re.escape(name.lower()) + r"\b", line):
            problems.append(f"names another account ({name})")
    return problems


def recheck(slug: str) -> dict:
    """Re-run the code checks on saved openers (no model call)."""
    rows = {r["slug"]: r for r in read(RUNS / slug / "signals.json")}
    out = read(RUNS / slug / "outbound.json")
    allowed = {s: facts_for(rows[s]) for s in out["account_slugs"]}
    names = {s: rows[s]["name"] for s in out["account_slugs"]}
    for op in out["openers"]:
        op["problems"] = check_opener(op, allowed, names)
    write(RUNS / slug / "outbound.json", out)
    return out


def stage_outbound(tally: llm.Tally) -> None:
    for c in customers():
        icp = read(RUNS / c["slug"] / "icp.json")
        rows = read(RUNS / c["slug"] / "signals.json")
        top = [r for r in rows if r["tier"] == "A" and not r["held"]]
        top.sort(key=lambda r: (not r["live_signal"], -len(r["hiring"]["matched"]), r["slug"]))
        top = top[:12]
        allowed = {r["slug"]: facts_for(r) for r in top}
        names = {r["slug"]: display_name(r["name"]) for r in top}
        system = [{"type": "text", "text": OUT_SYSTEM}]
        user = ("CUSTOMER\n" + json.dumps({"name": c["name"], "product": icp["product_in_one_line"],
                                           "icp": icp["icp_plain"], "buyer_titles": icp["buyer_titles"],
                                           "signal_roles": icp["signal_roles"]}) +
                "\n\nACCOUNTS\n" + json.dumps([{"slug": r["slug"], "name": display_name(r["name"]), "FACTS": allowed[r["slug"]]}
                                                for r in top]))
        out = llm.call_json(system, user, OUT_SCHEMA, tally, "outbound", effort="high")
        for op in out["openers"]:
            op["problems"] = check_opener(op, allowed, names)
        out["accounts_given"] = len(top)
        out["account_slugs"] = [r["slug"] for r in top]
        write(RUNS / c["slug"] / "outbound.json", out)
