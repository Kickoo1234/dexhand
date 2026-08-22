import { ViewerState, normalizeMetadata } from "./viewer-state.js";
import { MotionCommandController } from "./motion-command.js";
import { ViewerBridgeAdapter, waitForBridge } from "./bridge-adapter.js";
import { HandRenderer } from "./hand-renderer.js";
import { InteractionController } from "./interaction-controller.js";
import { ViewerUI } from "./viewer-ui.js";

const canvas = document.querySelector("#scene");
const viewer = document.querySelector("#viewer");
const params = new URLSearchParams(window.location.search);
const hand = params.get("hand") === "right" ? "right" : "left";
document.querySelector("#hand-side").textContent = `${titleCase(hand)} hand`;

const response = await fetch("./hand-model.json");
if (!response.ok) throw new Error(`Could not load hand metadata: ${response.status}`);
const metadata = normalizeMetadata(await response.json(), hand);
const state = new ViewerState(metadata);

const renderer = new HandRenderer(canvas, viewer, metadata, state, hand);
const api = {
  get_state: (...args) => window.pywebview.api.get_state(...args),
  begin_drag: (...args) => window.pywebview.api.begin_drag(...args),
  update_drag: (...args) => window.pywebview.api.update_drag(...args),
  end_drag: (...args) => window.pywebview.api.end_drag(...args),
  cancel_drag: (...args) => window.pywebview.api.cancel_drag(...args),
};

const handleError = (error) => {
  state.setBridgeError(error);
  renderer.setControlsEnabled(true);
  canvas.classList.remove("gizmo-armed", "joint-dragging");
  delete canvas.dataset.dragAxis;
};
const commands = new MotionCommandController(api, state, { onError: handleError });
new InteractionController(canvas, renderer, state, commands, handleError);
const ui = new ViewerUI(viewer, metadata, state, renderer, commands, handleError);
renderer.onFrame = () => ui.updateOverlays();

window.addEventListener("resize", () => renderer.resize());

window.__dexhandViewer = {
  hand,
  metadata,
  markerCount: metadata.length,
  resetView: (animate = true) => renderer.resetView(animate),
  fitView: (animate = true) => renderer.fitView(animate),
  selectJoint: (joint) => state.select(joint),
  setMeasuredAngles: (angles) => state.setMeasuredAngles(angles),
  jointSnapshot: (joint) => {
    const snapshot = state.jointSnapshot(joint);
    snapshot.displayed = renderer.displayAngles.get(joint) ?? snapshot.measured;
    return snapshot;
  },
  cameraSnapshot: () => renderer.cameraSnapshot(),
};
viewer.dataset.viewerApiReady = "true";

try {
  await waitForBridge();
  const bridge = new ViewerBridgeAdapter(api, state, { hand });
  window.addEventListener("beforeunload", () => bridge.stop(), { once: true });
  bridge.start();
} catch (error) {
  handleError(error);
}

function titleCase(value) {
  return value.charAt(0).toUpperCase() + value.slice(1);
}
