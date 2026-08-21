"""Compatibility facade for the layered DexHand021 wrapper.

New code can import from:
- dexhand_protocol: protocol constants, data models, encoders/decoders
- dexhand_transport: ZLG CAN-FD transport
- dexhand_controller: guarded high-level controller
- dexhand_cli: command-line entry point

This module re-exports the original public names so existing GUI and scripts keep
working.
"""

from __future__ import annotations

from dexhand_protocol import *
from dexhand_transport import *
from dexhand_controller import *
from dexhand_calibration import *
from dexhand_trajectory import *
from dexhand_reactive import *
from dexhand_simulation import *
from dexhand_cli import main, parse_args, parse_canfd_frame


if __name__ == "__main__":
    raise SystemExit(main())
