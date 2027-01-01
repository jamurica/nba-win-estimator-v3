# Ensemble activation gate protocol (Stage 10, Part B2)

A newly trained ensemble no longer goes live by itself. It is registered as a **Candidate**, journaled beside the live ensemble, and judged once on common prospective games. Only an explicit, dated decision by the maintainer makes it live. This protocol was written and committed before any gate code. It implements the approved decision "a new ensemble never goes live automatically" and the gate proposed in Stage 10 Part A (section A4 of the [recalibration protocol](RECALIBRATION_PROTOCOL.md)).

Nothing here changes how a forecast is computed, priced or stored. The win probability, the total-line prices, the Champion and its promotion gate are unchanged.

## Roles

- **Active ensemble.** The one ensemble that issues the main ensemble forecast, prices the total lines, bases the Q1 B0 model and appears in every ensemble export and page. There is at most one.
- **Candidate.** The newest ensemble registered under this protocol that has never been Active. There is at most one. It is journaled for every fixture beside the Active, from the same update and the same inputs. It never prices a line, never bases a Q1 model and never appears as the main ensemble.

Registry statuses of an ensemble: *Active ensemble*, *Candidate* (counting), *Eligible* (passed, waiting for a decision), *Failed*, *Superseded* (replaced by a newer Candidate before a decision), *Retired* (was Active, then replaced or rolled back), *Earlier* (registered before this protocol and not Active).

## Decisions

Every change of the Active ensemble is an appended, dated registry decision with a reason. Decisions are never rewritten or deleted.

1. **Register** (operation 12, Train Ensemble Candidate). Registers the new artifact with its registration time and `gate: "v1"`. It becomes the Candidate. An earlier Candidate that has no decision becomes *Superseded*; its count is discarded.
2. **Activate** (operation 8, Change Active Model, with the Candidate's version). Allowed only when the Candidate's frozen verdict is *Eligible*, when a Q1 B0 model fitted on the Candidate's base exists (operation 16 fits it), and after a typed confirmation. The previous Active becomes *Retired*.
3. **Roll back** (operation 8, `ROLLBACK SHADOW`). Restores the Active that preceded the last activation, after a typed confirmation and with a reason. Its Q1 model is found by base version (see Q1 pairing).

**Initial Active.** Ensembles registered before this protocol have no registration time. Until the first decision, the Active ensemble is chosen among them by the earlier rule: the newest one whose training cutoff precedes the slate date and that was not rolled back. On the maintainer's data this is `v40-ensemble-20261214-bc9417aa897115b5`. Upgrading writes nothing to the registry and changes no forecast.

**Time.** Every reader resolves the Active and the Candidate as of the moment it reads, by replaying the decisions dated up to then. A forecast issued at a time belongs to the Active of that time.

## Blinding

Before the verdict, only the Candidate's progress is exported and shown: the number of common games, the number of NBA dates, the dropped and stale counts, and *Too early*. No metric of the Candidate reaches an export, a page or a workbook. The Candidate's journal rows are kept apart from the ensemble rows that every view reads.

## Gate sample

- **Start.** S is the later of the Candidate's registration time and the last change of the Active ensemble. Forecasts issued before S do not count. A change of the Active ensemble while a Candidate is counting therefore restarts its count.
- **Common game.** A regular-season game at a home venue with:
  - a prospective forecast of the Active ensemble and one of the Candidate, both issued at or after S and before tip-off; the newest of each is used;
  - both forecasts fresh (built on team box scores through the last completed NBA date);
  - an accepted final result with no open conflict, whose date and teams match the forecasts.
- **Dropped game.** A game with forecasts of both that is postponed, cancelled, moved to another NBA date, or still has no accepted result 72 hours after its forecast tip-off, is dropped and counted. A dropped game never delays the verdict beyond those 72 hours.
- **Stale game.** A game where either forecast was built on stale team box scores is left out and counted.
- **Sample.** Order the common games by tip-off. The sample is every common game on or before the NBA date on which the 300th common game falls, and it extends until it covers at least 20 NBA dates. The verdict waits until every game with forecasts of both on or before that date is settled or dropped.

## Statistic and verdict

For every game in the sample:

- log-loss difference: log loss of the Candidate's home-win probability minus that of the Active (probabilities clipped to [1e-6, 1 − 1e-6]);
- total-error difference: |actual total − Candidate total| − |actual total − Active total|.

The 95% interval of each mean difference is a paired bootstrap that resamples whole NBA dates: 2,000 resamples, seed 2027, two-sided percentile interval. Its upper end is used.

**Pass** when all three hold:

1. the upper end of the log-loss difference is at most **+0.010**;
2. the upper end of the total-error difference is at most **+0.30 points**;
3. the Candidate's mean log loss is not above that of Elo (`p_elo` stored with the Active forecast) on the same games.

Otherwise **Fail**, with every failed condition listed.

**Once.** The gate is evaluated in the first Daily Update after the sample is complete. The verdict and its evidence (games, dates, dropped, stale, means, intervals, Elo log loss, reasons) are appended to the registry and never recomputed.

- *Pass* makes the Candidate *Eligible*. Nothing happens automatically: the maintainer decides whether to activate it.
- *Fail* makes it *Failed*. It stops being journaled, and the Active stays.

**Timeout.** A Candidate without a decision is superseded by the next registration. A Candidate that has not completed its sample by the end of the regular season keeps counting only regular-season games.

## Q1 pairing

The Q1 B0 model records the ensemble version whose replayed residuals it was fitted on (its base). The Q1 model in force is the newest B0 whose ensemble base is the Active ensemble. When the Active is an ensemble, a B0 fitted on another base is never used, also not as a fallback.

- **Before activation**, operation 16 Fit Q1 Model fits the Active base as before and, while the Candidate is Eligible, also the Candidate base. The Candidate's B0 forecasts are not issued.
- **Activation** is refused without a B0 on the Candidate base.
- **Rollback** restores the previous Active and therefore the newest B0 on its base. If no such B0 exists, the rollback is allowed only after a notice that says so: Q1 then has no forecasts and no prices until operation 16 fits a B0 for that base.
- The Q1 Ridge Challenger does not depend on the base. Its gate compares it with the B0 on the Active base.

## Drift warnings

The log-loss drift warning counts only forecasts of the present Active version issued while it was Active. Its count restarts at activation, and it shows *Not enough games* until 100 settled games.

## Older versions

Once a Candidate has journal rows, a version before 4.9.0 would read them as ordinary ensemble forecasts, and its registry code would take the newest registered ensemble, the Candidate, as the live one. Going back to a version before 4.9.0 is then unsafe. Make a backup (operation 9) before the first operation 12 under this protocol.

## Expected pass rate

**Analytic estimate.** In Stage 10 the median 95% half-widths at 300 common games were 0.0062 (log loss) and 0.21 points (total MAE), which correspond to standard errors of about 0.0032 and 0.107. A Candidate exactly as good as the Active passes a limit when its observed mean difference is at most the limit minus the half-width, so with probability about Φ(m / SE − 1.96):

- log loss: Φ(0.010 / 0.0032 − 1.96) ≈ 0.89;
- total MAE: Φ(0.30 / 0.107 − 1.96) ≈ 0.80;
- both: about 0.71 to 0.80, depending on how the two differences are correlated.

The Elo condition lowers this further when the ensemble's lead over Elo is small.

**Simulation.** `nba_win_estimator.ensemble_gate_simulation` (research, read only) measures the same on past seasons:

- Per-game differences F_k − G_k of the development seasons 2020-21 to 2024-25 from the Stage 10 cache (the two recipes of section A4), centred within each season so that the Candidate is as good as the Active on average.
- Every NBA date of a season starts one sample. The gate above is applied exactly as coded, the Elo condition included.
- Reported: the pass share per condition and jointly; the share that fails **only** because of the Elo condition; the pass share when a degradation δ is added (log loss 0 to 0.012, total MAE 0 to 0.4), and the degradation that passes 50% and 20% of the time.
- Optimism check: the spread of non-overlapping sample means compared with the bootstrap standard error.

**Caveats.** Resampling NBA dates ignores correlation within a fortnight, so the intervals are probably too narrow and the pass rate of a worse Candidate too high. The simulation compares two different recipes; a retrain of the same recipe is more correlated with the Active, which raises the pass rate of an equal Candidate and sharpens the detection of a worse one.

The simulated numbers are added below as a dated amendment, after this protocol was committed.

## Amendment 2026-12-23: simulated pass rate

Run `gate_sim-20261223T122630Z` (local research output, not committed) of `nba_win_estimator.ensemble_gate_simulation` on the Stage 10 cache, with Elo replayed by the fixed artifact's settings on the same history. The data folder it read was unchanged afterwards (SHA-256 inventory). 604 gate starts in 2020-21 to 2024-25; every sample held 300 to 313 games on 37 to 44 NBA dates (median 304 games, 41 dates), so about six weeks of regular season.

**Equal Candidate.**

| Condition | Pass share |
|---|---|
| Log-loss upper bound ≤ +0.010 | 94.0% |
| Total-MAE upper bound ≤ +0.30 | 83.9% |
| Candidate log loss ≤ Elo log loss | 92.9% |
| **All three (gate passed)** | **76.2%** |
| Failed only because of the Elo condition | 6.6% |

By season the pass share was 93% (2020-21), 72% (2021-22), 44% (2022-23), 81% (2023-24) and 94% (2024-25). In 2022-23 the total-MAE condition failed most often (48% passed); in 2023-24 every failure came from the Elo condition alone (19% of its starts), because the ensemble led Elo by only about 0.013 log loss that season. The uncentred alternative recipe F_k as Candidate passed 74.7%.

**Worse Candidate.** A degradation added to every game of the equal Candidate:

| Degradation | Pass share 50% at | Pass share 20% at |
|---|---|---|
| Log loss | +0.0034 | +0.0071 |
| Total MAE | +0.12 points | +0.21 points |

A Candidate worse by the full limit (+0.010 log loss or +0.30 points) passed in at most 1% of the starts.

**Optimism check.** Over 19 non-overlapping samples the spread of the sample means was 0.54 times the median bootstrap standard error for log loss, and 1.33 times for total MAE. The date bootstrap is therefore conservative for log loss but too narrow for total MAE, where the difference between the two recipes moves within a season (centring removes only the season mean). This is why some seasons pass much less often than others. The caveat above applies to the total-MAE condition only.

**Reading.** The simulated pass rate of an equal Candidate (76%) is inside the expected 70–80% and close to the analytic estimate. No threshold was changed.

## Amendment 2026-12-23: decisions after the independent review

The maintainer decided these points after the independent review of the gate code. They take precedence over the sections above where they differ.

**Q1 model before the first decision.** Until the first activation or rollback of an ensemble under this protocol, the Q1 B0 model in force follows the earlier rule: the newest B0, whatever its base. Upgrading therefore changes no Q1 forecast, also when the newest B0 was fitted on another ensemble or has no ensemble base. One exception: a B0 fitted on a gate-protocol ensemble that was never Active (a Candidate's base) is never used, so operation 16 with an Eligible Candidate cannot put the Candidate's Q1 model into use before activation. From the first activation or rollback under this protocol, the Q1 model in force is the newest B0 fitted on the Active ensemble, as described under Q1 pairing. A rollback made with the earlier `ROLLBACK SHADOW` rule under v4.9.0 is marked `gate: "v1"` in the registry and counts as such a decision; rollbacks made before v4.9.0 do not.

**Two Q1 models fitted in one run.** When operation 16 fits the Active base and an Eligible Candidate's base in one run, the Candidate's B0 is timed one second before the Active's, so their order is unambiguous and the Active's B0 is the newest.

**Blinding, reworded.** No metric from the Candidate's live forecasts is shown before the verdict. The training run's retrospective comparison and PIT rows are shown from registration, labelled *Training backtest, not gate evidence*. They are written once, at training, and use only games completed before the training date, so before registration; they do not reveal any game of the gate sample, and the verdict is computed mechanically from the live forecasts.

**A pass counts only against its Active.** The verdict records the Active ensemble it was measured against. If the Active changes after the verdict, by any activation or rollback, the pass is no longer valid: the Candidate shows *No longer valid* ("Pass no longer valid: the Active ensemble changed"), is no longer journaled and cannot be activated, even if the same version becomes Active again. A new Candidate is needed. A failed Candidate is never reopened.

**Statuses.** Add *No longer valid* to the ensemble statuses. *Rejected* marks an ensemble removed by the earlier rollback rule; *Retired* an ensemble that was Active under this protocol and was replaced. Operation 8 offers an ensemble only while it is *Eligible*.

**Edge cases found by the review of these changes.** After the first decision, if no ensemble is Active (a rollback with nothing to restore), no Q1 B0 is in force: Q1 is not priced until an ensemble is Active again and 16 has fitted it. A pass that does not record the Active it was measured against is not valid, and an activation built on one is refused.

## Amendment 2026-12-28: what counts, one verdict per season, corrected results

Written before the first Candidate under this protocol was trained, so no live forecast of a Candidate and no gate sample existed. No limit, sample size, interval or statistic changed. The code of v5.4.0 counted differently from this protocol in the three cases of the first section; the code now follows it.

**What the count does in three cases.**

- *The real start of a game.* "Before tip-off" means before the game really began. When the accepted result shows a start earlier than the scheduled one, a forecast issued between the two does not count, and the newest one before the real start is used. A game without any forecast of both ensembles before its real start is dropped.
- *A result after 72 hours.* A game without an accepted result 72 hours after its forecast tip-off is dropped for good. A result that arrives later is stored and used everywhere else, but it does not bring the game back into the count. A pause of more than 72 hours in the Daily Updates therefore drops the games of the last slate before the pause.
- *The day of the start.* The journal stores a forecast only when it differs from the previous one. On the day a Candidate is registered, or the Active changes, the first update repeats the Active's earlier forecast of the day, and nothing new is stored for it. That repeated forecast counts as issued at that update when the Candidate's row of the same update was built on the same inputs and the same schedule. Without this reading the first slate would be lost although both ensembles had forecast it.

**A loss that is not a finite number.** A NaN or an infinite number in any of the five series of losses is a technical fault, not a measurement. It never passes a condition. The update reports the number of such games and gives no verdict, and the registry refuses a verdict whose numbers are not finite. The Candidate keeps its state until the fault is repaired.

**One verdict per season.** One Candidate per season gets a verdict. Another one can be trained in the same season only when the first one failed for a technical reason before its verdict. A second training in a season therefore needs the technical reason as a text, which the registry keeps, and a confirmation: it replaces the Candidate that is counting for good, and the count starts again at zero. After a verdict, Pass or Fail, operation 12 refuses another ensemble until the next season. The reason is multiple testing: an equal Candidate passes about three times in four, and a slightly worse one would pass sooner or later if it could try often enough. The season is that of the NBA date on which operation 12 runs. A Candidate that is still counting when a new season begins keeps its count, and its verdict is the verdict of that new season. Until then a training in the new season may replace it, after a confirmation that names it; the same holds for a Candidate that passed and was not activated.

**A rollback is final for the ensemble it removes.** An ensemble that was Active and was rolled back cannot be activated again: its pass was measured against an Active that has changed since. Together with the rule above, no other ensemble can be activated in that season after a rollback.

**Results corrected after a training.** Operation 16 replays an ensemble on the results it was trained on and compares its stored residuals. Those results are read from the journal as they were at the training. A result corrected since then therefore no longer stops operation 16, and the ensemble itself stays as it was trained. Up to five corrected games are allowed. They are named with their effect and need a confirmation. More than five, or a game that is missing or was added, still stops the operation. This is the rule the training of M5b already has. The Q1 model is fitted on the results of today.

**Pricing after a change.** After an activation or a rollback only the newest forecast of the Active ensemble prices a new total line, and only the Q1 forecast on that ensemble prices a new Q1 line, including every possible lineup. When there is none for the game yet, the entry is not stored and says "Run Daily Update first". Prices stored before the change stay as they are.

**Training backtest rows, corrected.** An earlier section says that a new ensemble shows retrospective rows of its training run from registration on. That holds only for a training that keeps a period apart, as the first ensemble of December 2026 did. Operation 12 fits on every completed game, so its ensembles have no such rows. Nothing about the gate changes.

## Amendment 2027-01-02: the first ensemble of an installation

Written before any installation could use it. No limit, sample size, interval or statistic changed, and nothing changes where an ensemble is or ever was Active.

**The gap.** The gate compares a Candidate with the Active ensemble. On a new installation there is none, so no game ever counts, and the first ensemble stayed a Candidate for good.

**The exception.** When no ensemble is Active and none ever was, the newest registered ensemble has the state *First ensemble*. It becomes Active through operation 8 after the typed `CONFIRM`, with a reason, and as for every activation only when a Q1 B0 model fitted on its base exists (operation 16 fits it). There is nothing to compare it with, so this is no pass: the decision is stored with `exception: "first-ensemble-v1"`, no games and no metric. The pages call it *No gate*.

**What excludes it, for good.** Any ensemble registered before this protocol, any earlier activation and any earlier rollback. So the exception works at most once in an installation. After a rollback of the first ensemble the next one has no Active to be compared with and the exception does not return; a case for the maintainer, not for a rule.

**One verdict per season.** The first ensemble gets no verdict, so it does not use up the verdict of its season. The next Candidate is judged against it by the unchanged gate.

**Older versions.** A version before v5.11.0 reads the decision as an ordinary activation and shows the ensemble as Active.

**Champion, `ROLLBACK`.** Not part of this gate, changed on the same day: a second `ROLLBACK` in a row goes one activation further back or is refused, as v5.10.0 does for the Q1 model. Before, it brought back the model that the first one had removed.
