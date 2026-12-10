"""How many job-post openers in the first outbound draft rested on a job board we could not tie to the company.

The first draft (commit given below) was written before boards had to be confirmed. Reads it from git history.
    python scripts/audit_first_draft.py 7f4d5cc
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
commit = sys.argv[1]
boards = json.loads((ROOT / "data" / "signals_raw.json").read_text())["boards"]
total, bad, cases = 0, 0, []
for c in json.loads((ROOT / "config" / "customers.json").read_text()):
    o = json.loads(subprocess.check_output(["git", "show", f"{commit}:runs/{c['slug']}/outbound.json"], cwd=ROOT))
    for op in o["openers"]:
        if op["fact_used"].startswith("posted a "):
            total += 1
            if not boards.get(op["slug"], {}).get("confirmed_by"):
                bad += 1
                cases.append({"customer": c["slug"], "account": op["slug"], "fact_used": op["fact_used"]})
out = {"commit": commit, "total": total, "bad": bad, "cases": cases}
(ROOT / "results" / "first_draft_audit.json").write_text(json.dumps(out, indent=2) + "\n")
print(out)
