import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("changelog_section", os.path.join(ROOT, ".github", "scripts", "changelog_section.py"))
changelog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(changelog)


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def test_current_version_has_release_notes():
    # Every version needs its section in CHANGELOG.md: it is the text of the release.
    version = read("VERSION").strip()
    section = changelog.changelog_section(read("CHANGELOG.md"), version)
    assert section, f"CHANGELOG.md has no section '## {version}'"


def test_changelog_section_stops_at_the_next_version():
    text = "# Changelog\n\n## 1.0.0.9\n\n- new\n\n## 1.0.0.8\n\n- old\n"
    assert changelog.changelog_section(text, "1.0.0.9") == "- new"
    assert changelog.changelog_section(text, "1.0.0.8") == "- old"
    assert changelog.changelog_section(text, "1.0.0.7") is None
