from datetime import datetime, timezone

from kit import pipeline as p, sources as s

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)


def test_batch_key():
    assert s.batch_key("Summer 2025") == (2025, 2)
    assert s.batch_key("W26") == (2026, 0)
    assert s.batch_key(None) == (0, 0)


def test_norm_name_matches_legal_suffixes():
    assert s.norm_name("Acme AI, Inc. (CIK 0001234567)") == s.norm_name("Acme")
    assert s.norm_name("Acme Labs LLC") == "acme"
    assert s.norm_name("Acme Robotics") != s.norm_name("Acme")


def test_form_d_match_requires_same_name():
    hits = [{"_source": {"display_names": ["Acme Inc.  (CIK 0000000001)"], "file_date": "2026-11-02", "form": "D"}},
            {"_source": {"display_names": ["Acme Holdings Group LP (CIK 2)"], "file_date": "2026-10-01", "form": "D"}}]
    m = s.match_form_d(hits, "Acme")
    assert [x["filed"] for x in m] == ["2026-11-02"]


def test_hiring_signal_window_and_word_match():
    jobs = [{"title": "Founding Account Executive", "posted": "2026-12-01T00:00:00Z"},
            {"title": "Account Executive", "posted": "2026-09-01T00:00:00Z"},
            {"title": "Accountant", "posted": "2026-12-05T00:00:00Z"}]
    h = s.hiring_signal(jobs, ["account executive"], NOW)
    assert h["posted_30d"] == 2
    assert [m["title"] for m in h["matched"]] == ["Founding Account Executive"]


def test_lever_and_ashby_parsers():
    assert s.parse_lever([{"text": "SDR", "createdAt": 1764547200000}])[0]["title"] == "SDR"
    assert s.parse_ashby({"jobs": [{"title": "AE", "publishedAt": "2026-12-01", "isListed": False}]}) == []


def test_slug_candidates_dedupes():
    c = {"slug": "acme", "website": "https://www.acme.com", "name": "Acme"}
    assert s.slug_candidates(c) == ["acme"]


ICP = {"team_size_min": 2, "team_size_max": 50, "min_batch_year": 2024, "regions": [],
       "subindustries": ["B2B -> Sales"], "tags": ["CRM"], "keywords": ["sales team"], "exclude_keywords": ["crypto"]}


def co(slug, **kw):
    base = {"slug": slug, "name": slug.title(), "status": "Active", "team_size": 10, "batch": "Winter 2025",
            "regions": ["United States of America"], "subindustry": "B2B -> Sales", "tags": [], "one_liner": "", "long_description": ""}
    base.update(kw)
    return base


def test_build_pool_funnel_and_excludes():
    d = [co("a"), co("b", team_size=500), co("c", batch="Summer 2019"), co("d", one_liner="crypto sales tools"),
         co("e", subindustry="Consumer", one_liner="nothing"), co("self"), co("f", status="Inactive")]
    pool, funnel = p.build_pool(d, ICP, "self")
    assert [x["slug"] for x in pool] == ["a"]
    assert funnel["active"] == 5 and funnel["size_fit"] == 4 and funnel["batch_fit"] == 3


def test_combine_majority_and_holds():
    pool = [co("a"), co("b"), co("c")]
    v = lambda t, u=False: {"tier": t, "reason": "r", "unsure": u}
    runs = {1: {"a": v("A"), "b": v("A"), "c": v("A", True)},
            2: {"a": v("A"), "b": v("B"), "c": v("A")},
            3: {"a": v("A"), "b": v("C"), "c": v("A")}}
    out = {r["slug"]: r for r in p.combine(runs, pool)}
    assert out["a"]["tier"] == "A" and out["a"]["unanimous"] and not out["a"]["held"]
    assert out["b"]["tier"] == "held" and out["b"]["held"]
    assert out["c"]["tier"] == "A" and out["c"]["held"]


def test_opener_checks():
    allowed = {"acme": ["posted a Account Executive role on 2026-12-01", "describes itself as: Cuts LLM costs by 100x"],
               "beta": ["describes itself as: Payroll"]}
    names = {"acme": "Acme", "beta": "Betafish"}
    ok = {"slug": "acme", "line": "Saw you just opened an Account Executive role.", "fact_used": allowed["acme"][0]}
    assert p.check_opener(ok, allowed, names) == []
    ok2 = {"slug": "acme", "line": "When you promise 100x cheaper LLM calls, billing has to show it.", "fact_used": allowed["acme"][1] + " "}
    assert p.check_opener(ok2, allowed, names) == []
    bad = {"slug": "acme", "line": "Congrats on the $5M raise on 2026-11-01, like Betafish.", "fact_used": "raised $5M"}
    probs = p.check_opener(bad, allowed, names)
    assert any("fact_used" in x for x in probs) and any("2026-11-01" in x for x in probs)
    assert any("$5" in x for x in probs) and any("Betafish" in x for x in probs)
    assert p.check_opener({"slug": "zzz", "line": "", "fact_used": ""}, allowed, names)


def test_board_links_from_site_html():
    h = '<a href="https://jobs.ashbyhq.com/WeaveOS">Jobs</a> <a href="https://boards.greenhouse.io/acme/jobs/1">x</a>'
    assert s.board_links(h) == [("ashby", "weaveos"), ("greenhouse", "acme")]


def test_portfolio_board_is_not_the_company():
    spur = {"name": "Spur", "website": "https://www.spurtest.com"}
    assert not s.board_slug_matches("pear-vc", spur)
    assert s.board_slug_matches("spur", spur)
    assert s.board_slug_matches("spurtest", spur)


def test_form_d_strict_ignores_soft_suffixes():
    hits = [{"_source": {"display_names": ["Twenty Technologies, Inc. (CIK 2156358)"], "file_date": "2026-11-02"}},
            {"_source": {"display_names": ["Acme AI, Inc. (CIK 1)"], "file_date": "2026-10-01"}}]
    assert s.match_form_d(hits, "Twenty") == []
    assert len(s.match_form_d(hits, "Twenty", strict=False)) == 1
    assert [x["filed"] for x in s.match_form_d(hits, "Acme AI")] == ["2026-10-01"]


def test_opener_month_name_must_match_fact_date():
    allowed = {"x": ["posted an Account Executive role on 2026-11-18"]}
    ok = {"slug": "x", "line": "Saw the Account Executive role you posted Nov 18.", "fact_used": allowed["x"][0]}
    bad = dict(ok, line="Saw the Account Executive role you posted Dec 11.")
    assert p.check_opener(ok, allowed, {}) == []
    assert p.check_opener(bad, allowed, {})


def test_facts_use_an_and_no_dashes():
    row = {"hiring": {"matched": [{"title": "Applied AI – Speech", "posted": "2026-12-01"}]}, "form_d": []}
    assert p.facts_for(row) == ["posted an Applied AI, Speech role on 2026-12-01"]
    assert p.display_name("KERNEL") == "Kernel" and p.display_name("SRE.ai") == "SRE.ai"
