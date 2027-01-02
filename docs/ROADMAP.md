# Roadmap

What is decided, in order of time. Ideas that nobody has decided stand apart at the end. Written on 1 January 2027.

## This season

| When | What | Who decides, and how |
|---|---|---|
| **10 to 24 February 2027** | Train the ensemble with five members. The new one, M5b, follows each team from game to game. Until it has passed its test it is a *Candidate*: it forecasts beside the active ensemble and is used for nothing. [Checklist](MAINTENANCE_GUIDE.md#february-the-five-member-candidate) | The maintainer starts it |
| **About the beginning of April 2027** | The one verdict of the gate, after 300 common new games. There is one verdict per season, and it is never repeated. [Gate protocol](ENSEMBLE_GATE_PROTOCOL.md) | The rule gives the verdict; the maintainer activates the ensemble or does not |
| **12 to 18 April 2027** | Download the odds histories again, in the first week after the regular season, with the maintainer's own script, on an evening without other fetches. Then score the regular season from 1 January 2027 once: the gap to Pinnacle, and the weight of our first-quarter forecast. [Protocol](APRIL_2027_PROTOCOL.md) · [Steps](MAINTENANCE_GUIDE.md#april-the-odds-histories) | The maintainer downloads; the rule that is already written decides, also about the Q1 chances of 2027–28 |
| **By 1 July 2027** | Everything that trains or fits for this season. After that date only backups, rebuilds and evaluations run. [Season calendar](MAINTENANCE_GUIDE.md#5-season-calendar) | The maintainer |

## After the season

A review of what the season showed. Each point gets a protocol before any result is looked at. Nothing below changes a forecast of 2026–27.

- **Margin and total corrected for missing players.** A candidate for the model of 2027–28. In the player-value study the two corrections helped the margin and the total, but not the win chance that the study was about. [Player value](PLAYER_VALUE_PROTOCOL.md)
- **Known returns.** What to do with a player who comes back after a long absence. Today his first game back gets a warning, and when he played many minutes before, every first-quarter line of that game is graded PASS.
- **The level of player scoring.** In the clean test on 2026–27 the forecasts of player points were about 0.4 points too high. Why, and what should follow the league's level. [Player statistics](METHODOLOGY.md#player-props-stage-8b-stopped)
- **The record of the test bets,** read by the rules that were fixed before the first one. [Rare situations and the winner test](RARE_SITUATIONS_PROTOCOL.md)
- **The readings of the closing lines:** whether lines move toward the model's side before tipoff. [Closing line value](METHODOLOGY.md#closing-line-value)

## Before October 2027

- **The calendar of the 2027–28 season** in the code: first and last day, cup final, play-in, playoffs and games on neutral courts. Without it the program refuses the new season.

## Ideas, not decided

- A public Demo with invented data that opens in the browser without an installation. The folder `public_demo/` is prepared for it; nothing is published.
- Any other change of a model, a rule or a data source. It starts with a question and a protocol, not with code.
