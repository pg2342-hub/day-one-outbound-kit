# Day-one outbound kit

[![tests](https://github.com/pg2342-hub/day-one-outbound-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/pg2342-hub/day-one-outbound-kit/actions/workflows/ci.yml)

**Demo page:** https://pranavgudise.dev/day-one-outbound-kit/

The first day after a startup signs with an outbound platform, someone has to turn "we sell X" into a target list, decide which accounts are worth a first touch this week, and draft what goes out. This kit does that from public data and holds every draft for a strategist and the customer to approve on the kickoff call.

Given a new customer's website, it:

1. **Drafts the ICP** (Claude) as filters over a public startup directory's own vocabulary, plus the job titles that signal need, the questions the site cannot answer, and the assumptions it made.
2. **Builds the target list** (code) by applying those filters to 6,414 startups and keeping the 300 best matches.
3. **Tiers every account** A, B, C or not a fit (Claude), three independent runs through the Batches API with the ICP cached. Majority wins. A split or an "unsure" vote holds the account for the strategist.
4. **Checks live signals** (code): roles posted in the last 30 days on the account's own job board (Ashby, Greenhouse, Lever), and SEC Form D filings in the last 180 days. A board counts only if the company's site links to a board under its own name, or the postings name the company's domain (on a shared board, such as an investor's portfolio jobs, only those postings count). Form D filings count only under the company's exact name, apart from Inc, LLC or Corp.
5. **Drafts the first outbound** (Claude): plays per signal type plus a fallback play, and one opener per top account. Code checks that each opener rests on one of the facts it was given, uses only that fact's date, adds no number the facts lack, and names no other account on the list. Nothing is sent.

## Results on five real startups (stand-in customers)

| | |
|---|---|
| Accounts tiered | 1,500 (300 per customer), three runs each |
| Unanimous across runs | 1,181 (79%); 241 held for the strategist (1 with no majority, 240 with an unsure vote) |
| Fit accounts (A or B, not held) with a live public signal | 49 of 1,073 (4.6%) |
| Distinct A or B accounts with a job board confirmed as their own | 103 of 645 (47 boards set aside) |
| Distinct A or B accounts with a Form D under their exact name, last 180 days | 3 (3 looser name matches set aside) |
| Job-post openers in the first draft that rested on a board guessed from the company's name | 5 of 30 (now set aside by the board check) |
| Accounts on more than one customer's week-one list | 9 (Kernel on all five) |
| Kickoff questions prepared | 45 |
| Model spend | $8.44 for five customers, including replaced outbound drafts (claude-opus-5-5) |

The stand-in customers are Autumn, Vector Legal, Perfectly, Spine and Minro, picked by a rule (recent B2B startups whose own description says they sell to startups) from `data/customer_candidates.json`. None of them asked for this and nothing was sent.

## Run it

```
pip install -r requirements.txt
export ANTHROPIC_API_KEY=...        # and SEC_USER_AGENT="name email" for EDGAR
python -m kit.cli directory          # YC directory snapshot (yc-oss)
python -m kit.cli sites              # customers' websites
python -m kit.cli icp
python -m kit.cli tam
python -m kit.cli score --runs 3     # Batches API
python -m kit.cli signals
python -m kit.cli outbound
python -m kit.cli summary
python scripts/build_demo.py
```

The `run` workflow runs any of these stages in GitHub Actions and commits the outputs. `pytest` covers the filters, tier voting, signal parsing, Form D name matching and opener checks.

## Layout

- `kit/sources.py` directory, websites, job boards, SEC EDGAR (network calls and pure parsers)
- `kit/pipeline.py` the five stages and the code checks
- `kit/llm.py` structured calls, batches, cost tally
- `runs/<customer>/` ICP, funnel, tiers, signals, outbound for each customer
- `results/` summary, cost log, first-draft audit
- `docs/` the demo page

## Data

Public sources only: the YC company directory via yc-oss, each customer's public website, public job boards, and SEC EDGAR full-text search. Pulled 2026-12-10.
