"""Where the app finds the exports, the journal and the backups of one data directory."""

import os
from dataclasses import dataclass
from pathlib import Path

DATA_DIR_ENV = "NBA_APP_DATA_DIR"
DEMO_ENV = "NBA_APP_DEMO"
CURRENT = Path("exports") / "current"


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Every location the app reads, built from one data directory."""

    data_dir: Path
    demo: bool = False

    @property
    def exports(self) -> Path:
        return self.data_dir / CURRENT

    @property
    def journal(self) -> Path:
        return self.exports / "forecast_ledger.sqlite3"

    @property
    def holdout(self) -> Path:
        return self.data_dir / "exports" / "v31" / "holdout"

    @property
    def backups(self) -> Path:
        return self.data_dir / "backups"

    @property
    def launcher_lock(self) -> Path:
        return self.exports / "launcher.lock"

    def export(self, name: str) -> Path:
        return self.exports / name


def from_environment(default: Path = Path("data")) -> AppPaths:
    """The data directory chosen by the start command, or ``data`` under the working directory."""
    return AppPaths(Path(os.environ.get(DATA_DIR_ENV) or default).resolve(), demo=os.environ.get(DEMO_ENV) == "1")
