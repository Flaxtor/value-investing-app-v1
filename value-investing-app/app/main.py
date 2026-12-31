from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from .demo_data import install_synthetic_demo, load_universe
from .external_config import EXTERNAL_SERVICES
from .storage import Store
from .ui import MainWindow


BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
ROOT = BUNDLE_ROOT
DATA_DIR = Path(
    os.environ.get(
        "APP_DATA_DIR",
        str(Path(sys.executable).resolve().parent / "data")
        if getattr(sys, "frozen", False)
        else str(ROOT / "data"),
    )
)


def main() -> int:
    universe = load_universe(ROOT / "config" / "universe.json")
    store = Store(DATA_DIR / "research.sqlite3")
    install_synthetic_demo(store, universe)

    app = QApplication(sys.argv)
    app.setApplicationName("AIVA - AI for Value Investing")
    window = MainWindow(
        store,
        universe,
        EXTERNAL_SERVICES.mcp_servers,
        EXTERNAL_SERVICES.mcp_scopes,
    )
    window.showMaximized()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
