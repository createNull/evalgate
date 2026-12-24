"""The labeling guide is the spec's labeling sections, word for word, and nothing else."""

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "data" / "spec.md"
GUIDE = ROOT / "eval" / "labeling_guide.md"
TITLE = "# How to label a reply\n\n"
SECTIONS = ["What the app does and doesn't do", "Reply rules", "Reply labels"]


def _section(text: str, heading: str) -> str:
    """A `## ` section from its heading up to the next `## ` heading (or the end)."""
    lines = text.splitlines(keepends=True)
    start = lines.index(f"## {heading}\n")
    end = start + 1
    while end < len(lines) and not lines[end].startswith("## "):
        end += 1
    return "".join(lines[start:end])


def _expected_guide() -> str:
    spec = SPEC.read_text(encoding="utf-8")
    return TITLE + "".join(_section(spec, heading) for heading in SECTIONS)


def test_guide_has_exactly_the_three_spec_sections_in_order() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    headings = [line[3:].rstrip("\n") for line in guide.splitlines() if line.startswith("## ")]
    assert headings == SECTIONS


@pytest.mark.parametrize("heading", SECTIONS)
def test_each_section_is_identical_to_the_spec(heading: str) -> None:
    spec = SPEC.read_text(encoding="utf-8")
    guide = GUIDE.read_text(encoding="utf-8")
    assert _section(guide, heading) == _section(spec, heading)


def test_guide_is_the_title_and_the_sections_and_nothing_else() -> None:
    assert GUIDE.read_text(encoding="utf-8") == _expected_guide()
