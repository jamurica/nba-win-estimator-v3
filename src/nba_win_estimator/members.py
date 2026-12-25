"""The members of an ensemble. Every artifact lists its own members; no other place fixes their number."""

from collections.abc import Iterable, Mapping

BASE_MEMBERS = ("M1", "M2", "M3", "M4")
STRENGTH_MEMBER = "M5b"  # The dynamic team-strength model of docs/TEAM_STRENGTH_PROTOCOL.md.
KNOWN_MEMBERS = (*BASE_MEMBERS, STRENGTH_MEMBER)
RECIPES = {"five": KNOWN_MEMBERS, "four": BASE_MEMBERS}  # What operation 12 can train.
DEFAULT_RECIPE = "five"


class StrengthError(ValueError):
    """M5b could not be computed. An ensemble that has it then issues no forecast."""


def check_members(names: Iterable[str]) -> tuple[str, ...]:
    """The member list of an artifact: at least two different known members, in the fixed order."""
    names = tuple(names)
    if len(names) < 2 or names != tuple(name for name in KNOWN_MEMBERS if name in names):
        raise ValueError("Unsupported ensemble members in the artifact metadata")
    return names


def recipe_members(recipe: str) -> tuple[str, ...]:
    if recipe not in RECIPES:
        raise ValueError(f"Unknown ensemble recipe {recipe!r}. Choose one of: {', '.join(RECIPES)}")
    return RECIPES[recipe]


def recipe_notice(recipe: str) -> str:
    """What operation 12 is about to train, and how to choose four members. Printed before every training."""
    chosen = " (the default)" if recipe == DEFAULT_RECIPE else " (chosen instead of the default five)"
    return (f"Recipe: {recipe_label(recipe_members(recipe))}{chosen}\n"
            "To train four members (M1–M4): in the app select Four members under Recipe; in the console run "
            "python -m nba_win_estimator.launcher --operation train-ensemble --recipe four")


def span(names: Iterable[str]) -> str:
    """The members in words: "M1–M4", or "M1–M4 and M5b"."""
    names = tuple(names)
    base = [name for name in names if name in BASE_MEMBERS]
    extra = [name for name in names if name not in BASE_MEMBERS]
    text = "M1–M4" if tuple(base) == BASE_MEMBERS else ", ".join(base)
    return " and ".join(part for part in (text, ", ".join(extra)) if part)


def recipe_label(names: Iterable[str]) -> str:
    names = tuple(names)
    return f"{len(names)} members: {span(names)}" if names else ""


def listed_members(text: object) -> tuple[str, ...]:
    """The members in a comma-separated list, such as the ``features`` of an ensemble in the model registry."""
    found = {part.strip() for part in str(text or "").split(",")}
    return tuple(name for name in KNOWN_MEMBERS if name in found)


def forecast_members(row: Mapping | None) -> tuple[str, ...]:
    """The members behind a stored ensemble or member forecast, from the weights stored with it."""
    weights = ((row or {}).get("ensemble_weights") or {}).get("total") or {}
    return tuple(name for name in KNOWN_MEMBERS if name in weights) or BASE_MEMBERS
