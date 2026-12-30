"""Print CodeQL's findings and fail on any that nobody has reviewed.

Run from the repository root after codeql-action/analyze wrote its SARIF
files to codeql-results/. A finding counts as reviewed when `# codeql[<rule>]`
(or `// codeql[<rule>]`) is one of the comment lines right above it, with the
reason in a comment above that. Other comments may sit between, such as a
`# nosemgrep:` line, which Semgrep needs right above the line too. GitHub
reads those comments only on its code-scanning page, and security.yml
doesn't upload there, so this script reads them. Copied from Bookend.
"""

# ruff: noqa: T201 -- a CI script: it prints its findings.

import glob
import json
import sys
from pathlib import Path


def reviewed(lines: list[str], line: int, rule: str) -> bool:
    """Whether the comment lines right above `line` (counted from 1) hold the
    rule's marker."""
    marks = (f"# codeql[{rule}]", f"// codeql[{rule}]")
    n = line - 2
    while n >= 0 and lines[n].strip().startswith(("#", "//")):
        if lines[n].strip() in marks:
            return True
        n -= 1
    return False


files = sorted(glob.glob("codeql-results/*.sarif"))
if not files:
    # No results at all means the analysis didn't write any, not that it
    # found nothing: a pass here would hide a broken run.
    print("::error::No CodeQL results in codeql-results/")
    sys.exit(1)
new = 0
for sarif in files:
    with open(sarif, encoding="utf-8") as f:
        runs = json.load(f)["runs"]
    for run in runs:
        for result in run.get("results", []):
            rule = result["ruleId"]
            where = result["locations"][0]["physicalLocation"]
            path, line = where["artifactLocation"]["uri"], where["region"]["startLine"]
            lines = Path(path).read_text(encoding="utf-8").splitlines()
            ok = reviewed(lines, line, rule)
            message = " ".join(result["message"]["text"].split())
            print(f"{'reviewed' if ok else 'NEW'} {rule}: {message} ({path}:{line})")
            new += not ok

print(f"New CodeQL findings: {new}")
sys.exit(1 if new else 0)
