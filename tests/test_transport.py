import ctypes
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dexhand_transport as transport
from dexhand_transport import (
    EXPECTED_CANFD_FRAME_SIZE,
    EXPECTED_RX_FD_SIZE,
    EXPECTED_RX_TIMESTAMP_OFFSET,
    EXPECTED_TX_FD_SIZE,
    ZCAN_CANFD_FRAME,
    ZCAN_ReceiveFD_Data,
    ZCAN_TransmitFD_Data,
)


class TransportLayoutTests(unittest.TestCase):
    def test_canfd_ctypes_layout_matches_zlg_dll_contract(self) -> None:
        self.assertEqual(ctypes.sizeof(ZCAN_CANFD_FRAME), EXPECTED_CANFD_FRAME_SIZE)
        self.assertEqual(ctypes.sizeof(ZCAN_TransmitFD_Data), EXPECTED_TX_FD_SIZE)
        self.assertEqual(ctypes.sizeof(ZCAN_ReceiveFD_Data), EXPECTED_RX_FD_SIZE)
        self.assertEqual(
            ZCAN_ReceiveFD_Data.timestamp.offset,
            EXPECTED_RX_TIMESTAMP_OFFSET,
        )

    def test_dependency_directories_are_registered_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dep = root / "dep"
            kernels = dep / "kerneldlls"
            kernels.mkdir(parents=True)
            instance = transport.ZCANLibrary.__new__(transport.ZCANLibrary)
            instance.dll_path = dep / "zlgcan.dll"
            calls = []

            def fake_add_dll_directory(path: str):
                calls.append(path)
                return object()

            with patch.dict(transport._DLL_DIRECTORY_HANDLES, {}, clear=True), patch(
                "dexhand_transport.os.add_dll_directory",
                side_effect=fake_add_dll_directory,
                create=True,
            ):
                instance._add_dependency_directories()
                instance._add_dependency_directories()

        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
