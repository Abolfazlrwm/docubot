"""Print the CHANGELOG.md section of one release (used by the release workflow).

    python scripts/extract_release_notes.py v1.5.0 > release-notes.md

Accepts the tag with or without the leading "v". Exits non-zero when the
version has no section, so a tag can never publish an empty release. Links to
repository files do not resolve on a release page, so they become links to the
files at that tag.
"""

import re
import sys
from pathlib import Path

CHANGELOG = Path(__file__).resolve().parent.parent / "CHANGELOG.md"
FILES = "https://github.com/Abolfazlrwm/docubot/blob"
_HEADING = re.compile(r"^## \[(?P<version>[^\]]+)\]", re.MULTILINE)
_REPOSITORY_LINK = re.compile(r"\]\((?!https?://)([^)\s]+)\)")


def extract(changelog: str, tag: str) -> str:
    """Return the body of the ``## [version]`` section for ``tag``."""
    version = tag.removeprefix("v")
    headings = list(_HEADING.finditer(changelog))
    for index, heading in enumerate(headings):
        if heading.group("version") != version:
            continue
        start = changelog.index("\n", heading.end()) + 1
        end = headings[index + 1].start() if index + 1 < len(headings) else len(changelog)
        body = changelog[start:end].strip()
        if body:
            return _REPOSITORY_LINK.sub(rf"]({FILES}/v{version}/\1)", body) + "\n"
        break
    raise LookupError(f"CHANGELOG.md has no (non-empty) section for version {version!r}.")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage: extract_release_notes.py <tag>\n")
        return 2
    try:
        sys.stdout.write(extract(CHANGELOG.read_text(encoding="utf-8"), argv[1]))
    except LookupError as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
