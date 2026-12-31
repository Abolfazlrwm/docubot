"""An accepted advisory passes only while there is nothing to upgrade to."""

import subprocess
import sys

from scripts.audit_dependencies import review

NAME = "GHSA-aaaa in pillow 13.0.0"


def report(*fixes):
    advisory = {"id": "GHSA-aaaa", "aliases": ["CVE-2026-1"], "fix_versions": list(fixes)}
    clean = {"name": "django", "version": "5.2.20", "vulns": []}
    return {"dependencies": [clean, {"name": "pillow", "version": "13.0.0", "vulns": [advisory]}]}


def test_accepted_advisory_passes_under_its_alias():
    assert review(report(), {"CVE-2026-1"}) == []


def test_other_advisories_fail():
    assert review(report(), set()) == [f"{NAME} has no fixed release"]


def test_accepted_advisory_fails_once_it_is_fixed():
    assert review(report("13.0.1", "13.1.0"), {"CVE-2026-1"}) == [
        f"{NAME} is fixed in 13.0.1, 13.1.0"
    ]


def test_leftover_exception_fails():
    assert review({"dependencies": []}, {"CVE-2026-1"}) == [
        "CVE-2026-1 is accepted but not reported"
    ]


def test_fastembed_does_not_load_the_accepted_pillow_module():
    script = "import sys, fastembed.rerank.cross_encoder; sys.exit('PIL.ImageMath' in sys.modules)"
    subprocess.run([sys.executable, "-c", script], check=True)
