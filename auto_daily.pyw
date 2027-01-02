"""What the Windows task of "Daily Update by itself" starts, without a window. See docs/MAINTENANCE_GUIDE.md.

It does nothing unless the setting is on. By hand it is not needed: Daily Update has its button in the app.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from nba_win_estimator.auto_daily import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
