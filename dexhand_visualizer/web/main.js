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
const preview = params.get("mode") === "preview";
document.querySelector("#hand-side").textContent = `${titleCase(hand)} hand`;
if (preview) viewer.dataset.mode = "preview";

const response = await fetch("./hand-model.json");
if (!response.ok) throw new Error(`Could not load hand metadata: ${response.status}`);
const metadata = normalizeMetadata(await response.json(), hand);
const state = new ViewerState(metadata);

const renderer = new HandRenderer(canvas, viewer, metadata, state, hand);

// Preview mode (the dashboard's embedded, read-only Hand Preview/Hand View
// cards) intentionally stops here: OrbitControls on the renderer already
// gives camera orbit/zoom for free, but there is no dashboard bridge to
// poll and no InteractionController, so the viewport can never be used to
// pick a joint or command a motor -- only to look at the hand.
window.__dexhandViewer = {
  hand,
  metadata,
  markerCount: metadata.length,
  resetView: (animate = true) => renderer.resetView(animate),
  fitView: (animate = true) => renderer.fitView(animate),
  setMeasuredAngles: (angles) => state.setMeasuredAngles(angles),
};
window.addEventListener("resize", () => {
  renderer.resize();
  // moveCamera()'s distance only depends on vertical FOV, not aspect, so
  // this doesn't need to be a full resetView(): fitView() keeps whatever
  // direction the camera (or the user, via OrbitControls) has already
  // settled on and just refits the distance -- important because the
  // dashboard's embedded preview is laid out by Tk after this page's first
  // render, so the *first* resize is often the one that makes the initial
  // framing correct.
  renderer.fitView(false);
});

if (!preview) {
  const api = {
    get_state: (...args) => window.pywebview.api.get_state(...args),
    begin_drag: (...args) => window.pywebview.api.begin_drag(...args),
    update_drag: (...args) => window.pywebview.api.update_drag(...args),
    end_drag: (...args) => window.pywebview.api.end_drag(...args),
    cancel_drag: (...args) => window.pywebview.api.cancel_drag(...args),
    stage_target: (...args) => window.pywebview.api.stage_target(...args),
    remove_staged_target: (...args) => window.pywebview.api.remove_staged_target(...args),
    clear_staged_action: (...args) => window.pywebview.api.clear_staged_action(...args),
    run_staged_action: (...args) => window.pywebview.api.run_staged_action(...args),
    stop_staged_action: (...args) => window.pywebview.api.stop_staged_action(...args),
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

  window.__dexhandViewer.selectJoint = (joint) => state.select(joint);
  window.__dexhandViewer.jointSnapshot = (joint) => {
    const snapshot = state.jointSnapshot(joint);
    snapshot.displayed = renderer.displayAngles.get(joint) ?? snapshot.measured;
    return snapshot;
  };
  window.__dexhandViewer.cameraSnapshot = () => renderer.cameraSnapshot();
  window.__dexhandViewer.setInteractionMode = (mode) => state.setInteractionMode(mode);
  window.__dexhandViewer.stagedActionSnapshot = () => ({ ...state.stagedAction });

  try {
    await waitForBridge();
    const bridge = new ViewerBridgeAdapter(api, state, { hand });
    window.addEventListener("beforeunload", () => bridge.stop(), { once: true });
    bridge.start();
  } catch (error) {
    handleError(error);
  }
}

viewer.dataset.viewerApiReady = "true";

function titleCase(value) {
  return value.charAt(0).toUpperCase() + value.slice(1);
}
