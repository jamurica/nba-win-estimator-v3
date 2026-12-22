# Repository guide

## Working agreement

### Stop and ask

Methodology is the maintainer's decision. Pause, explain what you found, give the options and your recommendation, before you:

- change, add or remove an evaluation metric, its definition or its aggregation;
- change training, calibration or test periods, the chronological protocol, cutoffs or the eligible cohort;
- change selection rules, hyperparameter grids, shrinkage priors, tier thresholds, default odds, promotion thresholds, or which model is the Champion;
- use target-game information as a feature beyond the agreed absence buckets;
- add a data source or change how sources are reconciled;
- see results that contradict earlier research phases or look suspicious, such as possible leakage or large unexplained jumps.

### Irreversible actions

Never do these without asking: delete or overwrite anything in `data/` or `outputs/` (write new files instead), rewrite git history, drop or rewrite SQLite tables, restore a database backup, or run any `git push`.

### Language

- Everything committed to the repository is in English: code, comments, documentation, guides, CHANGELOG, README, workbook text, test names and commit messages.
- Local, git-ignored reports and notes in `reports_local/` are written in Polish and English: one file per language with the same content (`*_PL.md` and `*_EN.md`), or one file with an English section followed by a Polish section.

### App guide

- Every change a user can see in the app updates `docs/USER_GUIDE_APP.md` in the same branch. This covers pages, columns, inputs, operations, notes and start-up.
- When a screen changed, refresh its screenshots in the guide, taken on the Demo data (`--demo`), never on private data.
- Update the local Polish translation `reports_local/USER_GUIDE_APP_PL.md` (git-ignored) to match.
- A change with no visible effect needs no guide update.
- Keep `docs/MAINTENANCE_GUIDE.md` current in the same branch when operations, thresholds, settings, defaults, file locations or pages change, and update the local Polish translation `reports_local/MAINTENANCE_GUIDE_PL.md` (git-ignored) to match.

## Data and models

- Keep downloaded inputs, intermediate data, and exports under `data/`. Record the source, usage terms, version, checksum, and extraction date for each input snapshot.
- Use explicit team identifiers and retain source provenance. Define the signed point margin as home points minus away points.
- Build pregame features from information available at the forecast cutoff. When a source provides only dates, build the entire day's features before processing any result from that date.
- Fit transforms, models, and calibrators on earlier observations. Follow the evaluation protocol in [Methodology](docs/METHODOLOGY.md) and keep the held-out period for the final assessment.

## Excel

- Keep the original workbook under `legacy/`. Inspect it read-only and use disposable copies for native Excel save tests.
- Check the source and purpose of external connections before any refresh. Compare queries, connections, pivot tables, and the data model after changes to an integrated copy.
- Keep published workbook content and sample data suitable for redistribution. Use synthetic fixtures for automated tests that need a spreadsheet input.

## Checks and commits

- Run `python -m ruff check src tests` and `python -m pytest -m "not excel_com"` after installing the development dependencies. The `excel_com` tests require Windows, desktop Excel, and a COM-capable session.
- Stage named files and review the staged diff for private files. Follow the maintainer's approval workflow for commits and publication.
