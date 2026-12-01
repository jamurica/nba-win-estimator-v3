"""Stable NBA team IDs for the 2018/19–2022/23 archive."""

TEAM_IDS = frozenset(
    """
    ATL BOS BKN CHA CHI CLE DAL DEN DET GSW HOU IND LAC LAL MEM
    MIA MIL MIN NOP NYK OKC ORL PHI PHX POR SAC SAS TOR UTA WAS
    """.split()
)

# FiveThirtyEight uses these abbreviations for the same franchises.
TEAM_ALIASES = {"BRK": "BKN", "CHO": "CHA", "PHO": "PHX"}


def team_id(code: str) -> str:
    """Resolve an exact archive abbreviation to a canonical ID."""
    resolved = TEAM_ALIASES.get(code, code)
    if resolved not in TEAM_IDS:
        raise ValueError(f"Unknown NBA team code {code!r}")
    return resolved
