"""ZLG CAN-FD transport for DexHand021."""

from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
from ctypes import byref, c_char_p, c_uint, c_ubyte, c_uint64, c_void_p
from pathlib import Path
from typing import Iterable, Optional

from dexhand_protocol import (
    CANFD_BRS,
    CANFD_ABIT_1M,
    CANFD_DBIT_5M,
    CANFD_STANDARD_ISO,
    CLEAR_ERROR_COMMAND,
    COMMAND_READ,
    CONFIG_COMMAND_BASE,
    CONFIG_RESPONSE_BASE,
    FEEDBACK_CONFIG_COMMAND,
    FEEDBACK_CONFIG_PREFIX,
    FEEDBACK_MODES,
    HandProbeResult,
    CanFdFrame,
    ClearErrorResult,
    FeedbackConfigResult,
    INTERNAL_RESISTANCE_ENABLED,
    MEMORY_ADDRESS_FIRMWARE_VERSION,
    RECV_MERGE_ENABLED,
    TYPE_CANFD,
    board_ids_for_hand,
    describe_frame,
    flatten_board_ids,
    format_frame,
    infer_hand_side,
)

LOGGER = logging.getLogger("dexhand")
_DLL_DIRECTORY_HANDLES: dict[str, object] = {}
_PATH_DIRECTORIES_ADDED: set[str] = set()

# Device types observed in DexHand.exe, its saved admin-conf.xml, and ZLG examples.
ZCAN_USBCANFD_200U = 41
ZCAN_USBCANFD_100U = 42
ZCAN_USBCANFD_400U = 43
ZCAN_USBCANFD_800U = 59

LOAD_WITH_ALTERED_SEARCH_PATH = 0x00000008


def default_dll_path() -> Path:
    return Path(__file__).resolve().parent / "dep" / "zlgcan.dll"


class ZCANException(RuntimeError):
    """Raised when a ZLG CAN operation fails."""


class ZCAN_CHANNEL_INIT_CONFIG_CANFD(ctypes.Structure):
    _fields_ = [
        ("acc_code", c_uint),
        ("acc_mask", c_uint),
        ("abit_timing", c_uint),
        ("dbit_timing", c_uint),
        ("brp", c_uint),
        ("filter", c_ubyte),
        ("mode", c_ubyte),
        ("pad", c_ubyte * 2),
        ("res", c_uint),
    ]


class ZCAN_CHANNEL_INIT_CONFIG_UNION(ctypes.Union):
    _fields_ = [("canfd", ZCAN_CHANNEL_INIT_CONFIG_CANFD)]


class ZCAN_CHANNEL_INIT_CONFIG(ctypes.Structure):
    _fields_ = [
        ("can_type", c_uint),
        ("config", ZCAN_CHANNEL_INIT_CONFIG_UNION),
    ]


class ZCAN_CANFD_FRAME(ctypes.Structure):
    _fields_ = [
        ("can_id", c_uint),
        ("len", c_ubyte),
        ("flags", c_ubyte),
        ("__res0", c_ubyte),
        ("__res1", c_ubyte),
        ("data", c_ubyte * 64),
    ]


class ZCAN_TransmitFD_Data(ctypes.Structure):
    _fields_ = [
        ("frame", ZCAN_CANFD_FRAME),
        ("transmit_type", c_uint),
    ]


class ZCAN_ReceiveFD_Data(ctypes.Structure):
    _fields_ = [
        ("frame", ZCAN_CANFD_FRAME),
        ("timestamp", c_uint64),
    ]


class ZCAN_CHANNEL_ERR_INFO(ctypes.Structure):
    _fields_ = [
        ("error_code", c_uint),
        ("passive_ErrData", c_ubyte * 3),
        ("arLost_ErrData", c_ubyte),
    ]


class ZCAN_CHANNEL_STATUS(ctypes.Structure):
    _fields_ = [
        ("errInterrupt", c_ubyte),
        ("regMode", c_ubyte),
        ("regStatus", c_ubyte),
        ("regALCapture", c_ubyte),
        ("regECCapture", c_ubyte),
        ("regEWLimit", c_ubyte),
        ("regRECounter", c_ubyte),
        ("regTECounter", c_ubyte),
        ("reserved", c_uint),
    ]


EXPECTED_CANFD_FRAME_SIZE = 72
EXPECTED_TX_FD_SIZE = 76
EXPECTED_RX_FD_SIZE = 80
EXPECTED_RX_TIMESTAMP_OFFSET = 72


def _assert_ctypes_layout() -> None:
    checks = (
        ("ZCAN_CANFD_FRAME", ctypes.sizeof(ZCAN_CANFD_FRAME), EXPECTED_CANFD_FRAME_SIZE),
        ("ZCAN_TransmitFD_Data", ctypes.sizeof(ZCAN_TransmitFD_Data), EXPECTED_TX_FD_SIZE),
        ("ZCAN_ReceiveFD_Data", ctypes.sizeof(ZCAN_ReceiveFD_Data), EXPECTED_RX_FD_SIZE),
        (
            "ZCAN_ReceiveFD_Data.timestamp.offset",
            ZCAN_ReceiveFD_Data.timestamp.offset,
            EXPECTED_RX_TIMESTAMP_OFFSET,
        ),
    )
    for name, actual, expected in checks:
        if actual != expected:
            raise ZCANException(
                f"Unexpected ctypes layout for {name}: got {actual}, expected {expected}"
            )


_assert_ctypes_layout()



class ZCANLibrary:
    """Small ctypes facade around zlgcan.dll."""

    def __init__(self, dll_path: Path | str) -> None:
        self.dll_path = Path(dll_path).resolve()
        if not self.dll_path.exists():
            raise ZCANException(f"zlgcan.dll not found: {self.dll_path}")
        self._dll_directory_handles = self._add_dependency_directories()
        try:
            self.dll = ctypes.WinDLL(
                str(self.dll_path),
                winmode=LOAD_WITH_ALTERED_SEARCH_PATH,
            )
        except FileNotFoundError as exc:
            raise ZCANException(
                "Could not load zlgcan.dll or one of its dependencies. "
                "The bundled zlgcan.dll directly depends on the Microsoft "
                "Visual C++ 2013 x64 runtime DLLs MSVCR120.dll and MSVCP120.dll. "
                "Install the Microsoft Visual C++ 2013 Redistributable (x64), "
                "or place those runtime DLLs where Windows can find them. "
                f"Attempted path: {self.dll_path}"
            ) from exc
        self._bind()

    def _add_dependency_directories(self) -> list[object]:
        directories = [
            self.dll_path.parent,
            self.dll_path.parent / "kerneldlls",
        ]
        handles: list[object] = []
        for directory in directories:
            if not directory.exists():
                continue
            directory_key = str(directory.resolve())
            if hasattr(os, "add_dll_directory"):
                handle = _DLL_DIRECTORY_HANDLES.get(directory_key)
                if handle is None:
                    handle = os.add_dll_directory(directory_key)
                    _DLL_DIRECTORY_HANDLES[directory_key] = handle
                handles.append(handle)
            elif directory_key not in _PATH_DIRECTORIES_ADDED:
                os.environ["PATH"] = directory_key + os.pathsep + os.environ.get("PATH", "")
                _PATH_DIRECTORIES_ADDED.add(directory_key)
        return handles

    def _bind(self) -> None:
        LOGGER.debug(
            "ctypes sizes: canfd_frame=%s tx_fd=%s rx_fd=%s rx_timestamp_offset=%s",
            ctypes.sizeof(ZCAN_CANFD_FRAME),
            ctypes.sizeof(ZCAN_TransmitFD_Data),
            ctypes.sizeof(ZCAN_ReceiveFD_Data),
            ZCAN_ReceiveFD_Data.timestamp.offset,
        )

        self.dll.ZCAN_OpenDevice.argtypes = [c_uint, c_uint, c_uint]
        self.dll.ZCAN_OpenDevice.restype = c_void_p

        self.dll.ZCAN_CloseDevice.argtypes = [c_void_p]
        self.dll.ZCAN_CloseDevice.restype = c_uint

        self.dll.ZCAN_InitCAN.argtypes = [
            c_void_p,
            c_uint,
            ctypes.POINTER(ZCAN_CHANNEL_INIT_CONFIG),
        ]
        self.dll.ZCAN_InitCAN.restype = c_void_p

        self.dll.ZCAN_StartCAN.argtypes = [c_void_p]
        self.dll.ZCAN_StartCAN.restype = c_uint

        self.dll.ZCAN_ResetCAN.argtypes = [c_void_p]
        self.dll.ZCAN_ResetCAN.restype = c_uint

        self.dll.ZCAN_GetReceiveNum.argtypes = [c_void_p, c_uint]
        self.dll.ZCAN_GetReceiveNum.restype = c_uint

        self.dll.ZCAN_TransmitFD.argtypes = [
            c_void_p,
            ctypes.POINTER(ZCAN_TransmitFD_Data),
            c_uint,
        ]
        self.dll.ZCAN_TransmitFD.restype = c_uint

        self.dll.ZCAN_ReceiveFD.argtypes = [
            c_void_p,
            ctypes.POINTER(ZCAN_ReceiveFD_Data),
            c_uint,
            c_uint,
        ]
        self.dll.ZCAN_ReceiveFD.restype = c_uint

        self.dll.ZCAN_SetValue.argtypes = [c_void_p, c_char_p, c_char_p]
        self.dll.ZCAN_SetValue.restype = c_uint

        if hasattr(self.dll, "ZCAN_ReadChannelErrInfo"):
            self.dll.ZCAN_ReadChannelErrInfo.argtypes = [
                c_void_p,
                ctypes.POINTER(ZCAN_CHANNEL_ERR_INFO),
            ]
            self.dll.ZCAN_ReadChannelErrInfo.restype = c_uint

        if hasattr(self.dll, "ZCAN_ReadChannelStatus"):
            self.dll.ZCAN_ReadChannelStatus.argtypes = [
                c_void_p,
                ctypes.POINTER(ZCAN_CHANNEL_STATUS),
            ]
            self.dll.ZCAN_ReadChannelStatus.restype = c_uint

        # Available in the bundled DLL; useful when present, nonessential.
        if hasattr(self.dll, "ZCAN_GetAvailableDevices"):
            self.dll.ZCAN_GetAvailableDevices.argtypes = [c_uint, c_void_p]
            self.dll.ZCAN_GetAvailableDevices.restype = c_uint

    def set_value(self, handle: c_void_p, path: str, value: str) -> None:
        result = self.dll.ZCAN_SetValue(
            handle,
            path.encode("ascii"),
            value.encode("ascii"),
        )
        if result != 1:
            raise ZCANException(f"ZCAN_SetValue failed: {path}={value}")


class DexHandCanFd:
    """Connection-oriented wrapper for DexHand over a ZLG CAN-FD adapter."""

    def __init__(
        self,
        dll_path: Path | str,
        device_type: int = ZCAN_USBCANFD_200U,
        device_index: int = 0,
        channel_index: int = 0,
        tx_flags: int = CANFD_BRS,
        transmit_type: int = 0,
        tx_timeout_ms: Optional[int] = None,
        recv_merge: str = RECV_MERGE_ENABLED,
    ) -> None:
        self.zcan = ZCANLibrary(dll_path)
        self.device_type = device_type
        self.device_index = device_index
        self.channel_index = channel_index
        self.tx_flags = tx_flags
        self.transmit_type = transmit_type
        self.tx_timeout_ms = tx_timeout_ms
        self.recv_merge = recv_merge
        self.device_handle: Optional[c_void_p] = None
        self.channel_handle: Optional[c_void_p] = None
        self._io_lock = threading.RLock()

    def open(self) -> None:
        LOGGER.info(
            "Opening ZLG device type=%s index=%s channel=%s",
            self.device_type,
            self.device_index,
            self.channel_index,
        )
        handle = self.zcan.dll.ZCAN_OpenDevice(self.device_type, self.device_index, 0)
        if not handle:
            raise ZCANException(
                "ZCAN_OpenDevice failed. Check adapter model, driver, index, and cabling."
            )
        self.device_handle = handle
        self._configure_device()
        self._init_channel()
        result = self.zcan.dll.ZCAN_StartCAN(self.channel_handle)
        if result != 1:
            raise ZCANException("ZCAN_StartCAN failed")
        LOGGER.info("CAN-FD channel started")

    def close(self) -> None:
        if self.channel_handle:
            self.zcan.dll.ZCAN_ResetCAN(self.channel_handle)
            self.channel_handle = None
        if self.device_handle:
            self.zcan.dll.ZCAN_CloseDevice(self.device_handle)
            self.device_handle = None
        LOGGER.info("Closed CAN-FD connection")

    def _configure_device(self) -> None:
        if not self.device_handle:
            raise ZCANException("Device is not open")

        prefix = f"{self.channel_index}"
        settings = [
            (f"{prefix}/canfd_abit_baud_rate", CANFD_ABIT_1M),
            (f"{prefix}/canfd_dbit_baud_rate", CANFD_DBIT_5M),
            (f"{prefix}/canfd_standard", CANFD_STANDARD_ISO),
            (f"{prefix}/set_device_recv_merge", self.recv_merge),
            (f"{prefix}/initenal_resistance", INTERNAL_RESISTANCE_ENABLED),
            (f"{prefix}/filter_clear", "0"),
        ]
        if self.tx_timeout_ms is not None:
            settings.append((f"{prefix}/tx_timeout", str(self.tx_timeout_ms)))

        for path, value in settings:
            LOGGER.debug("ZCAN_SetValue %s=%s", path, value)
            self.zcan.set_value(self.device_handle, path, value)

    def _init_channel(self) -> None:
        if not self.device_handle:
            raise ZCANException("Device is not open")

        config = ZCAN_CHANNEL_INIT_CONFIG()
        config.can_type = TYPE_CANFD
        config.config.canfd.acc_code = 0
        config.config.canfd.acc_mask = 0xFFFFFFFF
        config.config.canfd.abit_timing = 0
        config.config.canfd.dbit_timing = 0
        config.config.canfd.brp = 0
        config.config.canfd.filter = 0
        config.config.canfd.mode = 0
        config.config.canfd.res = 0

        channel = self.zcan.dll.ZCAN_InitCAN(
            self.device_handle,
            self.channel_index,
            byref(config),
        )
        if not channel:
            raise ZCANException("ZCAN_InitCAN failed")
        self.channel_handle = channel

    def transmit(self, frame: CanFdFrame) -> None:
        if not self.channel_handle:
            raise ZCANException("Channel is not started")

        with self._io_lock:
            tx = ZCAN_TransmitFD_Data()
            tx.frame.can_id = frame.can_id
            tx.frame.len = len(frame.data)
            tx.frame.flags = frame.flags
            for index, value in enumerate(frame.data):
                tx.frame.data[index] = value
            tx.transmit_type = self.transmit_type

            sent = self.zcan.dll.ZCAN_TransmitFD(self.channel_handle, byref(tx), 1)
            LOGGER.debug(
                "ZCAN_TransmitFD requested=1 returned=%s transmit_type=%s",
                sent,
                self.transmit_type,
            )
            if sent != 1:
                diagnostics = self._channel_diagnostics()
                raise ZCANException(
                    f"ZCAN_TransmitFD failed for id=0x{frame.can_id:X}; "
                    f"returned={sent}; {diagnostics}"
                )

    def _channel_diagnostics(self) -> str:
        diagnostics: list[str] = []
        if not self.channel_handle:
            return "channel is not started"

        if hasattr(self.zcan.dll, "ZCAN_ReadChannelErrInfo"):
            err_info = ZCAN_CHANNEL_ERR_INFO()
            result = self.zcan.dll.ZCAN_ReadChannelErrInfo(
                self.channel_handle,
                byref(err_info),
            )
            diagnostics.append(
                "err_info="
                + (
                    f"ok code=0x{err_info.error_code:08X} "
                    f"passive={bytes(err_info.passive_ErrData).hex(' ')} "
                    f"ar_lost=0x{err_info.arLost_ErrData:02X} "
                    f"hint={explain_channel_error(err_info)}"
                    if result == 1
                    else f"unavailable result={result}"
                )
            )
        else:
            diagnostics.append("err_info=not_exported")

        if hasattr(self.zcan.dll, "ZCAN_ReadChannelStatus"):
            status = ZCAN_CHANNEL_STATUS()
            result = self.zcan.dll.ZCAN_ReadChannelStatus(
                self.channel_handle,
                byref(status),
            )
            diagnostics.append(
                "status="
                + (
                    f"ok errInterrupt=0x{status.errInterrupt:02X} "
                    f"regMode=0x{status.regMode:02X} "
                    f"regStatus=0x{status.regStatus:02X} "
                    f"rxErr={status.regRECounter} txErr={status.regTECounter}"
                    if result == 1
                    else f"unavailable result={result}"
                )
            )
        else:
            diagnostics.append("status=not_exported")

        return "; ".join(diagnostics)

    def receive(self, max_frames: int = 100, timeout_ms: int = 100) -> list[CanFdFrame]:
        if not self.channel_handle:
            raise ZCANException("Channel is not started")
        if max_frames <= 0:
            raise ValueError("max_frames must be positive")

        buffer_type = ZCAN_ReceiveFD_Data * max_frames
        buffer = buffer_type()
        with self._io_lock:
            count = self.zcan.dll.ZCAN_ReceiveFD(
                self.channel_handle,
                buffer,
                max_frames,
                timeout_ms,
            )
        if count:
            LOGGER.debug(
                "ZCAN_ReceiveFD requested=%s timeout_ms=%s returned=%s",
                max_frames,
                timeout_ms,
                count,
            )
        if count in (0xFFFFFFFF, 0x80000000):
            raise ZCANException("ZCAN_ReceiveFD failed")
        if count > max_frames:
            raise ZCANException(
                f"ZCAN_ReceiveFD returned invalid frame count {count}; "
                f"expected <= {max_frames}"
            )

        frames: list[CanFdFrame] = []
        for index in range(count):
            raw = buffer[index].frame
            if raw.len > 64:
                LOGGER.debug(
                    "Invalid raw RX frame index=%s id=0x%08X len=%s flags=0x%02X "
                    "timestamp=%s",
                    index,
                    raw.can_id,
                    raw.len,
                    raw.flags,
                    buffer[index].timestamp,
                )
                raise ZCANException(
                    f"ZCAN_ReceiveFD returned invalid CAN-FD length {raw.len} "
                    f"for frame index {index}"
                )
            frames.append(
                CanFdFrame(
                    can_id=raw.can_id,
                    data=bytes(raw.data[: raw.len]),
                    flags=raw.flags,
                    timestamp=buffer[index].timestamp,
                )
            )
        return frames

    def listen(self, seconds: float = 10.0) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            for frame in self.receive(timeout_ms=100):
                LOGGER.info("RX %s", describe_frame(frame))

    def probe_hand(
        self,
        seconds: float = 3.0,
        tx_frames: Optional[Iterable[CanFdFrame]] = None,
        repeat: int = 1,
        tx_gap_seconds: float = 0.05,
        passive: bool = False,
    ) -> HandProbeResult:
        """Check for DexHand boards after the CAN-FD channel is up.

        The read-only default mirrors the vendor SDK's safe firmware-version
        query: send COMMAND_READ for memory address 0x02 to board IDs 0x01-0x06
        and 0x07-0x0C. A valid response is ID + 0x80 with payload
        [0x01, 0x02, version_lsb, version_msb, ...].
        """
        LOGGER.info("Checking DexHand connection on CAN-FD channel %s", self.channel_index)
        self.receive(max_frames=100, timeout_ms=20)

        firmware_versions: dict[str, dict[int, int]] = {"left": {}, "right": {}}
        frames: list[CanFdFrame] = []

        tx_frames = list(tx_frames or [])
        if tx_frames:
            for attempt in range(repeat):
                for frame in tx_frames:
                    LOGGER.info("TX custom probe %s", format_frame(frame))
                    self.transmit(frame)
                    time.sleep(tx_gap_seconds)
                if attempt + 1 < repeat:
                    time.sleep(tx_gap_seconds)
        elif not passive:
            firmware_versions, read_frames = self.read_firmware_versions()
            frames.extend(read_frames)

        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            frames.extend(self.receive(max_frames=100, timeout_ms=100))

        unique_ids = tuple(sorted({frame.can_id for frame in frames}))
        result = HandProbeResult(
            frames_seen=len(frames),
            unique_can_ids=unique_ids,
            probable_hand=infer_hand_side(unique_ids),
            firmware_versions=firmware_versions,
            sampled_frames=tuple(frames[:20]),
        )

        if result.hand_available:
            left_count = len(result.firmware_versions["left"])
            right_count = len(result.firmware_versions["right"])
            LOGGER.info(
                "DexHand boards detected: left=%s right=%s",
                left_count,
                right_count,
            )
            for side, versions in result.firmware_versions.items():
                for board_id, version in versions.items():
                    LOGGER.info("%s board 0x%02X firmware=%s", side, board_id, version)
            for frame in result.sampled_frames[:10]:
                LOGGER.info("sample %s", format_frame(frame))
        else:
            LOGGER.warning(
                "No DexHand boards responded to the read-only firmware probe."
            )
        return result

    def read_firmware_versions(
        self,
        hand: str = "both",
        timeout_seconds: float = 0.1,
    ) -> tuple[dict[str, dict[int, int]], list[CanFdFrame]]:
        versions: dict[str, dict[int, int]] = {"left": {}, "right": {}}
        seen_frames: list[CanFdFrame] = []
        for side, board_ids in board_ids_for_hand(hand).items():
            for board_id in board_ids:
                data, frames = self.read_memory(
                    board_id,
                    MEMORY_ADDRESS_FIRMWARE_VERSION,
                    timeout_seconds=timeout_seconds,
                )
                seen_frames.extend(frames)
                if data and len(data) >= 2:
                    versions[side][board_id] = int.from_bytes(data[:2], "little")
        return versions, seen_frames

    def read_memory(
        self,
        board_id: int,
        address: int,
        timeout_seconds: float = 0.1,
    ) -> tuple[Optional[bytes], list[CanFdFrame]]:
        if not 0 <= board_id <= 0x7F:
            raise ValueError(f"Invalid board_id: {board_id}")
        if not 0 <= address <= 0xFF:
            raise ValueError(f"Invalid memory address: {address}")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")

        request = CanFdFrame(
            can_id=CONFIG_COMMAND_BASE + board_id,
            data=bytes([COMMAND_READ, address]),
            flags=self.tx_flags,
        )
        expected_response_id = CONFIG_RESPONSE_BASE + board_id
        LOGGER.debug("TX firmware read %s", format_frame(request))
        self.transmit(request)

        frames: list[CanFdFrame] = []
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
            received = self.receive(max_frames=100, timeout_ms=min(10, remaining_ms))
            frames.extend(received)
            for frame in received:
                if frame.can_id != expected_response_id:
                    continue
                if len(frame.data) >= 4 and frame.data[0] == COMMAND_READ and frame.data[1] == address:
                    return frame.data[2:], frames
        return None, frames

    def set_feedback_mode(
        self,
        hand: str,
        mode: str = "periodic",
        period_ms: int = 100,
        enable: bool = True,
        timeout_seconds: float = 0.1,
    ) -> list[FeedbackConfigResult]:
        if mode not in FEEDBACK_MODES:
            raise ValueError(f"Invalid feedback mode: {mode}")
        if not 0 <= period_ms <= 2550:
            raise ValueError("period_ms must be between 0 and 2550")

        period_units = period_ms // 10
        payload = bytes(
            [
                FEEDBACK_CONFIG_PREFIX,
                FEEDBACK_CONFIG_COMMAND,
                FEEDBACK_MODES[mode],
                period_units,
                0x01 if enable else 0x00,
            ]
        )

        results: list[FeedbackConfigResult] = []
        for board_id in flatten_board_ids(hand):
            request = CanFdFrame(
                can_id=CONFIG_COMMAND_BASE + board_id,
                data=payload,
                flags=self.tx_flags,
            )
            LOGGER.info("TX feedback config %s", format_frame(request))
            self.transmit(request)
            response = self._wait_for_feedback_config_ack(board_id, timeout_seconds)
            results.append(
                FeedbackConfigResult(
                    board_id=board_id,
                    sent=True,
                    acknowledged=response is not None,
                    response=response,
                )
            )
        return results

    def clear_errors(
        self,
        hand: str = "left",
        timeout_seconds: float = 0.1,
    ) -> list[ClearErrorResult]:
        payload = bytes([FEEDBACK_CONFIG_PREFIX, CLEAR_ERROR_COMMAND])
        results: list[ClearErrorResult] = []
        for board_id in flatten_board_ids(hand):
            request = CanFdFrame(
                can_id=CONFIG_COMMAND_BASE + board_id,
                data=payload,
                flags=self.tx_flags,
            )
            LOGGER.info("TX clear error %s", format_frame(request))
            self.transmit(request)
            response = self._wait_for_config_ack(board_id, CLEAR_ERROR_COMMAND, timeout_seconds)
            results.append(
                ClearErrorResult(
                    board_id=board_id,
                    sent=True,
                    acknowledged=response is not None,
                    response=response,
                )
            )
        return results

    def _wait_for_feedback_config_ack(
        self,
        board_id: int,
        timeout_seconds: float,
    ) -> Optional[CanFdFrame]:
        return self._wait_for_config_ack(board_id, FEEDBACK_CONFIG_COMMAND, timeout_seconds)

    def _wait_for_config_ack(
        self,
        board_id: int,
        command: int,
        timeout_seconds: float,
    ) -> Optional[CanFdFrame]:
        expected_response_id = CONFIG_RESPONSE_BASE + board_id
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            for frame in self.receive(max_frames=100, timeout_ms=10):
                if frame.can_id != expected_response_id:
                    continue
                if (
                    len(frame.data) >= 3
                    and frame.data[0] == FEEDBACK_CONFIG_PREFIX
                    and frame.data[1] == command
                ):
                    return frame
        return None



def explain_channel_error(err_info: ZCAN_CHANNEL_ERR_INFO) -> str:
    if err_info.error_code == 0:
        return "none"
    if err_info.error_code == 0x04:
        return "transmit/bus error; check CANH/CANL, hand power, channel, termination, and bitrate"
    return "see ZLG driver error code"



def scan_known_devices(dll_path: Path | str) -> None:
    zcan = ZCANLibrary(dll_path)
    candidates = [
        ("USBCANFD-200U", ZCAN_USBCANFD_200U),
        ("USBCANFD-100U", ZCAN_USBCANFD_100U),
        ("USBCANFD-400U", ZCAN_USBCANFD_400U),
        ("USBCANFD-800U", ZCAN_USBCANFD_800U),
    ]
    for name, device_type in candidates:
        handle = zcan.dll.ZCAN_OpenDevice(device_type, 0, 0)
        if handle:
            print(f"found {name} at device_index=0")
            zcan.dll.ZCAN_CloseDevice(handle)
        else:
            print(f"not found {name} at device_index=0")


