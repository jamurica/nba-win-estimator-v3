"""Start the local app: ``python -m nba_win_estimator.app [--data-dir DIR | --demo] [--port N]``.

The server listens on 127.0.0.1 only and sends no usage statistics. ``--demo`` writes a fictional data set to a
temporary folder and never reads the private data directory.
"""

import argparse
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

from .paths import DATA_DIR_ENV, DEMO_ENV

MAIN = Path(__file__).resolve().parent / "main.py"


def server_arguments(port: int) -> list[str]:
    """Local-only, headless, no telemetry."""
    return ["--server.address", "127.0.0.1", "--server.port", str(port), "--server.headless", "true",
            "--browser.gatherUsageStats", "false", "--global.developmentMode", "false"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m nba_win_estimator.app", description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--data-dir", type=Path, default=Path("data"), help="The private data directory (default data).")
    source.add_argument("--demo", action="store_true", help="Show a fictional data set instead of private data.")
    parser.add_argument("--port", type=int, default=8501)
    args = parser.parse_args(argv)
    try:
        from streamlit.web import cli
    except ImportError:
        print("The app needs the optional app dependencies: pip install -e .[app,ensemble]", file=sys.stderr)
        return 2
    if args.demo:
        from .demo import write_demo

        folder = Path(tempfile.mkdtemp(prefix="nba_app_demo_"))
        atexit.register(shutil.rmtree, folder, ignore_errors=True)
        write_demo(folder)
        os.environ.update({DATA_DIR_ENV: str(folder), DEMO_ENV: "1"})
    else:
        data_dir = args.data_dir.resolve()
        if not (data_dir / "exports" / "current").is_dir():
            # Only a copied backup or saved inputs, for example. The app has to start, because the input source is
            # chosen there and the launcher waits for that choice.
            if not any((data_dir / name).is_dir() for name in ("inputs", "backups")):
                print(f"No exports under {data_dir}. Run Daily Update first, or start with --demo.", file=sys.stderr)
                return 2
            (data_dir / "exports" / "current").mkdir(parents=True)
        os.environ.update({DATA_DIR_ENV: str(data_dir), DEMO_ENV: "0"})
    print(f"Open http://127.0.0.1:{args.port} in a browser. Press Ctrl+C here to stop the app.")
    sys.argv = ["streamlit", "run", str(MAIN), *server_arguments(args.port)]
    return cli.main()


if __name__ == "__main__":
    sys.exit(main())
