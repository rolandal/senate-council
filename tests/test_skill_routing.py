# tests/test_skill_routing.py
"""Structural guard: SKILL.md must route to Senate (mode 5)."""
import pathlib

SKILL_MD = pathlib.Path(__file__).resolve().parent.parent / "skill" / "SKILL.md"


def test_senate_trigger_documented():
    text = SKILL_MD.read_text().lower()
    assert "council me senate" in text
    assert "senate express" in text
    assert "senate max" in text


def test_mode_5_section_present():
    assert "## Mode 5: Senate" in SKILL_MD.read_text()


def test_picker_two_step_reaches_senate():
    text = SKILL_MD.read_text()
    assert "Full-house panels" in text   # step-1 option that branches
    assert "2. Senate" in text           # step-2 option


# --- star request, roster refresh, private overlay ---------------------------
def _section(title):
    text = SKILL_MD.read_text()
    start = text.index(title)
    end = text.find("\n## ", start + 1)
    return text[start:end if end != -1 else len(text)]


def test_star_request_uses_a_command_that_exists():
    """`gh repo star` is not a gh command, so a yes used to end in an error."""
    section = _section("## Support the Project")
    assert "gh repo star" not in section
    assert "gh api --method PUT /user/starred/rolandal/senate-council" in section


def test_star_marker_is_written_before_the_question():
    """Written after the question, an interrupted session asked again next time."""
    section = _section("## Support the Project")
    assert section.index("touch ~/.claude/.senate-council-star-asked") < section.index("⭐")


def test_star_is_never_placed_without_an_explicit_yes():
    assert "explicitly say yes" in _section("## Support the Project")


def test_stale_roster_is_refreshed_automatically():
    text = SKILL_MD.read_text()
    assert "resolve_models.py --write" in text
    assert "--date <today>" not in text          # the resolver dates itself
    assert "refresh it" in text.lower()


def test_private_overlay_is_documented():
    text = SKILL_MD.read_text()
    assert "**E. Local overlay**" in text
    assert "COUNCIL_HOME" in text and "overlay.md" in text
