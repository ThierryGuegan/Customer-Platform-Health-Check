"""Prints the section of CHANGELOG.md for one version (without its "## <version>" title).

Usage: python .github/scripts/changelog_section.py <version>
Exits with code 1, and prints nothing, when CHANGELOG.md has no section for that version.
"""
import re
import sys


def changelog_section(text, version):
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if start is None:
            if re.fullmatch(rf"##\s+v?{re.escape(version)}\s*", line):
                start = index + 1
        elif line.startswith("## "):
            return "\n".join(lines[start:index]).strip()
    return "\n".join(lines[start:]).strip() if start is not None else None


if __name__ == "__main__":
    with open("CHANGELOG.md", encoding="utf-8") as f:
        section = changelog_section(f.read(), sys.argv[1])
    if not section:
        sys.exit(1)
    print(section)
