"""Launcher for DexHand GUIs."""

from __future__ import annotations

import argparse

from dexhand_gui_expert import DexHandDashboard


def main() -> None:
    parser = argparse.ArgumentParser(description="DexHand021 GUI launcher")
    parser.add_argument(
        "--mode",
        choices=("expert", "simple"),
        default="expert",
        help="GUI mode to launch",
    )
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="Use software-only simulated DexHand controller",
    )
    args = parser.parse_args()

    if args.mode == "simple":
        from dexhand_gui_simple import DexHandSimpleDashboard

        app = DexHandSimpleDashboard(simulate=args.simulate)
    else:
        app = DexHandDashboard(simulate=args.simulate)
    app.mainloop()


if __name__ == "__main__":
    main()
