"""Public data the kit reads: a startup directory, company websites, job boards, and SEC Form D filings.

Network calls live here; everything that parses or matches is a pure function so it can be tested.
"""

from __future__ import annotations

import gzip
import html
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse

import requests

UA = {"User-Agent": "day-one-outbound-kit/0.1 (research build)"}
YC_ALL = "https://yc-oss.github.io/api/companies/all.json"
KEEP = ["id", "name", "slug", "website", "one_liner", "long_description", "team_size", "industry",
        "subindustry", "industries", "tags", "batch", "status", "isHiring", "regions", "all_locations",
        "stage", "launched_at"]

# ---------------------------------------------------------------- directory

def fetch_directory(path: Path) -> int:
    rows = requests.get(YC_ALL, headers=UA, timeout=120).json()
    slim = [{k: r.get(k) for k in KEEP} for r in rows]
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(slim, f)
    return len(slim)


def load_directory(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


SEASONS = {"winter": 0, "spring": 1, "summer": 2, "fall": 3}


def batch_key(batch: str | None) -> tuple[int, int]:
    """'Summer 2025' -> (2025, 2). Unknown -> (0, 0)."""
    if not batch:
        return (0, 0)
    m = re.match(r"(winter|spring|summer|fall)\s+(\d{4})", batch.strip().lower())
    if m:
        return (int(m.group(2)), SEASONS[m.group(1)])
    m = re.match(r"([wsfx])(\d{2})$", batch.strip().lower())  # W25 style
    if m:
        return (2000 + int(m.group(2)), {"w": 0, "x": 1, "s": 2, "f": 3}[m.group(1)])
    return (0, 0)

# ---------------------------------------------------------------- websites

def visible_text(raw: str, limit: int = 12000) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|svg).*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    raw = html.unescape(raw)
    return re.sub(r"\s+", " ", raw).strip()[:limit]


def fetch_site(url: str) -> dict:
    """Homepage plus a customers/about page when one exists. Returns text and which pages were read."""
    pages, text = [], []
    base = url.rstrip("/")
    for suffix in ["", "/customers", "/about"]:
        try:
            r = requests.get(base + suffix, headers=UA, timeout=20)
            if r.status_code == 200 and "html" in r.headers.get("content-type", ""):
                t = visible_text(r.text, 6000)
                if len(t) > 200 and t not in text:
                    pages.append(base + suffix)
                    text.append(t)
        except requests.RequestException:
            continue
    return {"pages": pages, "text": "\n\n".join(text)[:14000]}

# ---------------------------------------------------------------- job boards

def slug_candidates(company: dict) -> list[str]:
    out = []
    if company.get("slug"):
        out.append(company["slug"].lower())
    host = urlparse(company.get("website") or "").netloc.lower().removeprefix("www.")
    if host:
        out.append(host.split(".")[0])
    name = re.sub(r"[^a-z0-9]", "", (company.get("name") or "").lower())
    if name:
        out.append(name)
    seen, uniq = set(), []
    for s in out:
        if s and s not in seen:
            seen.add(s)
            uniq.append(s)
    return uniq


def _iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def _strip(h: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"(?s)<[^>]+>", " ", h or ""))).lower()


def parse_ashby(js: dict) -> list[dict]:
    return [{"title": j.get("title", ""), "posted": j.get("publishedAt"), "text": _strip(j.get("descriptionPlain") or j.get("descriptionHtml"))[:4000]}
            for j in js.get("jobs", []) if j.get("isListed", True)]


def parse_greenhouse(js: dict) -> list[dict]:
    return [{"title": j.get("title", ""), "posted": j.get("first_published") or j.get("updated_at"),
             "text": _strip(html.unescape(j.get("content") or ""))[:4000]}
            for j in js.get("jobs", [])]


def parse_lever(js: list) -> list[dict]:
    out = []
    for j in js if isinstance(js, list) else []:
        ms = j.get("createdAt")
        posted = datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat() if ms else None
        out.append({"title": j.get("text", ""), "posted": posted,
                    "text": _strip((j.get("descriptionPlain") or "") + " " + (j.get("additionalPlain") or ""))[:4000]})
    return out


ATS = {
    "ashby": ("https://api.ashbyhq.com/posting-api/job-board/{}", parse_ashby),
    "greenhouse": ("https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true", parse_greenhouse),
    "lever": ("https://api.lever.co/v0/postings/{}?mode=json", parse_lever),
}
LINK = re.compile(r"(?:jobs\.ashbyhq\.com|app\.ashbyhq\.com/jobs)/([A-Za-z0-9._%-]+)|(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9._-]+)|jobs\.lever\.co/([A-Za-z0-9._-]+)")


def board_links(raw_html: str) -> list[tuple[str, str]]:
    """ATS boards a company's own site links to, as (ats, slug)."""
    out = []
    for m in LINK.finditer(raw_html or ""):
        for ats, slug in zip(("ashby", "greenhouse", "lever"), m.groups()):
            if slug and (ats, slug.lower()) not in out and slug.lower() not in ("embed", "api"):
                out.append((ats, slug.lower()))
    return out


def site_board_links(website: str) -> list[tuple[str, str]]:
    found = []
    base = (website or "").split("?")[0].rstrip("/")
    if not base:
        return found
    for suffix in ["", "/careers", "/jobs"]:
        try:
            r = requests.get(base + suffix, headers=UA, timeout=15)
            if r.status_code == 200:
                for x in board_links(r.text):
                    if x not in found:
                        found.append(x)
        except requests.RequestException:
            continue
    return found


def host_of(website: str | None) -> str:
    return urlparse(website or "").netloc.lower().removeprefix("www.")


def _get_board(ats: str, slug: str) -> list[dict] | None:
    url, parse = ATS[ats]
    try:
        r = requests.get(url.format(quote(slug)), headers=UA, timeout=15)
        if r.status_code != 200:
            return None
        return parse(r.json())
    except (requests.RequestException, ValueError):
        return None


def board_slug_matches(slug: str, company: dict) -> bool:
    """True when a board's slug is plainly the company's own: it contains the brand name or the domain's first
    label, or the other way round. A portfolio board like `pear-vc` linked from a startup's site fails."""
    s = re.sub(r"[^a-z0-9]", "", slug.lower())
    keys = {norm_name(company.get("name", ""))}
    label = host_of(company.get("website")).split(".")[0]
    keys.add(re.sub(r"[^a-z0-9]", "", label))
    keys.discard("")
    return any(k in s or (len(s) >= 4 and s in k) for k in keys)


def fetch_jobs(company: dict) -> dict:
    """The company's public job board, and how we know it is theirs.

    confirmed_by = "site link" when the company's own website links to a board whose slug is the company's own, or
    "domain in posting" when a linked or guessed board's postings mention the company's web domain. A guessed board with neither stays unconfirmed and
    never counts as a signal (common names like Weave or Tempo belong to several companies).
    """
    host = host_of(company.get("website"))
    for ats, slug in site_board_links(company.get("website")):
        jobs = _get_board(ats, slug)
        if jobs is None:
            continue
        # A site can link to a board that is not its own, such as an investor's portfolio jobs board.
        if board_slug_matches(slug, company):
            how = "site link"
        else:
            # A shared board (an investor's portfolio jobs): keep only the postings that name this company's domain.
            jobs = [j for j in jobs if host and host in j["text"]]
            if not jobs:
                continue
            how = "domain in posting"
        return {"board": ats, "slug": slug, "url": ATS[ats][0].format(slug), "confirmed_by": how,
                "jobs": [{k: j[k] for k in ("title", "posted")} for j in jobs]}
    for slug in slug_candidates(company):
        for ats in ATS:
            jobs = _get_board(ats, slug)
            if not jobs:
                continue
            ok = bool(host) and any(host in j["text"] for j in jobs)
            return {"board": ats, "slug": slug, "url": ATS[ats][0].format(slug),
                    "confirmed_by": "domain in posting" if ok else None,
                    "jobs": [{k: j[k] for k in ("title", "posted")} for j in jobs]}
    return {"board": None, "slug": None, "url": None, "confirmed_by": None, "jobs": []}


def hiring_signal(jobs: list[dict], role_keywords: list[str], now: datetime, days: int = 30) -> dict:
    """Postings in the last `days` days, and which of them match the ICP's signal roles."""
    recent, matched = [], []
    kws = [k.lower() for k in role_keywords if k.strip()]
    for j in jobs:
        d = _iso(j.get("posted"))
        if d is None:
            continue
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        age = (now - d).days
        if 0 <= age <= days:
            recent.append(j)
            t = j["title"].lower()
            if any(re.search(r"\b" + re.escape(k) + r"\b", t) for k in kws):
                matched.append({"title": j["title"], "posted": d.date().isoformat(), "age_days": age})
    return {"open_roles": len(jobs), "posted_30d": len(recent), "matched": matched}

# ---------------------------------------------------------------- SEC Form D

SUFFIX = re.compile(r"\b(inc|incorporated|llc|l\.l\.c|corp|corporation|co|ltd|labs?|technologies|technology|software|systems|ai|hq)\b\.?")


def norm_name(s: str) -> str:
    s = s.lower()
    s = re.sub(r"\(cik[^)]*\)", " ", s)
    s = s.replace("&", " and ")
    s = SUFFIX.sub(" ", s)
    return re.sub(r"[^a-z0-9]", "", s)


LEGAL = re.compile(r"\b(inc|incorporated|llc|l\.l\.c|corp|corporation|co|ltd)\b\.?")


def legal_name(s: str) -> str:
    """Name with only legal-form suffixes removed, so "Axle Labs, Inc." stays "axlelabs"."""
    s = s.lower()
    s = re.sub(r"\(cik[^)]*\)", " ", s)
    s = s.replace("&", " and ")
    s = LEGAL.sub(" ", s)
    return re.sub(r"[^a-z0-9]", "", s)


def match_form_d(hits: list[dict], company_name: str, strict: bool = True) -> list[dict]:
    """Filings whose filer is the company. strict=True needs the names to match once only legal suffixes (Inc,
    LLC, Corp) are removed. strict=False also strips words like Labs or Technologies: those matches are kept as
    possible only, because a one-word brand ("Twenty") then matches any same-word filer."""
    want = legal_name(company_name) if strict else norm_name(company_name)
    key = legal_name if strict else norm_name
    out = []
    for h in hits:
        src = h.get("_source", {})
        for dn in src.get("display_names", []):
            if want and key(dn) == want:
                out.append({"filer": dn, "filed": src.get("file_date"), "form": src.get("form") or src.get("root_form")})
                break
    return out


def fetch_form_d(company_name: str, start: str, end: str, diag: dict | None = None) -> list[dict]:
    """Form D filings in the window whose filer name matches. `diag` collects what came back, for the audit."""
    ua = {"User-Agent": os.environ.get("SEC_USER_AGENT", UA["User-Agent"])}
    url = ("https://efts.sec.gov/LATEST/search-index?q=" + quote(f'"{company_name}"') +
           f"&forms=D&dateRange=custom&startdt={start}&enddt={end}")
    for attempt in range(4):
        try:
            r = requests.get(url, headers=ua, timeout=20)
            if diag is not None:
                diag["status"] = r.status_code
            if r.status_code == 200:
                hits = r.json().get("hits", {}).get("hits", [])
                if diag is not None:
                    diag["hits"] = len(hits)
                    diag["filers"] = sorted({dn for h in hits for dn in h.get("_source", {}).get("display_names", [])})[:5]
                    loose = match_form_d(hits, company_name, strict=False)
                    strict = match_form_d(hits, company_name)
                    diag["possible_only"] = [x for x in loose if x not in strict]
                time.sleep(0.15)
                return match_form_d(hits, company_name)
            if r.status_code in (429, 403, 503):
                time.sleep(3 + attempt * 5)
                continue
            return []
        except (requests.RequestException, ValueError) as e:
            if diag is not None:
                diag["error"] = str(e)[:120]
            time.sleep(2)
    return []
