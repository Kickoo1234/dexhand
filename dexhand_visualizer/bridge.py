"""Authenticated localhost RPC used by the dashboard-owned 3D viewer."""

from __future__ import annotations

import hmac
import json
import secrets
import socket
import socketserver
import threading
from collections.abc import Callable
from typing import Any


MAX_REQUEST_BYTES = 64 * 1024


class ViewerBridgeError(RuntimeError):
    """Raised when the dashboard/viewer bridge cannot complete a request."""


class _BridgeServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, handler: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        self.token = secrets.token_hex(32)
        self.dispatch = handler
        super().__init__(("127.0.0.1", 0), _BridgeRequestHandler)


class _BridgeRequestHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        try:
            raw = self.rfile.readline(MAX_REQUEST_BYTES + 1)
            if not raw or len(raw) > MAX_REQUEST_BYTES:
                raise ViewerBridgeError("Invalid viewer bridge request size")
            request = json.loads(raw.decode("utf-8"))
            supplied_token = str(request.pop("token", ""))
            if not hmac.compare_digest(supplied_token, self.server.token):  # type: ignore[attr-defined]
                raise ViewerBridgeError("Viewer bridge authentication failed")
            result = self.server.dispatch(request)  # type: ignore[attr-defined]
            response = {"ok": True, "result": result}
        except Exception as exc:
            response = {"ok": False, "error": str(exc)}
        self.wfile.write(json.dumps(response, separators=(",", ":")).encode("utf-8") + b"\n")


class ViewerBridgeServer:
    """Small authenticated RPC server bound only to the loopback interface."""

    def __init__(self, handler: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        self._server = _BridgeServer(handler)
        self._thread: threading.Thread | None = None

    @property
    def host(self) -> str:
        return str(self._server.server_address[0])

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    @property
    def token(self) -> str:
        return self._server.token

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="DexHandViewerBridge",
            daemon=True,
        )
        self._thread.start()

    def close(self) -> None:
        if self._thread is None:
            self._server.server_close()
            return
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=1.0)
        self._thread = None


class ViewerBridgeClient:
    """Synchronous client used behind pywebview's asynchronous JavaScript API."""

    def __init__(self, host: str, port: int, token: str, timeout_seconds: float = 1.0) -> None:
        if host != "127.0.0.1":
            raise ValueError("The viewer bridge must use the IPv4 loopback address")
        self.host = host
        self.port = int(port)
        self.token = token
        self.timeout_seconds = timeout_seconds

    def call(self, method: str, **params: Any) -> dict[str, Any]:
        request = {"token": self.token, "method": method, "params": params}
        payload = json.dumps(request, separators=(",", ":")).encode("utf-8") + b"\n"
        try:
            with socket.create_connection(
                (self.host, self.port), timeout=self.timeout_seconds
            ) as connection:
                connection.settimeout(self.timeout_seconds)
                connection.sendall(payload)
                with connection.makefile("rb") as response_file:
                    raw = response_file.readline(MAX_REQUEST_BYTES + 1)
        except OSError as exc:
            raise ViewerBridgeError(f"Dashboard bridge unavailable: {exc}") from exc
        if not raw or len(raw) > MAX_REQUEST_BYTES:
            raise ViewerBridgeError("Dashboard bridge returned an invalid response")
        response = json.loads(raw.decode("utf-8"))
        if not response.get("ok"):
            raise ViewerBridgeError(str(response.get("error", "Viewer bridge request failed")))
        result = response.get("result")
        if not isinstance(result, dict):
            raise ViewerBridgeError("Dashboard bridge returned an invalid result")
        return result


class ViewerJavascriptApi:
    """Methods exposed as ``window.pywebview.api`` inside the viewer."""

    def __init__(self, client: ViewerBridgeClient) -> None:
        self._client = client

    def get_state(self) -> dict[str, Any]:
        return self._client.call("get_state")

    def begin_drag(self, joint: str, sequence: int) -> dict[str, Any]:
        return self._client.call("begin_drag", joint=joint, sequence=sequence)

    def update_drag(self, joint: str, target_deg: float, sequence: int) -> dict[str, Any]:
        return self._client.call(
            "update_drag", joint=joint, target_deg=target_deg, sequence=sequence
        )

    def end_drag(self, joint: str, target_deg: float, sequence: int) -> dict[str, Any]:
        return self._client.call(
            "end_drag", joint=joint, target_deg=target_deg, sequence=sequence
        )

    def cancel_drag(self, joint: str, sequence: int) -> dict[str, Any]:
        return self._client.call("cancel_drag", joint=joint, sequence=sequence)

    def stage_target(self, joint: str, target_deg: float) -> dict[str, Any]:
        return self._client.call("stage_target", joint=joint, target_deg=target_deg)

    def remove_staged_target(self, joint: str) -> dict[str, Any]:
        return self._client.call("remove_staged_target", joint=joint)

    def clear_staged_action(self) -> dict[str, Any]:
        return self._client.call("clear_staged_action")

    def run_staged_action(self) -> dict[str, Any]:
        return self._client.call("run_staged_action")

    def stop_staged_action(self) -> dict[str, Any]:
        return self._client.call("stop_staged_action")
