"""pywebview entry point for the visualization-only 3D hand."""

from __future__ import annotations

import argparse
import sys
from importlib.resources import files

from .bridge import ViewerBridgeClient, ViewerJavascriptApi


def run_viewer(hand: str, bridge_host: str, bridge_port: int, bridge_token: str) -> None:
    if hand not in ("left", "right"):
        raise ValueError("hand must be 'left' or 'right'")

    try:
        import webview
    except ImportError as exc:
        raise RuntimeError(
            "The 3D viewer requires pywebview. Install the project dependencies "
            "with: python -m pip install -e ."
        ) from exc

    entrypoint = files("dexhand_visualizer").joinpath("web", "index.html")
    viewer_url = f"{entrypoint}?hand={hand}"
    title = f"DexHand021 3D - {hand.title()} Hand"
    bridge_client = ViewerBridgeClient(bridge_host, bridge_port, bridge_token)
    initial_state = bridge_client.call("get_state")
    if initial_state.get("hand") != hand:
        raise RuntimeError("The dashboard and viewer hand selections do not match")
    webview.create_window(
        title,
        viewer_url,
        width=1180,
        height=760,
        min_size=(900, 620),
        background_color="#eef1f3",
        js_api=ViewerJavascriptApi(bridge_client),
    )
    try:
        webview.start(http_server=True)
    except Exception as exc:
        raise RuntimeError(
            "Could not start the 3D viewer. Install or repair Microsoft Edge "
            "WebView2 Runtime, then try again."
        ) from exc


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="DexHand021 dashboard-connected 3D viewer")
    parser.add_argument("--hand", choices=("left", "right"), default="left")
    parser.add_argument("--bridge-host")
    parser.add_argument("--bridge-port", type=int)
    parser.add_argument("--bridge-token")
    args = parser.parse_args(argv)
    try:
        if not args.bridge_host or args.bridge_port is None or not args.bridge_token:
            raise RuntimeError("Launch the 3D viewer from the connected Simple Dashboard")
        run_viewer(args.hand, args.bridge_host, args.bridge_port, args.bridge_token)
    except Exception as exc:
        print(f"DexHand 3D viewer error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
