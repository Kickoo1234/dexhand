import assert from "node:assert/strict";
import test from "node:test";

import {
  ViewerState,
  affectedSegments,
  clampTarget,
  normalizeMetadata,
} from "../dexhand_visualizer/web/viewer-state.js";
import { MotionCommandController } from "../dexhand_visualizer/web/motion-command.js";
import { pointerIntent } from "../dexhand_visualizer/web/interaction-controller.js";

const rawMetadata = [
  {
    joint: "index_mcp",
    label: "Index MCP",
    board_offset: 2,
    motor: 2,
    limits: [0, 100],
    drag_axis: "vertical",
    drag_degrees_per_pixel: 0.35,
  },
  {
    joint: "finger_spread",
    label: "Finger Spread",
    board_offset: 1,
    motor: 2,
    limits: [0, 100],
    drag_axis: "horizontal",
    drag_degrees_per_pixel: 0.2,
  },
];

function liveState() {
  const state = new ViewerState(normalizeMetadata(rawMetadata, "left"));
  state.applyBridgeState({
    hand: "left",
    connected: true,
    receiving: true,
    busy: false,
    owner: null,
    error: null,
    joints: {
      index_mcp: { measured_deg: 22, target_deg: null, status: "measured" },
      finger_spread: { measured_deg: 8, target_deg: null, status: "measured" },
    },
  });
  return state;
}

test("metadata normalization exposes inspector identity without changing addresses", () => {
  const [index] = normalizeMetadata(rawMetadata, "left");
  assert.equal(index.motorId, "0x03 / M2");
  assert.equal(index.finger, "Index");
  assert.equal(index.jointLabel, "MCP");
  assert.deepEqual(index.affectedSegments, ["index-proximal", "index-distal"]);
});

test("right-hand metadata keeps motor numbering and shifts the board base", () => {
  const [index] = normalizeMetadata(rawMetadata, "right");
  assert.equal(index.motorId, "0x09 / M2");
  assert.equal(index.side, "right");
});

test("linkage mappings cover downstream and coupled geometry", () => {
  assert.deepEqual(affectedSegments("thumb_rotation"), ["thumb-base", "thumb-proximal", "thumb-distal"]);
  assert.deepEqual(affectedSegments("ring_dip"), ["ring-distal"]);
  assert.deepEqual(affectedSegments("finger_spread"), [
    "index-proximal", "middle-proximal", "ring-proximal", "little-proximal",
  ]);
});

test("selection, hover, target clamping, and command availability are state-owned", () => {
  const state = liveState();
  state.select("index_mcp");
  state.hover("finger_spread");
  assert.equal(state.selectedJoint, "index_mcp");
  assert.equal(state.hoveredJoint, "finger_spread");
  assert.equal(state.setTarget("index_mcp", 140), 100);
  assert.equal(state.targets.get("index_mcp"), 100);
  assert.equal(clampTarget(-5, [0, 100]), 0);
  assert.equal(state.canCommand("index_mcp"), true);
  state.applyBridgeState({
    connected: true,
    receiving: true,
    busy: true,
    owner: "dashboard:pose",
    error: null,
    joints: { index_mcp: { measured_deg: 22, status: "measured" } },
  });
  assert.equal(state.canCommand("index_mcp"), false);
});

test("motion sessions preserve begin, update, and end RPC order", async () => {
  const calls = [];
  const api = {
    begin_drag: async (...args) => calls.push(["begin", ...args]),
    update_drag: async (...args) => calls.push(["update", ...args]),
    end_drag: async (...args) => calls.push(["end", ...args]),
    cancel_drag: async (...args) => calls.push(["cancel", ...args]),
  };
  const state = liveState();
  const commands = new MotionCommandController(api, state, { now: () => 100 });
  await commands.begin("index_mcp", "inspector");
  commands.update(35);
  await commands.commit();
  assert.deepEqual(calls, [
    ["begin", "index_mcp", 1],
    ["update", "index_mcp", 35, 2],
    ["end", "index_mcp", 35, 3],
  ]);
});

test("motion updates are throttled and use the latest queued value", async () => {
  const calls = [];
  let currentTime = 10;
  let timerCallback = null;
  const api = {
    begin_drag: async (...args) => calls.push(["begin", ...args]),
    update_drag: async (...args) => calls.push(["update", ...args]),
    end_drag: async (...args) => calls.push(["end", ...args]),
    cancel_drag: async (...args) => calls.push(["cancel", ...args]),
  };
  const commands = new MotionCommandController(api, liveState(), {
    now: () => currentTime,
    setTimer: (callback) => { timerCallback = callback; return 1; },
    clearTimer: () => { timerCallback = null; },
  });
  await commands.begin("index_mcp");
  commands.update(25);
  commands.update(31);
  assert.equal(calls.length, 1);
  currentTime = 50;
  timerCallback();
  await commands.sendChain;
  assert.deepEqual(calls[1], ["update", "index_mcp", 31, 2]);
});

test("cancel uses the existing cancel RPC and clears the local target", async () => {
  const calls = [];
  const api = {
    begin_drag: async (...args) => calls.push(["begin", ...args]),
    update_drag: async (...args) => calls.push(["update", ...args]),
    end_drag: async (...args) => calls.push(["end", ...args]),
    cancel_drag: async (...args) => calls.push(["cancel", ...args]),
  };
  const state = liveState();
  const commands = new MotionCommandController(api, state, { now: () => 100 });
  await commands.begin("index_mcp");
  commands.update(40);
  await commands.cancel();
  assert.equal(calls.at(-1)[0], "cancel");
  assert.equal(state.targets.has("index_mcp"), false);
});

test("stage mode previews locally and commits without live drag RPCs", async () => {
  const calls = [];
  const state = liveState();
  state.applyStagedAction({
    targets: [], phase: "idle", editable: true, can_run: false, can_stop: false,
  });
  state.setInteractionMode("stage");
  const api = {
    begin_drag: async (...args) => calls.push(["begin", ...args]),
    update_drag: async (...args) => calls.push(["update", ...args]),
    end_drag: async (...args) => calls.push(["end", ...args]),
    cancel_drag: async (...args) => calls.push(["cancel", ...args]),
    stage_target: async (joint, target) => {
      calls.push(["stage", joint, target]);
      return { staged_action: {
        targets: [{ joint, target_deg: target, measured_deg: 22, delta_deg: target - 22 }],
        phase: "idle", editable: true, can_run: true, can_stop: false,
      } };
    },
  };
  const commands = new MotionCommandController(api, state, { now: () => 100 });

  await commands.begin("index_mcp", "viewport");
  commands.update(36);
  assert.equal(state.poseAngle("index_mcp"), 36);
  await commands.commit();

  assert.deepEqual(calls, [["stage", "index_mcp", 36]]);
  assert.equal(state.stagedTargets.get("index_mcp"), 36);
  assert.equal(state.measured.get("index_mcp"), 22);
});

test("stage cancellation restores measured preview without bridge mutation", async () => {
  const calls = [];
  const state = liveState();
  state.applyStagedAction({ targets: [], phase: "idle", editable: true });
  state.setInteractionMode("stage");
  const commands = new MotionCommandController({
    stage_target: async (...args) => calls.push(args),
  }, state);
  await commands.begin("index_mcp");
  commands.update(44);
  await commands.cancel();
  assert.equal(state.poseAngle("index_mcp"), 22);
  assert.deepEqual(calls, []);
});

test("stage editing is disabled when the bridge reports a hardware error", () => {
  const state = liveState();
  state.applyStagedAction({ targets: [], phase: "idle", editable: true });
  state.setInteractionMode("stage");
  state.applyBridgeState({
    connected: true,
    receiving: true,
    busy: false,
    owner: null,
    error: "Motor parameter fault",
    joints: { index_mcp: { measured_deg: 22, status: "measured" } },
    staged_action: { targets: [], phase: "idle", editable: true },
  });
  assert.equal(state.canStage("index_mcp"), false);
  assert.equal(state.commandDisabledReason("index_mcp"), "Motor parameter fault");
});

test("action controls use staged RPCs and apply shared run state", async () => {
  const calls = [];
  const state = liveState();
  state.applyStagedAction({
    targets: [{ joint: "index_mcp", target_deg: 35, measured_deg: 22, delta_deg: 13 }],
    phase: "idle", editable: true, can_run: true, can_stop: false,
  });
  const response = (phase, overrides = {}) => ({ staged_action: {
    targets: [{ joint: "index_mcp", target_deg: 35, measured_deg: 22, delta_deg: 13 }],
    phase,
    editable: phase !== "running",
    can_run: false,
    can_stop: phase === "running",
    ...overrides,
  } });
  const commands = new MotionCommandController({
    remove_staged_target: async (joint) => {
      calls.push(["remove", joint]);
      return response("idle", { targets: [], editable: true });
    },
    clear_staged_action: async () => {
      calls.push(["clear"]);
      return response("idle", { targets: [], editable: true });
    },
    run_staged_action: async () => {
      calls.push(["run"]);
      return response("running");
    },
    stop_staged_action: async () => {
      calls.push(["stop"]);
      return response("stopping", { editable: false, can_stop: false });
    },
  }, state);

  await commands.removeStaged("index_mcp");
  assert.equal(state.stagedTargets.has("index_mcp"), false);
  await commands.clearStaged();
  state.applyStagedAction(response("idle", { editable: true, can_run: true }).staged_action);
  await commands.runStaged();
  assert.equal(state.stagedAction.phase, "running");
  assert.equal(state.interactionMode, "stage");
  await commands.stopStaged();
  assert.equal(state.stagedAction.phase, "stopping");
  assert.deepEqual(calls, [["remove", "index_mcp"], ["clear"], ["run"], ["stop"]]);
});

test("marker drags navigate while only selected gizmo drags command joints", () => {
  assert.equal(pointerIntent("marker", 2), "select-marker");
  assert.equal(pointerIntent("marker", 12), "navigate-camera");
  assert.equal(pointerIntent("gizmo", 2), "arm-gizmo");
  assert.equal(pointerIntent("gizmo", 12), "command-joint");
  assert.equal(pointerIntent(null, 20), "navigate-camera");
});
