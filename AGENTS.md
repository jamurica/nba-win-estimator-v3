# Repository guide

Write code, comments, public documentation, and workbook tabs in English. Keep private project reports in `reports_local/` and use Polish there.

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
