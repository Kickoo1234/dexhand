"""Command-line interface for the DexHand021 wrapper."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Iterable, Optional

from dexhand_protocol import (
    CANFD_BRS,
    CanFdFrame,
    FEEDBACK_MODES,
    format_frame,
    format_firmware_version,
    print_firmware_versions,
)
from dexhand_transport import (
    DexHandCanFd,
    ZCAN_USBCANFD_200U,
    RECV_MERGE_ENABLED,
    default_dll_path,
    scan_known_devices,
)


def parse_canfd_frame(text: str) -> CanFdFrame:
    """Parse CAN-FD frames as CAN_ID:HEX_BYTES, e.g. 0x123:01 02 03."""
    if ":" not in text:
        raise argparse.ArgumentTypeError("frame must look like CAN_ID:HEX_BYTES")
    can_id_text, data_text = text.split(":", 1)
    try:
        can_id = int(can_id_text, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid CAN ID: {can_id_text}") from exc

    compact = data_text.replace(" ", "").replace("_", "").replace("-", "")
    if len(compact) % 2:
        raise argparse.ArgumentTypeError("hex byte data must have an even length")
    try:
        data = bytes.fromhex(compact)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid hex byte data: {data_text}") from exc
    return CanFdFrame(can_id=can_id, data=data)


def parse_args(argv: Optional[Iterable[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DexHand021 ZLG CAN-FD wrapper")
    parser.add_argument(
        "--dll",
        default=str(default_dll_path()),
        help="Path to zlgcan.dll from the original DexHand package",
    )
    parser.add_argument("--device-type", type=int, default=ZCAN_USBCANFD_200U)
    parser.add_argument("--device-index", type=int, default=0)
    parser.add_argument("--channel", type=int, default=0)
    parser.add_argument(
        "--tx-flags",
        type=lambda value: int(value, 0),
        default=CANFD_BRS,
        help="CAN-FD TX flags for wrapper-generated frames, e.g. 0 or 0x01",
    )
    parser.add_argument(
        "--transmit-type",
        type=lambda value: int(value, 0),
        default=0,
        help="ZLG transmit_type for generated frames, e.g. 0 normal, 2 self-test",
    )
    parser.add_argument(
        "--tx-timeout-ms",
        type=int,
        default=None,
        help="Optional ZLG channel TX timeout in milliseconds",
    )
    parser.add_argument(
        "--recv-merge",
        choices=["0", "1"],
        default=RECV_MERGE_ENABLED,
        help="Set ZLG device receive-merge mode",
    )
    parser.add_argument("--verbose", action="store_true")

    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("scan", help="Try opening known ZLG USB CAN-FD adapters")

    listen = subparsers.add_parser("listen", help="Open channel and log received frames")
    listen.add_argument("--seconds", type=float, default=10.0)

    firmware = subparsers.add_parser(
        "read-firmware",
        help="Read firmware versions from DexHand boards",
    )
    firmware.add_argument("--hand", choices=["left", "right", "both"], default="both")
    firmware.add_argument(
        "--timeout",
        type=float,
        default=0.1,
        help="Seconds to wait for each board's firmware response",
    )

    feedback = subparsers.add_parser(
        "enable-feedback",
        help="Configure sensor/motion feedback mode for a hand",
    )
    feedback.add_argument("--hand", choices=["left", "right"], required=True)
    feedback.add_argument(
        "--mode",
        choices=sorted(FEEDBACK_MODES),
        default="periodic",
    )
    feedback.add_argument("--period-ms", type=int, default=100)
    feedback.add_argument(
        "--disable",
        action="store_true",
        help="Send config with enable byte set to 0",
    )
    feedback.add_argument("--timeout", type=float, default=0.1)

    probe = subparsers.add_parser("probe", help="Read-only DexHand connection probe")
    probe.add_argument("--seconds", type=float, default=3.0)
    probe.add_argument(
        "--probe-frame",
        action="append",
        type=parse_canfd_frame,
        default=[],
        help="Optional raw CAN-FD probe frame as CAN_ID:HEX_BYTES",
    )
    probe.add_argument("--repeat", type=int, default=1)
    probe.add_argument("--tx-gap", type=float, default=0.05)
    probe.add_argument(
        "--passive",
        action="store_true",
        help="Only listen; do not send firmware read probes",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Iterable[str]] = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    dll_path = Path(args.dll)
    if args.command == "scan":
        scan_known_devices(dll_path)
        return 0

    hand = DexHandCanFd(
        dll_path=dll_path,
        device_type=args.device_type,
        device_index=args.device_index,
        channel_index=args.channel,
        tx_flags=args.tx_flags,
        transmit_type=args.transmit_type,
        tx_timeout_ms=args.tx_timeout_ms,
        recv_merge=args.recv_merge,
    )
    try:
        hand.open()
        if args.command == "listen":
            hand.listen(seconds=args.seconds)
        elif args.command == "read-firmware":
            versions, frames = hand.read_firmware_versions(
                args.hand,
                timeout_seconds=args.timeout,
            )
            print_firmware_versions(versions)
            print(f"frames_seen={len(frames)}")
        elif args.command == "enable-feedback":
            results = hand.set_feedback_mode(
                hand=args.hand,
                mode=args.mode,
                period_ms=args.period_ms,
                enable=not args.disable,
                timeout_seconds=args.timeout,
            )
            for result in results:
                status = "ack" if result.acknowledged else "no_ack"
                response = format_frame(result.response) if result.response else ""
                print(f"board=0x{result.board_id:02X} status={status} {response}")
        elif args.command == "probe":
            result = hand.probe_hand(
                seconds=args.seconds,
                tx_frames=args.probe_frame,
                repeat=args.repeat,
                tx_gap_seconds=args.tx_gap,
                passive=args.passive,
            )
            print(f"hand_available={result.hand_available}")
            print(f"frames_seen={result.frames_seen}")
            print(
                "unique_can_ids="
                + ",".join(f"0x{can_id:08X}" for can_id in result.unique_can_ids)
            )
            print(f"probable_hand={result.probable_hand or 'unknown'}")
            print_firmware_versions(result.firmware_versions)
    finally:
        hand.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
