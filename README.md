# DexHand021 Python Wrapper

Python tooling for controlling a DexHand021 robotic hand over ZLG CAN-FD.

to do:
- tony stark esque hand -- done
- command/api calling ability control hand 

## Hardware

- DexHand021 robotic hand
- ZLG USBCANFD adapter, known working setup: USBCANFD-200U
- Windows PC with the ZLG USB CAN-FD driver installed
- CAN-FD wiring from the hand to the ZLG adapter

Known working ZLG settings:

- Device type: `41` for USBCANFD-200U
- Device index: `0`
- Channel: `1`
- Arbitration bitrate: `1 Mbps`
- Data bitrate: `5 Mbps`
- CAN-FD ISO
- Internal resistance enabled

The project expects the whole dependency folder to be present:

```text
dep\zlgcan.dll
dep\kerneldlls\...
```

## Run The GUI

From the project directory:

```powershell
python .\dexhand_gui.py
```

This launches the expert dashboard for compatibility with older commands.

Use the simple GUI when you want named-joint/finger controls and safer presets:

```powershell
python .\dexhand_gui.py --mode simple
```

Use the expert GUI when you want raw board IDs, motor enable masks, payload-level
testing, and calibration controls:

```powershell
python .\dexhand_gui.py --mode expert
```

The direct entry points are also available:

```powershell
python .\dexhand_gui_expert.py
python .\dexhand_gui_simple.py
```

Software-only simulation mode is available for GUI development without the hand
or ZLG adapter:

```powershell
python .\dexhand_gui.py --mode simple --simulate
python .\dexhand_gui.py --mode expert --simulate
```

## 3D Hand Viewer

After connecting the Simple Dashboard, use **3D Hand** to open its live companion
window. Encoder feedback articulates all 12 modeled joints. Subtle motor markers
identify themselves on hover; selecting one exposes its interaction gizmo,
linkage highlight, and inspector. The viewport gizmo or inspector target slider
can command that joint. Clicking a marker selects it, dragging the selected cyan
gizmo commands it, and dragging a marker or the surrounding viewport remains a
camera gesture. Flexion and thumb-rotation use vertical dragging, while finger
spread uses horizontal dragging. Cyan target feedback shows the requested angle
while the hand geometry remains tied to measured feedback.

The dashboard remains the only CAN owner. It sends guarded viewer commands using
the selected speed, strength, control mode, and safety preset, and prevents a
viewer drag from overlapping a dashboard trajectory. Closing the viewer,
disconnecting, changing the selected hand, losing feedback, or encountering a
motor error stops the interactive command stream.

Use the inspector's **Live / Stage** switch to choose whether a gizmo drag sends
an immediate guarded motor command or only edits the shared one-step action.
Stage mode previews every staged target on the model without moving hardware.
The **Action** tab shows the same Joint/Target/Live/Delta list as the Simple
Dashboard and provides Clear, Run Step, and Stop controls. Selecting a row focuses
that joint. Staging edits are locked while a step is running; closing the viewer
during a step started from the viewer cancels it and relaxes the affected boards.

## One-Step Staged Actions

The Simple Dashboard's **Staged Action** panel builds one synchronized endpoint
across any subset of the 12 joints. Choose a joint and target, use **Add** (or
**Update** for an existing joint), review Target/Live/Delta in the table, then
choose **Run Step**. Each joint can appear only once in the action, and the
action stays staged for repeated runs until **Clear** is used.

Staged runs use the current dashboard mode, speed, strength, and safety guard.
They stream cubic 50 Hz synchronized setpoints through the proven per-board
command path, so selected joints progress together on firmware that ignores
broadcast motion frames. **Stop** cancels the stream and applies
the existing zero-torque behavior to every affected two-motor board; a paired
motor on the same board is therefore relaxed too. Staging is session-only and
is shared live with the 3D viewer; either interface can edit, run, or stop the
same action.

The Simple Dashboard automatically opens the configured CAN-FD adapter at
startup and performs a read-only firmware probe across both hand address ranges.
It selects the side with the most responding boards, enables periodic feedback,
and reports whether all six boards answered. **Connect** retries detection after
a cable or powered hand is attached; **Disconnect** closes the session. The hand
selector and connection settings remain available for dual-hand or nonstandard
adapter setups, but the bundled defaults require no input for the normal setup.

Install the project dependencies before using the viewer:

```powershell
python -m pip install -e .
```

The viewer uses Microsoft Edge WebView2 on Windows. Current Windows 10 and 11
installations commonly include it; if the viewer reports that it cannot start,
install or repair the Microsoft Edge WebView2 Runtime.

The viewer must be launched by the connected Simple Dashboard so it receives an
authenticated local bridge session. Direct launches intentionally exit with an
instruction to use the dashboard.

Three.js `0.185.1` and OrbitControls are bundled with the project, so the 3D scene
does not need internet access at runtime.

The GUI is intentionally guarded. Motion commands require a connected controller,
background receive, live feedback for the selected board, current under the safety
limit, and target angles within the configured max delta.

Both GUIs expose motion safety guard presets. The expert GUI defaults to the
controller's conservative `10 deg` guard; increasing it requires selecting and
applying a preset. The simple GUI makes the guard preset visible at connect time,
with `Full pose 100 deg` available only as an explicit selection for large poses.

Motion speed in the simple GUI is controlled by wrapper-level trajectory streaming
in degrees per second. The firmware `speed` field is still available in the expert
GUI for raw protocol testing, but it has not behaved like a reliable velocity
control in current hardware tests. Broadcast trajectory support exists in the
controller for experiments, but the GUIs default to per-board motion because
broadcast frames did not move the current test hand.

## Useful CLI Commands

Read firmware from the left hand:

```powershell
python .\dexhand_wrapper.py --dll ".\dep\zlgcan.dll" --channel 1 read-firmware --hand left
```

Verbose firmware read:

```powershell
python .\dexhand_wrapper.py --dll ".\dep\zlgcan.dll" --channel 1 --verbose read-firmware --hand left
```

Scan known ZLG CAN-FD device types:

```powershell
python .\dexhand_wrapper.py --dll ".\dep\zlgcan.dll" scan
```

## Code Layout

- `dexhand_protocol.py`: protocol constants, board/joint mapping, encoders, decoders
- `dexhand_transport.py`: ZLG CAN-FD `ctypes` transport
- `dexhand_controller.py`: guarded high-level controller and background receive
- `dexhand_actions.py`: one-step action state, preflight, execution, and motion ownership
- `dexhand_diagnostics.py`: fault correlation and copyable telemetry snapshots
- `dexhand_calibration.py`: conservative single-joint calibration sweeps
- `dexhand_cli.py`: command-line interface
- `dexhand_wrapper.py`: compatibility facade that re-exports the public API
- `dexhand_gui_expert.py`: expert/raw dashboard with calibration controls
- `dexhand_gui_simple.py`: named-joint simple dashboard
- `dexhand_gui.py`: GUI launcher, defaulting to expert mode
- `dexhand_visualizer`: articulated Three.js viewer and authenticated local bridge
- `dexhand_live_control.py`: feedback-led interactive motion coordinator

## Board And Joint Mapping

Left hand boards:

```text
0x01: Thumb DIP / Thumb MCP
0x02: Thumb rotation / Finger spread
0x03: Index DIP / Index MCP
0x04: Middle DIP / Middle MCP
0x05: Ring DIP / Ring MCP
0x06: Little DIP / Little MCP
```

Right hand boards are expected at `0x07` through `0x0C` with the same joint order.

## Diagnostics

The Simple Dashboard writes an automatic diagnostic snapshot into Activity when
the hand reports an error or warning. The snapshot correlates the raw fault frame
with the affected board's latest feedback and last successfully transmitted
command. It includes feedback age, angle, raw position, velocity, current,
encoder/error fields, touch/temperature values when supplied by the firmware,
command mode, enable mask, target delta, speed, current, payload, motion owner,
connection state, configured safety limits, and the 20 most recent fault/warning
frames.

Use **Copy Diagnostics** in the Activity header to copy a full six-board report
for issue reports. This is read-only and does not issue additional CAN requests.

## Named Joint API

```python
from dexhand_wrapper import DexHandConnectionConfig, DexHandController

controller = DexHandController(DexHandConnectionConfig())
controller.connect()
controller.enable_feedback(hand="left")
controller.start_background_receive()

preview = controller.preview_named_joint_command("index_mcp", 5.0, hand="left")
controller.send_named_joint_command("index_mcp", 5.0, hand="left")
```

Common aliases include `thumb_dip`, `thumb_mcp`, `index_dip`, `index_mcp`,
`middle_mcp`, `ring_mcp`, `little_mcp`, and `finger_spread`.

## Trajectories

`dexhand_trajectory.py` provides timed waypoint interpolation above the guarded
controller layer. It supports linear interpolation and cubic smoothstep
interpolation without touching the CAN-FD transport.

```python
from dexhand_wrapper import (
    TrajectoryPlan,
    TrajectoryWaypoint,
    execute_trajectory,
)

plan = TrajectoryPlan(
    waypoints=(
        TrajectoryWaypoint(0.0, {"index_mcp": 0.0, "middle_mcp": 0.0}),
        TrajectoryWaypoint(0.6, {"index_mcp": 45.0, "middle_mcp": 45.0}),
        TrajectoryWaypoint(1.2, {"index_mcp": 80.0, "middle_mcp": 85.0}),
    ),
    interpolation="cubic",
    update_hz=50.0,
)

execute_trajectory(
    controller,
    plan,
    hand="left",
    control_mode="impedance_grasp",
    current=20,
)
```

## Calibration

Calibration uses the same guarded send path as normal named joint commands.

```python
from dexhand_wrapper import CalibrationPlan

plan = CalibrationPlan(
    joint_name="index_mcp",
    hand="left",
    delta_degrees=2.0,
    speeds=(1000, 3000, 5000, 10000, 15000),
    currents=(20,),
)

results = controller.run_joint_calibration(
    plan,
    csv_path="calibration_logs/index_mcp_speed_sweep.csv",
)
```

## Reactive Grasp

`dexhand_reactive.py` adds an opt-in touch-feedback loop above the controller.
It closes selected named joints in small guarded steps, watches decoded
`TouchFeedback`, and stops/holds a board at lower current when normal or
tangential force crosses a threshold.

```python
from dexhand_wrapper import ReactiveGraspPlan, run_reactive_grasp

result = run_reactive_grasp(
    controller,
    ReactiveGraspPlan(
        targets={"index_mcp": 70.0, "index_dip": 40.0},
        hand="left",
        close_step_degrees=2.0,
        approach_current_ma=20,
        hold_current_ma=10,
        normal_force_threshold=0.8,
        tangential_force_threshold=0.8,
    ),
)
```

The expert GUI exposes this as `Reactive Grasp - Touch Stop`.

## Package And Tests

The project includes a minimal `pyproject.toml` for editable installs and script
entry points:

```powershell
python -m pip install -e .
dexhand-gui --mode simple
dexhand-cli --help
```

Tests use the Python standard library:

```powershell
python -m unittest discover
```
