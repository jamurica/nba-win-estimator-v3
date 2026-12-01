"""Scalar calculations from the legacy workbook and their audited corrections."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from math import erfc, isfinite, sqrt
from statistics import pstdev
from typing import Literal

type RankBucket = tuple[int, int]
type Venue = Literal["home", "away"]
type MarketRole = Literal["favorite", "underdog"]
type AtsKey = tuple[str, Venue, MarketRole]

OPPONENT_RANK_BUCKETS: tuple[RankBucket, ...] = (
    (1, 5), (6, 10), (11, 16), (17, 22), (23, 30),
)


def _validate(
    value: float | None,
    name: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    positive: bool = False,
) -> None:
    if value is None:
        return
    if not isfinite(value):
        raise ValueError(f"{name} must be finite")
    if positive and value <= 0:
        raise ValueError(f"{name} must be positive")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be at most {maximum}")


@dataclass(frozen=True)
class StrengthWeights:
    """Sheet2!G2:H2 and C5:E5, with defaults from the saved workbook."""

    prior_games: float = 0.0
    prior_win_probability: float = 0.0
    win_rate_exponent: float = 0.75
    power_rating_exponent: float = 2.5
    opponent_rate_exponent: float = 0.5

    def __post_init__(self) -> None:
        _validate(self.prior_games, "prior games", minimum=0)
        _validate(self.prior_win_probability, "prior win probability", minimum=0, maximum=1)
        _validate(self.win_rate_exponent, "win rate exponent", minimum=0)
        _validate(self.power_rating_exponent, "power rating exponent", minimum=0)
        _validate(self.opponent_rate_exponent, "opponent rate exponent", minimum=0)


@dataclass(frozen=True)
class StrengthTeam:
    wins: int | None
    losses: int | None
    rank: int | None
    power_rating: float | None
    bucket_win_rates: Mapping[RankBucket, float | None]

    def __post_init__(self) -> None:
        for value in (self.wins, self.losses, self.rank):
            if value is not None and type(value) is not int:
                raise ValueError("wins, losses and rank must be integers")
        _validate(self.wins, "wins", minimum=0)
        _validate(self.losses, "losses", minimum=0)
        _validate(self.rank, "rank", minimum=1, maximum=30)
        _validate(self.power_rating, "power rating")
        for bucket, rate in self.bucket_win_rates.items():
            if bucket not in OPPONENT_RANK_BUCKETS:
                raise ValueError(f"unknown opponent rank bucket {bucket}")
            _validate(rate, "bucket win rate", minimum=0, maximum=1)


@dataclass(frozen=True)
class EngineAResult:
    home_strength: float
    away_strength: float
    home_win_probability: float
    away_win_probability: float
    home_adjusted_decimal_odds: float
    away_adjusted_decimal_odds: float


def _strength(
    team: StrengthTeam, opponent_rank: int | None, league_ppg: float, weights: StrengthWeights
) -> float | None:
    if opponent_rank is None or team.wins is None or team.losses is None or team.power_rating is None:
        return None

    bucket = next(bucket for bucket in OPPONENT_RANK_BUCKETS if bucket[0] <= opponent_rank <= bucket[1])
    bucket_rate = team.bucket_win_rates.get(bucket)
    games = team.wins + team.losses + weights.prior_games
    power_factor = (league_ppg + team.power_rating) / league_ppg
    _validate(power_factor, "power factor", minimum=0)
    if bucket_rate is None or games == 0:
        return None

    win_rate = (team.wins + weights.prior_games * weights.prior_win_probability) / games
    factors = (
        (win_rate, weights.win_rate_exponent),
        (power_factor, weights.power_rating_exponent),
        (bucket_rate, weights.opponent_rate_exponent),
    )
    if (0.0, 0.0) in factors:
        return None
    return (
        win_rate**weights.win_rate_exponent
        * power_factor**weights.power_rating_exponent
        * bucket_rate**weights.opponent_rate_exponent
    )


def engine_a_original(
    home: StrengthTeam,
    away: StrengthTeam,
    league_ppg: float | None,
    weights: StrengthWeights = StrengthWeights(),
) -> EngineAResult | None:
    """Reproduce Sheet2!C7:J8 with resolved standings and Smoothened bucket rates."""
    _validate(league_ppg, "league PPG", positive=True)
    if league_ppg is None:
        return None
    home_strength = _strength(home, away.rank, league_ppg, weights)
    away_strength = _strength(away, home.rank, league_ppg, weights)
    if home_strength is None or away_strength is None:
        return None
    strength_total = home_strength + away_strength
    if strength_total == 0:
        return None
    home_probability = home_strength / strength_total
    away_probability = away_strength / strength_total
    return EngineAResult(
        home_strength,
        away_strength,
        home_probability,
        away_probability,
        1 / (home_probability + 0.025),
        1 / (away_probability + 0.025),
    )


@dataclass(frozen=True)
class EfficiencyTeam:
    """Pace and efficiency from the team's matchup venue split."""

    pace: float | None
    offensive_rating: float | None
    defensive_rating: float | None

    def __post_init__(self) -> None:
        _validate(self.pace, "pace", positive=True)
        _validate(self.offensive_rating, "offensive rating", positive=True)
        _validate(self.defensive_rating, "defensive rating", positive=True)


@dataclass(frozen=True)
class EfficiencyLeague:
    """League averages from Sheet2!F13, G13, I13 and J13 in source units."""

    home_offensive_rating: float | None
    away_offensive_rating: float | None
    home_defensive_rating: float | None
    away_defensive_rating: float | None

    def __post_init__(self) -> None:
        _validate(self.home_offensive_rating, "league home offensive rating", positive=True)
        _validate(self.away_offensive_rating, "league away offensive rating", positive=True)
        _validate(self.home_defensive_rating, "league home defensive rating", positive=True)
        _validate(self.away_defensive_rating, "league away defensive rating", positive=True)


@dataclass(frozen=True)
class ProjectedPoints:
    home: float
    away: float

    @property
    def total(self) -> float:
        return self.home + self.away


@dataclass(frozen=True)
class EngineBOriginalResult:
    points: ProjectedPoints
    away_minus_home: float
    absolute_margin_sigma: float | None
    favorite_win_probability: float | None
    favorite_decimal_odds: float | None


@dataclass(frozen=True)
class EngineBCorrectedResult:
    points: ProjectedPoints
    home_minus_away: float
    signed_margin_sigma: float | None
    home_win_probability: float | None

    @property
    def away_win_probability(self) -> float | None:
        if self.home_win_probability is None:
            return None
        return 1 - self.home_win_probability


def _project_points(
    home: EfficiencyTeam, away: EfficiencyTeam, league: EfficiencyLeague
) -> ProjectedPoints | None:
    if (
        home.pace is None
        or away.pace is None
        or home.offensive_rating is None
        or away.offensive_rating is None
        or home.defensive_rating is None
        or away.defensive_rating is None
        or league.home_offensive_rating is None
        or league.away_offensive_rating is None
        or league.home_defensive_rating is None
        or league.away_defensive_rating is None
    ):
        return None

    home_offense = home.offensive_rating / league.home_offensive_rating
    away_offense = away.offensive_rating / league.away_offensive_rating
    home_defense = home.defensive_rating / league.home_defensive_rating
    away_defense = away.defensive_rating / league.away_defensive_rating
    pace = (home.pace + away.pace) / 2
    home_rating = home_offense * away_defense * league.home_offensive_rating
    away_rating = away_offense * home_defense * league.away_offensive_rating
    return ProjectedPoints(home_rating * pace, away_rating * pace)


def _population_sigma(margins: Iterable[float | None], *, absolute: bool) -> float | None:
    observed = []
    for margin in margins:
        _validate(margin, "observed margin")
        if margin is not None:
            observed.append(abs(margin) if absolute else margin)
    return pstdev(observed) if observed else None


def engine_b_original(
    home: EfficiencyTeam,
    away: EfficiencyTeam,
    league: EfficiencyLeague,
    past_signed_margins: Iterable[float | None] = (),
) -> EngineBOriginalResult | None:
    """Use P20's Away minus Home and R13's population sigma of absolute MOV."""
    points = _project_points(home, away, league)
    sigma = _population_sigma(past_signed_margins, absolute=True)
    if points is None:
        return None

    margin = points.away - points.home
    if sigma is None or sigma == 0:
        return EngineBOriginalResult(points, margin, sigma, None, None)
    probability = 0.5 * erfc(-abs(margin) / sigma / sqrt(2))
    return EngineBOriginalResult(points, margin, sigma, probability, 1 / probability)


def engine_b_corrected(
    home: EfficiencyTeam,
    away: EfficiencyTeam,
    league: EfficiencyLeague,
    past_signed_margins: Iterable[float | None] = (),
) -> EngineBCorrectedResult | None:
    """Use Home minus Away and the population sigma of prior signed margins."""
    points = _project_points(home, away, league)
    sigma = _population_sigma(past_signed_margins, absolute=False)
    if points is None:
        return None

    margin = points.home - points.away
    probability = None if sigma is None or sigma == 0 else 0.5 * erfc(-margin / sigma / sqrt(2))
    return EngineBCorrectedResult(points, margin, sigma, probability)


@dataclass(frozen=True)
class PpgWeights:
    """Sheet2!M2:N2 and the separate exponents in O7:O8."""

    season_exponent: float = 1.5
    venue_exponent: float = 1.25
    offense_exponent: float = 1.5
    defense_exponent: float = 1.25

    def __post_init__(self) -> None:
        _validate(self.season_exponent, "season exponent", minimum=0)
        _validate(self.venue_exponent, "venue exponent", minimum=0)
        _validate(self.offense_exponent, "offense exponent", minimum=0)
        _validate(self.defense_exponent, "defense exponent", minimum=0)


@dataclass(frozen=True)
class PpgTeam:
    season_scored: float | None
    venue_scored: float | None
    season_allowed: float | None
    venue_allowed: float | None

    def __post_init__(self) -> None:
        _validate(self.season_scored, "season points scored per game", minimum=0)
        _validate(self.venue_scored, "venue points scored per game", minimum=0)
        _validate(self.season_allowed, "season points allowed per game", minimum=0)
        _validate(self.venue_allowed, "venue points allowed per game", minimum=0)


@dataclass(frozen=True)
class EngineCResult:
    home_multiplier: float
    away_multiplier: float
    combined_multiplier: float
    total_signal: Literal["UNDER", "OVER"]


def _ppg_factor(
    season: float | None, venue: float | None, league_ppg: float, weights: PpgWeights
) -> float | None:
    if season is None or venue is None:
        return None
    if (season, weights.season_exponent) == (0, 0) or (venue, weights.venue_exponent) == (0, 0):
        return None
    return (season / league_ppg)**weights.season_exponent * (venue / league_ppg)**weights.venue_exponent


def engine_c_original(
    home: PpgTeam, away: PpgTeam, league_ppg: float | None, weights: PpgWeights = PpgWeights()
) -> EngineCResult | None:
    """Reproduce the dimensionless matchup indices and signal in Sheet2!M7:Q8."""
    _validate(league_ppg, "league PPG", positive=True)
    if league_ppg is None:
        return None

    home_scored = _ppg_factor(home.season_scored, home.venue_scored, league_ppg, weights)
    away_scored = _ppg_factor(away.season_scored, away.venue_scored, league_ppg, weights)
    home_allowed = _ppg_factor(home.season_allowed, home.venue_allowed, league_ppg, weights)
    away_allowed = _ppg_factor(away.season_allowed, away.venue_allowed, league_ppg, weights)
    if home_scored is None or away_scored is None or home_allowed is None or away_allowed is None:
        return None
    if weights.offense_exponent == 0 and 0 in (home_scored, away_scored):
        return None
    if weights.defense_exponent == 0 and 0 in (home_allowed, away_allowed):
        return None

    home_multiplier = home_scored**weights.offense_exponent * away_allowed**weights.defense_exponent
    away_multiplier = away_scored**weights.offense_exponent * home_allowed**weights.defense_exponent
    combined = home_multiplier * away_multiplier
    return EngineCResult(home_multiplier, away_multiplier, combined, "UNDER" if combined < 1 else "OVER")


@dataclass(frozen=True)
class CalcYInputs:
    """The two point bases L/M and the two multipliers AC/AD from one Calc row."""

    home_base: float | None
    away_base: float | None
    home_multiplier: float | None
    away_multiplier: float | None

    def __post_init__(self) -> None:
        _validate(self.home_base, "Calc column L base", positive=True)
        _validate(self.away_base, "Calc column M base", positive=True)
        _validate(self.home_multiplier, "Calc column AC multiplier")
        _validate(self.away_multiplier, "Calc column AD multiplier")


def calc_y_original(inputs: CalcYInputs) -> float | None:
    """Reproduce Calc!Y2's original grouping for complete inputs."""
    home, away = inputs.home_base, inputs.away_base
    ac, ad = inputs.home_multiplier, inputs.away_multiplier
    if home is None or away is None or ac is None or ad is None:
        return None
    return ac / home + (ad / away) / (1 / home + 1 / away)


def calc_y_corrected(inputs: CalcYInputs) -> float | None:
    """Normalize both contributions by the sum of their inverse-base weights."""
    home, away = inputs.home_base, inputs.away_base
    ac, ad = inputs.home_multiplier, inputs.away_multiplier
    if home is None or away is None or ac is None or ad is None:
        return None
    return (ac / home + ad / away) / (1 / home + 1 / away)


@dataclass(frozen=True)
class AtsRecord:
    """An exact source row with its ATS record text and empirical cover fraction."""

    record: str | None
    cover_fraction: float | None

    def __post_init__(self) -> None:
        _validate(self.cover_fraction, "ATS cover fraction", minimum=0, maximum=1)


@dataclass(frozen=True)
class OriginalAtsLookup:
    source_found: bool
    record: str | Literal[0] | None
    cover_fraction: float | None


def ats_lookup_original(
    records: Mapping[AtsKey, AtsRecord], team_id: str, role: MarketRole
) -> OriginalAtsLookup:
    """Reproduce ATS Data!D:G's Home table selection and underdog fallback."""
    result = ats_lookup_corrected(records, team_id, "home", role)
    if result is not None:
        return OriginalAtsLookup(True, result.record, result.cover_fraction)
    if role == "underdog":
        return OriginalAtsLookup(False, 0, 0.0)
    return OriginalAtsLookup(False, None, None)


def ats_lookup_corrected(
    records: Mapping[AtsKey, AtsRecord], team_id: str, venue: Venue, role: MarketRole
) -> AtsRecord | None:
    """Look up one exact team, venue and market role from a dated ATS snapshot."""
    if not team_id:
        raise ValueError("team ID must be nonempty")
    if venue not in ("home", "away") or role not in ("favorite", "underdog"):
        raise ValueError("invalid ATS venue or market role")
    return records.get((team_id, venue, role))
