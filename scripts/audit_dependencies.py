"""Check requirements.lock against the PyPI advisory database.

    python scripts/audit_dependencies.py

pip-audit can ignore an advisory, but the ignore outlives its reason. Here an
advisory without a fix can be accepted, and the check fails again once a fixed
release exists or the advisory is gone.
"""

import json
import subprocess
import sys

OPTIONS = "-r requirements.lock --require-hashes --strict --progress-spinner off --format json"

ACCEPTED = {
    "CVE-2026-137940": "Pillow's ImageMath. Pillow comes with fastembed, which never loads it.",
}


def review(report: dict, accepted: set[str]) -> list[str]:
    """Return what has to change before the lock passes."""
    problems = []
    reported = set()
    for package in report["dependencies"]:
        for advisory in package["vulns"]:
            name = f"{advisory['id']} in {package['name']} {package['version']}"
            fixes = ", ".join(advisory["fix_versions"])
            matches = accepted & {advisory["id"], *advisory["aliases"]}
            reported |= matches
            if fixes:
                problems.append(f"{name} is fixed in {fixes}")
            elif not matches:
                problems.append(f"{name} has no fixed release")
    problems += [f"{name} is accepted but not reported" for name in sorted(accepted - reported)]
    return problems


def main() -> int:
    audit = subprocess.run(
        [sys.executable, "-m", "pip_audit", *OPTIONS.split()], stdout=subprocess.PIPE, text=True
    )
    if not audit.stdout:  # it could not finish and said why on stderr
        return audit.returncode
    for name, reason in ACCEPTED.items():
        sys.stdout.write(f"Accepted {name}: {reason}\n")
    problems = review(json.loads(audit.stdout), set(ACCEPTED))
    for problem in problems:
        sys.stderr.write(f"{problem}\n")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
