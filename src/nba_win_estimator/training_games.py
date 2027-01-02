"""Which games a training uses and leaves out, and which results were corrected after it.

Operation 12 shows the last date, the reason and the names before it starts. When it would leave games out, or replace
a Candidate that is still counting, it starts only after the maintainer confirmed exactly that.

Operation 16 replays an ensemble on the results it was trained on, rebuilt from what its artifact records. Results
corrected since then do not stop it: up to MAX_CORRECTED_GAMES of them are named with their effect and need a
confirmation, the same limit as for the training of M5b. More, or a game that is missing or was added, stops it.

A confirmation is a short code of the list that was shown, so another list always asks again.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from .current_data import LEAGUE_ZONE, SUPPORTED_SEASON, utc_datetime
from .daily_forecast import (
    CURRENT_OUTPUT,
    LearningGames,
    finished_games,
    learning_games,
)
from .data import Game
from .forecast_ledger import fingerprint, read_snapshot
from .game_problems import game_name
from .source_state import covered_through, load_references, verify_catalogue
from .strength_member import MAX_CORRECTED_GAMES
from .total_shrink import season_of

if TYPE_CHECKING:
    from .v40_model import V40Ensemble

CODE_LENGTH = 8
SHOWN = 10  # Games named in a status message; the run log names all of them.


class ConfirmationNeeded(ValueError):
    """The operation did nothing yet: the maintainer has to confirm the list it shows."""

    def __init__(self, message: str, code: str, lines: Sequence[str]):
        self.code, self.lines = code, list(lines)
        super().__init__(message)


def confirmation_code(lines: Iterable[str]) -> str:
    return fingerprint({"lines": list(lines)})[:CODE_LENGTH]


def _named(game: Game) -> str:
    return game_name(game.home_team_id, game.away_team_id, game.game_date)


def _some(names: Sequence[str], limit: int | None) -> str:
    more = f" and {len(names) - limit} more" if limit is not None and len(names) > limit else ""
    return "; ".join(names[:limit]) + more


# --- What a training leaves out ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TrainingSpan:
    """The dates a training would use now, and why it stops there."""

    through: date
    waiting: tuple[str, ...] = ()  # The games without an accepted result, each with its reason.
    left_out: tuple[str, ...] = ()  # The finished games that are left out because of them.

    @property
    def reason(self) -> str:
        return (f"A training stops before the first game without an accepted result. Such games ({len(self.waiting)}):"
                if self.waiting else "")

    def lines(self, limit: int | None = None) -> list[str]:
        texts = [f"Training data through {self.through}"]
        if self.waiting:
            texts.append(f"{self.reason} {_some(self.waiting, limit)}")
            texts.append(f"Finished games left out ({len(self.left_out)}): {_some(self.left_out, limit) or 'none'}")
        return texts


def training_span(found: LearningGames) -> TrainingSpan:
    waiting = tuple(text for _, text in found.waiting)
    left_out = tuple(_named(game) for game in sorted(found.left_out, key=lambda game: (game.game_date, game.game_id)))
    return TrainingSpan(found.through, waiting, left_out)


SEASON_RULE = ("One Candidate per season gets a verdict. Another one can be trained in the same season only when the "
               "first one failed for a technical reason before its verdict.")


@dataclass(frozen=True, slots=True)
class TrainingCheck:
    """Everything operation 12 shows before it starts."""

    span: TrainingSpan
    refused: str = ""  # Why no Candidate can be trained in this season any more.
    replaces: str = ""  # The Candidate that is lost with this training, and what is lost with it.
    technical: bool = False  # It is of this season, so only a technical reason allows another one.

    @property
    def code(self) -> str:
        """The code to confirm; empty when there is nothing to confirm."""
        lines = [*([self.replaces] if self.replaces else []), *(self.span.lines() if self.span.waiting else [])]
        return confirmation_code(lines) if lines else ""

    def lines(self, limit: int | None = None) -> list[str]:
        return [*self.span.lines(limit), *([self.replaces] if self.replaces else [])]


def training_check(data_dir: Path, found: LearningGames, *, now: datetime | None = None) -> TrainingCheck:
    """What a training started now would use, leave out and replace, and whether this season allows it."""
    from .model_registry import ensemble_roles, season_candidates

    moment = now or datetime.now(UTC)
    today = moment.astimezone(LEAGUE_ZONE).date()
    earlier = season_candidates(data_dir, season_of(today), as_of=moment)
    judged = next((row for row in earlier if row["verdict"]), None)
    span = training_span(found)
    if judged is not None:
        verdict = judged["verdict"]
        return TrainingCheck(span, refused=(
            f"{judged['model_version']} already has the verdict of this season: "
            f"{'Pass' if verdict['passed'] else 'Fail'} on {verdict['evaluated_at_utc'][:10]}. {SEASON_RULE}"))
    if earlier:
        counting = earlier[-1]
        return TrainingCheck(span, replaces=(
            f"{counting['model_version']}, registered on {counting['registered_at_utc'][:10]}, has no verdict yet. A new "
            "training replaces it for good and the count starts again at zero"), technical=True)
    roles = ensemble_roles(data_dir, today, as_of=moment)
    if roles.journals_candidate:
        kept = "is still counting" if roles.state == "Counting" else (
            "passed its gate and can still be activated" if roles.state == "Eligible" else
            "can be activated as the first ensemble")
        return TrainingCheck(span, replaces=(
            f"{roles.candidate}, the Candidate of an earlier season, {kept}. A new training replaces it for good and the "
            "count starts at zero"))
    return TrainingCheck(span)


def check_training(check: TrainingCheck, *, accepted: str, reason: str) -> None:
    """Print what the training uses, and stop until the season rule and every confirmation it needs are met."""
    print(*check.lines(), SEASON_RULE, sep="\n", flush=True)
    if check.refused:
        raise ValueError(f"Training not started. {check.refused}")
    if check.technical and not reason:
        raise ValueError(f"Training not started. {check.replaces}. {SEASON_RULE} Enter that technical reason: in the app "
                         "under 12 Train Ensemble Candidate, in the console with --reason")
    if check.code and accepted != check.code:
        settle = (" Run Daily Update first and settle what is left (Results page, or Resolve Result Conflict), or confirm "
                  "the list"
                  if check.span.waiting else " Confirm this")
        raise ConfirmationNeeded(
            f"Training not started: it needs your confirmation. {'. '.join(check.lines(SHOWN))}.{settle}: in the app "
            f"under 12 Train Ensemble Candidate, in the console with --accept {check.code}", check.code, check.lines())


def without_boxes(seasons: Mapping[str, Mapping], games: Iterable[Game]) -> list[str]:
    """The finished games of this season whose team box scores the release does not hold yet."""
    missing = set((seasons.get(str(SUPPORTED_SEASON)) or {}).get("missing_game_ids") or ())
    found = [game for game in games if game.game_id in missing] if missing else []
    return [_named(game) for game in sorted(found, key=lambda game: (game.game_date, game.game_id))]


# --- What was corrected after a training -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ResultChanges:
    """How today's results differ from those of a training, up to its cutoff, as names of games in date order."""

    corrected: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    added: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.corrected or self.missing or self.added)

    @property
    def allowed(self) -> bool:
        return not self.missing and not self.added and len(self.corrected) <= MAX_CORRECTED_GAMES

    def lines(self, limit: int | None = None) -> list[str]:
        return [f"{title} ({len(names)}): {_some(names, limit)}" for title, names in (
            ("Corrected since the training", self.corrected), ("Missing now", self.missing),
            ("Added since the training", self.added)) if names]


def _identity(game: Game) -> tuple:
    return game.game_date, game.away_team_id, game.home_team_id


def _outcome(game: Game) -> tuple:
    return game.away_score, game.home_score, bool(game.neutral_site), game.stage


def _score(game: Game) -> str:
    extra = ("" if game.stage == "regular" else f", {game.stage}") + (", neutral site" if game.neutral_site else "")
    return f"{game.away_score}-{game.home_score}{extra}"


def result_changes(trained: Iterable[Game], now: Iterable[Game]) -> ResultChanges:
    """Compare two histories. A game is its date, visitor and home team, whatever its ID at the provider."""
    old, new = ({_identity(game): game for game in games} for games in (trained, now))
    names = lambda keys, games: tuple(_named(games[key]) for key in sorted(keys))  # noqa: E731
    corrected = tuple(f"{_named(new[key])}, {_score(old[key])} at the training, {_score(new[key])} now"
                      for key in sorted(old.keys() & new.keys()) if _outcome(old[key]) != _outcome(new[key]))
    return ResultChanges(corrected, names(old.keys() - new.keys(), old), names(new.keys() - old.keys(), new))


def trained_games(data_dir: Path, ensemble: "V40Ensemble") -> list[Game]:
    """The games up to the training cutoff with the results the ensemble was trained on.

    The journal only appends rows and every download is kept under its checksum, so both can be read as they were. The
    result numbers the artifact stores prove that the journal is the same one. ValueError or OSError when they do not,
    or when the artifact does not record them.
    """
    provenance = ensemble.metadata.get("provenance") or {}
    references, identifiers = provenance.get("source_manifests"), provenance.get("result_ids")
    moment = ensemble.metadata.get("input_as_of_utc") or ensemble.metadata.get("trained_at_utc")
    if not references or identifiers is None or not moment:
        raise ValueError("the ensemble does not record them")
    moment = utc_datetime(moment)
    day = moment.astimezone(LEAGUE_ZONE).date()
    snapshots = load_references(data_dir, references)
    sources = verify_catalogue(snapshots, min(covered_through(snapshots, SUPPORTED_SEASON), day))
    ledger = read_snapshot(data_dir / CURRENT_OUTPUT / "forecast_ledger.sqlite3", now=moment)
    if [row["result_id"] for row in ledger.results if row["game_date"] < day.isoformat()] != list(identifiers):
        raise ValueError("the journal holds other results for that time than the ensemble records")
    games, _ = finished_games(data_dir, sources, ledger, day)
    return [game for game in games if game.game_date <= ensemble.training_cutoff]


@dataclass(frozen=True, slots=True)
class TrainedResults:
    """The results to replay an ensemble on, and how today's differ from them."""

    games: list[Game]
    changes: ResultChanges = field(default_factory=ResultChanges)
    problem: str = ""  # Why the results of the training could not be rebuilt; then ``games`` holds today's.


def results_of_training(data_dir: Path, ensemble: "V40Ensemble", history: Iterable[Game]) -> TrainedResults:
    now = [game for game in history if game.game_date <= ensemble.training_cutoff]
    try:
        games = trained_games(data_dir, ensemble)
    except (OSError, ValueError, KeyError, TypeError) as error:
        return TrainedResults(now, problem=str(error))
    changes = result_changes(games, now)
    # Without a change today's games are the same ones, in the order every other step uses.
    return TrainedResults(games if changes else now, changes)


def games_to_settle(data_dir: Path, through: date) -> list[str]:
    """The games up to ``through`` without an accepted result now, each with its reason. They cut today's history."""
    return [text for day, text in learning_games(data_dir).waiting if day <= through]


def check_changes(version: str, changes: ResultChanges, to_settle: Callable[[], Sequence[str]] = tuple) -> None:
    """Stop when more was changed since the training than a few corrected scores.

    ``to_settle`` gives the games without an accepted result now. One such game hides every later one, so it is named
    instead of all the games that seem to be missing.
    """
    waiting = to_settle() if changes.missing else ()
    if waiting:
        raise ValueError(
            f"Q1 fit not started: {len(waiting)} {'game' if len(waiting) == 1 else 'games'} from before the training of "
            f"{version} {'has' if len(waiting) == 1 else 'have'} no accepted result now: {_some(waiting, SHOWN)}. Settle "
            "this first, on the Results page or with 10 Resolve Result Conflict, run Daily Update and then start 16 Fit "
            "Q1 Model again")
    if not changes.allowed:
        print(f"Results changed since {version} was trained:", *changes.lines(), sep="\n", flush=True)
        raise ValueError(
            f"Q1 fit stopped before anything was registered: the results differ too much from those {version} was "
            f"trained on. {'. '.join(changes.lines(SHOWN))}. At most {MAX_CORRECTED_GAMES} corrected games are "
            "allowed, and none missing or added. Check the game data first")


def confirm_changes(found: Sequence[tuple[str, ResultChanges, Mapping]], accepted: str) -> list[str]:
    """Name the corrected games of each ensemble with their effect, and stop until this list is confirmed."""
    lines = []
    for version, changes, effect in found:
        if changes:
            lines += [f"{version}: {line}" for line in changes.lines()]
            lines.append(f"{version}: {effect_text(effect)}")
    if not lines:
        return []
    code = confirmation_code(lines)
    print(*lines, sep="\n", flush=True)
    if accepted != code:
        raise ConfirmationNeeded(
            f"Q1 fit not started: results were corrected after the training. {'. '.join(lines)}. The ensemble itself "
            "stays as it was trained; the Q1 model would be fitted on the results of today. To go on, confirm the "
            f"list: in the app under 16 Fit Q1 Model, in the console with --accept {code}", code, lines)
    return lines


def effect_text(effect: Mapping) -> str:
    """What today's results and box scores change in the totals the ensemble was calibrated on."""
    if not effect.get("changed_games") and not effect.get("added_games") and not effect.get("removed_games"):
        return "no effect on the totals it was calibrated on"
    text = (f"with the results and box scores of today {effect['changed_games']} of its {effect['games']} calibration "
            f"totals change, by {effect['mean_abs_total']:.3f} points on average and {effect['max_abs_total']:.3f} at "
            "most")
    moved = effect.get("added_games", 0) + effect.get("removed_games", 0)
    return text + (f"; {moved} games can be compared on one side only" if moved else "")
