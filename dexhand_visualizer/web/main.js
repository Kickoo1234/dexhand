import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const canvas = document.querySelector("#scene");
const viewer = document.querySelector("#viewer");
const params = new URLSearchParams(window.location.search);
const hand = params.get("hand") === "right" ? "right" : "left";
const mirror = hand === "left" ? 1 : -1;
const boardBase = hand === "left" ? 0x01 : 0x07;
const feedbackAngles = new Map();
const displayAngles = new Map();
const targetAngles = new Map();
const jointPivots = new Map();
const spreadPivots = new Map();
const segments = new Map();
const markerMeshes = [];
const markerTargets = [];
const markerByJoint = new Map();
const metadataByJoint = new Map();
let selectedMarker = null;
let hoveredMarker = null;
let pointerDown = null;
let activeDrag = null;
let requestSequence = 0;
let bridgeState = null;
let stateRequestActive = false;
let dragSendChain = Promise.resolve();
let queuedDragTimer = null;
let lastDragSentAt = 0;

document.querySelector("#hand-side").textContent = `${titleCase(hand)} hand`;

const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: "high-performance" });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.08;
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;

const scene = new THREE.Scene();
scene.background = new THREE.Color(0xeef1f3);
scene.fog = new THREE.Fog(0xeef1f3, 26, 48);

const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 100);
const controls = new OrbitControls(camera, renderer.domElement);
controls.target.set(0, 3.2, 0);
controls.enableDamping = true;
controls.dampingFactor = 0.075;
controls.minDistance = 11;
controls.maxDistance = 38;
controls.minPolarAngle = 0.35;
controls.maxPolarAngle = Math.PI - 0.25;
controls.update();

scene.add(new THREE.HemisphereLight(0xffffff, 0x64717a, 2.15));
const keyLight = new THREE.DirectionalLight(0xffffff, 4.0);
keyLight.position.set(-8, 15, 12);
keyLight.castShadow = true;
keyLight.shadow.mapSize.set(2048, 2048);
keyLight.shadow.camera.left = -14;
keyLight.shadow.camera.right = 14;
keyLight.shadow.camera.top = 16;
keyLight.shadow.camera.bottom = -10;
scene.add(keyLight);
const fillLight = new THREE.DirectionalLight(0x93dcf2, 1.35);
fillLight.position.set(10, 7, 5);
scene.add(fillLight);
const rimLight = new THREE.DirectionalLight(0xffd18a, 1.6);
rimLight.position.set(2, 12, -12);
scene.add(rimLight);

const floor = new THREE.Mesh(
  new THREE.PlaneGeometry(70, 70),
  new THREE.MeshStandardMaterial({ color: 0xdfe4e7, roughness: 0.93 }),
);
floor.rotation.x = -Math.PI / 2;
floor.position.y = -5.8;
floor.receiveShadow = true;
scene.add(floor);
const grid = new THREE.GridHelper(42, 42, 0xa7b1b7, 0xcbd2d6);
grid.position.y = -5.77;
grid.material.opacity = 0.42;
grid.material.transparent = true;
scene.add(grid);

const materials = {
  shell: new THREE.MeshPhysicalMaterial({ color: 0xf4f6f7, roughness: 0.28, metalness: 0.08, clearcoat: 0.35 }),
  structure: new THREE.MeshStandardMaterial({ color: 0x20272c, roughness: 0.58, metalness: 0.38 }),
  rubber: new THREE.MeshStandardMaterial({ color: 0x101518, roughness: 0.82, metalness: 0.05 }),
  joint: new THREE.MeshStandardMaterial({ color: 0x89959c, roughness: 0.22, metalness: 0.82 }),
};

const handRoot = new THREE.Group();
handRoot.name = "dexhand-model";
handRoot.scale.x = mirror;
scene.add(handRoot);

const metadata = await loadMetadata();
buildHand(metadata);
buildMarkers(metadata);
buildBoardLabels(metadata);
fitView(false);

const raycaster = new THREE.Raycaster();
const pointer = new THREE.Vector2();
let lastRenderAt = performance.now();

canvas.addEventListener("pointerdown", onPointerDown);
canvas.addEventListener("pointermove", onPointerMove);
canvas.addEventListener("pointerleave", () => {
  if (!pointerDown) setHoveredMarker(null);
});
canvas.addEventListener("pointerup", onPointerUp);
canvas.addEventListener("pointercancel", cancelActivePointer);
window.addEventListener("keydown", (event) => {
  if (event.key === "Escape") cancelActivePointer();
});
document.querySelector("#reset-view").addEventListener("click", resetView);
document.querySelector("#fit-view").addEventListener("click", () => fitView(true));
document.querySelector("#toggle-labels").addEventListener("click", (event) => {
  const button = event.currentTarget;
  const visible = button.getAttribute("aria-pressed") !== "true";
  button.setAttribute("aria-pressed", String(visible));
  document.querySelector("#board-labels").hidden = !visible;
});

window.addEventListener("resize", resizeRenderer);
resizeRenderer();
renderer.setAnimationLoop(render);

window.__dexhandViewer = {
  hand,
  metadata,
  markerCount: markerMeshes.length,
  resetView,
  fitView,
  selectJoint(joint) {
    selectMarker(markerByJoint.get(joint) || null);
  },
  setMeasuredAngles(angles) {
    for (const [joint, angle] of Object.entries(angles)) feedbackAngles.set(joint, Number(angle));
  },
  jointSnapshot(joint) {
    return {
      measured: feedbackAngles.get(joint) ?? null,
      displayed: displayAngles.get(joint) ?? null,
      target: targetAngles.get(joint) ?? null,
    };
  },
  cameraSnapshot() {
    return { position: camera.position.toArray(), target: controls.target.toArray() };
  },
};
viewer.dataset.viewerApiReady = "true";

try {
  await waitForBridge();
  pollBridgeState();
} catch (error) {
  showBridgeError(error);
}

async function loadMetadata() {
  const response = await fetch("./hand-model.json");
  if (!response.ok) throw new Error(`Could not load hand metadata: ${response.status}`);
  const entries = await response.json();
  return entries.map((entry) => ({
    ...entry,
    boardId: boardBase + Number(entry.board_offset),
    side: hand,
  }));
}

function buildHand(entries) {
  const byJoint = new Map(entries.map((entry) => [entry.joint, entry]));
  const palm = roundedPanel(7.3, 6.9, 1.05, 0.85, materials.structure);
  palm.position.set(0, 0.15, 0);
  palm.castShadow = true;
  palm.receiveShadow = true;
  handRoot.add(palm);
  segments.set("finger-array", palm);
  const palmShell = roundedPanel(6.25, 5.45, 0.33, 0.72, materials.shell);
  palmShell.position.set(0, 0.35, 0.69);
  palmShell.castShadow = true;
  handRoot.add(palmShell);
  const wrist = roundedPanel(5.45, 3.1, 1.18, 1.1, materials.rubber);
  wrist.position.set(0, -4.35, -0.05);
  wrist.castShadow = true;
  handRoot.add(wrist);
  const plate = new THREE.Mesh(new THREE.BoxGeometry(3.8, 0.18, 0.9), materials.joint);
  plate.position.set(0, 3.37, 0.02);
  plate.castShadow = true;
  handRoot.add(plate);

  const fingers = [
    { name: "index", tip: 11.05, radius: 0.66 },
    { name: "middle", tip: 12.05, radius: 0.69 },
    { name: "ring", tip: 11.55, radius: 0.68 },
    { name: "little", tip: 10.15, radius: 0.61 },
  ];
  for (const finger of fingers) {
    const mcpEntry = byJoint.get(`${finger.name}_mcp`);
    const dipEntry = byJoint.get(`${finger.name}_dip`);
    const mcpPosition = new THREE.Vector3(...mcpEntry.pivot);
    const dipPosition = new THREE.Vector3(...dipEntry.pivot);
    const spreadPivot = new THREE.Group();
    spreadPivot.name = `${finger.name}-spread-pivot`;
    spreadPivot.position.copy(mcpPosition);
    handRoot.add(spreadPivot);
    spreadPivots.set(finger.name, spreadPivot);

    const mcpPivot = createJointPivot(mcpEntry, new THREE.Vector3());
    spreadPivot.add(mcpPivot);
    const proximalLength = dipPosition.y - mcpPosition.y;
    const proximal = fingerSegmentLocal(proximalLength, finger.radius);
    proximal.name = `${finger.name}-proximal`;
    mcpPivot.add(proximal);
    segments.set(`${finger.name}-proximal`, proximal);
    addJointAxle(mcpPivot, new THREE.Vector3());

    const dipPivot = createJointPivot(dipEntry, new THREE.Vector3(0, proximalLength, 0));
    mcpPivot.add(dipPivot);
    const distal = fingerSegmentLocal(finger.tip - dipPosition.y, finger.radius * 0.94);
    distal.name = `${finger.name}-distal`;
    dipPivot.add(distal);
    segments.set(`${finger.name}-distal`, distal);
    addJointAxle(dipPivot, new THREE.Vector3());
  }

  const thumbRotation = byJoint.get("thumb_rotation");
  const thumbMcp = byJoint.get("thumb_mcp");
  const thumbDip = byJoint.get("thumb_dip");
  const rotationPosition = new THREE.Vector3(...thumbRotation.pivot);
  const mcpPosition = new THREE.Vector3(...thumbMcp.pivot);
  const dipPosition = new THREE.Vector3(...thumbDip.pivot);
  const tipPosition = new THREE.Vector3(-6.15, 6.65, 0);

  const rotationPivot = createJointPivot(thumbRotation, rotationPosition);
  handRoot.add(rotationPivot);
  const thumbBase = fingerSegmentBetweenLocal(new THREE.Vector3(), mcpPosition.clone().sub(rotationPosition), 0.82);
  rotationPivot.add(thumbBase);
  segments.set("thumb-base", thumbBase);
  addJointAxle(rotationPivot, new THREE.Vector3(), 1.05);

  const mcpPivot = createJointPivot(thumbMcp, mcpPosition.clone().sub(rotationPosition));
  rotationPivot.add(mcpPivot);
  const thumbProximal = fingerSegmentBetweenLocal(new THREE.Vector3(), dipPosition.clone().sub(mcpPosition), 0.78);
  mcpPivot.add(thumbProximal);
  segments.set("thumb-proximal", thumbProximal);
  addJointAxle(mcpPivot, new THREE.Vector3(), 0.95);

  const dipPivot = createJointPivot(thumbDip, dipPosition.clone().sub(mcpPosition));
  mcpPivot.add(dipPivot);
  const thumbDistal = fingerSegmentBetweenLocal(new THREE.Vector3(), tipPosition.clone().sub(dipPosition), 0.72);
  dipPivot.add(thumbDistal);
  segments.set("thumb-distal", thumbDistal);
  addJointAxle(dipPivot, new THREE.Vector3(), 0.88);
}

function createJointPivot(entry, position) {
  const pivot = new THREE.Group();
  pivot.name = `pivot-${entry.joint}`;
  pivot.position.copy(position);
  pivot.userData.axis = new THREE.Vector3(...entry.axis).normalize();
  pivot.userData.visualSign = Number(entry.visual_sign ?? 1);
  jointPivots.set(entry.joint, pivot);
  return pivot;
}

function fingerSegmentLocal(length, radius) {
  return fingerSegmentBetweenLocal(
    new THREE.Vector3(0, 0.18, 0),
    new THREE.Vector3(0, Math.max(0.3, length - 0.18), 0),
    radius,
  );
}

function fingerSegmentBetweenLocal(start, end, radius) {
  const group = new THREE.Group();
  const core = capsuleBetween(start, end, radius * 0.78, materials.structure);
  core.scale.z = 0.72;
  group.add(core);
  const shell = capsuleBetween(
    start.clone().add(new THREE.Vector3(0, 0, 0.42)),
    end.clone().add(new THREE.Vector3(0, 0, 0.42)),
    radius,
    materials.shell,
  );
  shell.scale.z = 0.40;
  group.add(shell);
  return group;
}

function capsuleBetween(start, end, radius, material) {
  const direction = end.clone().sub(start);
  const length = Math.max(0.05, direction.length() - radius * 2);
  const mesh = new THREE.Mesh(new THREE.CapsuleGeometry(radius, length, 8, 18), material);
  mesh.position.copy(start).add(end).multiplyScalar(0.5);
  mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), direction.normalize());
  mesh.castShadow = true;
  mesh.receiveShadow = true;
  return mesh;
}

function roundedPanel(width, height, depth, radius, material) {
  const shape = new THREE.Shape();
  const x = -width / 2;
  const y = -height / 2;
  shape.moveTo(x + radius, y);
  shape.lineTo(x + width - radius, y);
  shape.quadraticCurveTo(x + width, y, x + width, y + radius);
  shape.lineTo(x + width, y + height - radius);
  shape.quadraticCurveTo(x + width, y + height, x + width - radius, y + height);
  shape.lineTo(x + radius, y + height);
  shape.quadraticCurveTo(x, y + height, x, y + height - radius);
  shape.lineTo(x, y + radius);
  shape.quadraticCurveTo(x, y, x + radius, y);
  const geometry = new THREE.ExtrudeGeometry(shape, {
    depth,
    bevelEnabled: true,
    bevelSegments: 4,
    bevelSize: 0.14,
    bevelThickness: 0.14,
    curveSegments: 10,
  });
  geometry.center();
  return new THREE.Mesh(geometry, material);
}

function addJointAxle(parent, position, length = 0.86) {
  const axle = new THREE.Mesh(new THREE.CylinderGeometry(0.23, 0.23, length, 18), materials.joint);
  axle.position.copy(position);
  axle.rotation.x = Math.PI / 2;
  axle.castShadow = true;
  parent.add(axle);
}

function buildMarkers(entries) {
  handRoot.updateMatrixWorld(true);
  for (const entry of entries) {
    metadataByJoint.set(entry.joint, entry);
    feedbackAngles.set(entry.joint, 0);
    displayAngles.set(entry.joint, 0);
    const marker = new THREE.Group();
    const visualMaterial = markerMaterial(0x17a6c2);
    const hitMaterial = new THREE.MeshBasicMaterial({
      transparent: true,
      opacity: 0,
      depthWrite: false,
      colorWrite: false,
      side: THREE.DoubleSide,
    });
    if (entry.kind === "spread") {
      const curve = new THREE.CatmullRomCurve3([
        new THREE.Vector3(-3.30, -0.05, 0), new THREE.Vector3(-1.65, 0.16, 0.12),
        new THREE.Vector3(0, 0.25, 0.16), new THREE.Vector3(1.65, 0.16, 0.12),
        new THREE.Vector3(3.30, -0.05, 0),
      ]);
      const visual = new THREE.Mesh(new THREE.TubeGeometry(curve, 48, 0.13, 12, false), visualMaterial);
      marker.add(visual);
      const target = new THREE.Mesh(new THREE.TubeGeometry(curve, 48, 0.34, 10, false), hitMaterial);
      target.userData.marker = marker;
      marker.add(target);
      markerTargets.push(target);
    } else {
      for (const z of [-0.78, 0.78]) {
        const visual = new THREE.Mesh(new THREE.TorusGeometry(0.48, 0.11, 10, 28), visualMaterial);
        visual.position.z = z;
        marker.add(visual);
        const target = new THREE.Mesh(new THREE.TorusGeometry(0.48, 0.23, 8, 24), hitMaterial);
        target.position.copy(visual.position);
        target.userData.marker = marker;
        marker.add(target);
        markerTargets.push(target);
      }
    }
    const targetHalo = new THREE.Mesh(
      new THREE.TorusGeometry(entry.kind === "spread" ? 0.8 : 0.67, 0.045, 8, 32),
      new THREE.MeshBasicMaterial({ color: 0xf0a323, transparent: true, opacity: 0.8, depthTest: false }),
    );
    targetHalo.position.z = 1.02;
    targetHalo.visible = false;
    marker.add(targetHalo);
    marker.name = `motor-${entry.joint}`;
    marker.userData.metadata = entry;
    marker.userData.baseScale = marker.scale.clone();
    marker.userData.visualMaterial = visualMaterial;
    marker.userData.targetHalo = targetHalo;

    const parent = segments.get(entry.segment) || handRoot;
    const worldPosition = handRoot.localToWorld(new THREE.Vector3(...entry.position));
    parent.updateMatrixWorld(true);
    marker.position.copy(parent.worldToLocal(worldPosition));
    parent.add(marker);
    markerMeshes.push(marker);
    markerByJoint.set(entry.joint, marker);
  }
  viewer.dataset.markerCount = String(markerMeshes.length);
  viewer.dataset.hitTargetCount = String(markerTargets.length);
}

function markerMaterial(color) {
  return new THREE.MeshStandardMaterial({
    color,
    emissive: 0x073744,
    emissiveIntensity: 0.55,
    roughness: 0.27,
    metalness: 0.5,
  });
}

function buildBoardLabels(entries) {
  const container = document.querySelector("#board-labels");
  for (let offset = 0; offset < 6; offset += 1) {
    const label = document.createElement("div");
    label.className = "board-label";
    label.textContent = `0x${(boardBase + offset).toString(16).padStart(2, "0").toUpperCase()}`;
    label._markers = entries
      .filter((entry) => entry.board_offset === offset)
      .map((entry) => markerByJoint.get(entry.joint));
    container.appendChild(label);
  }
}

function onPointerDown(event) {
  if (event.button !== 0) return;
  const marker = pickMarker(event);
  pointerDown = {
    pointerId: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
    currentX: event.clientX,
    currentY: event.clientY,
    marker,
    starting: false,
    started: false,
    startPromise: null,
  };
  canvas.setPointerCapture(event.pointerId);
  if (marker) selectMarker(marker);
}

function onPointerMove(event) {
  if (pointerDown && pointerDown.pointerId === event.pointerId) {
    pointerDown.currentX = event.clientX;
    pointerDown.currentY = event.clientY;
    const distance = Math.hypot(event.clientX - pointerDown.startX, event.clientY - pointerDown.startY);
    if (pointerDown.marker && distance > 5 && !pointerDown.starting) {
      const drag = pointerDown;
      drag.starting = true;
      drag.startPromise = beginJointDrag(drag)
        .then(() => {
          drag.started = true;
          if (pointerDown === drag) updateLocalDrag(drag);
        })
        .catch(showBridgeError);
    } else if (pointerDown.started) {
      updateLocalDrag(pointerDown);
    }
    return;
  }
  setHoveredMarker(pickMarker(event));
}

async function onPointerUp(event) {
  const drag = pointerDown;
  pointerDown = null;
  if (!drag || drag.pointerId !== event.pointerId) return;
  if (canvas.hasPointerCapture(event.pointerId)) canvas.releasePointerCapture(event.pointerId);
  if (drag.startPromise) await drag.startPromise;
  if (drag.started && activeDrag) {
    updateLocalDrag(drag);
    await finishJointDrag(false);
  }
}

async function cancelActivePointer() {
  const drag = pointerDown;
  pointerDown = null;
  if (drag?.startPromise) await drag.startPromise;
  if (activeDrag) await finishJointDrag(true);
}

async function beginJointDrag(drag) {
  const entry = drag.marker.userData.metadata;
  const measured = feedbackAngles.get(entry.joint);
  if (!Number.isFinite(measured)) throw new Error(`No live feedback for ${entry.label}`);
  await window.pywebview.api.begin_drag(entry.joint, nextSequence());
  activeDrag = { joint: entry.joint, entry, startAngle: measured, target: measured };
  controls.enabled = false;
  canvas.classList.add("joint-dragging");
  setConnectionStatus("COMMANDING", "commanding");
}

function updateLocalDrag(drag) {
  if (!activeDrag) return;
  const entry = activeDrag.entry;
  const pixelDelta = entry.drag_axis === "horizontal"
    ? drag.currentX - drag.startX
    : drag.startY - drag.currentY;
  const limits = entry.limits || [0, 100];
  activeDrag.target = THREE.MathUtils.clamp(
    activeDrag.startAngle + pixelDelta * Number(entry.drag_degrees_per_pixel),
    Number(limits[0]),
    Number(limits[1]),
  );
  targetAngles.set(activeDrag.joint, activeDrag.target);
  updateTargetIndicators();
  updateSelectionPanel();
  queueDragUpdate();
}

function queueDragUpdate() {
  if (!activeDrag) return;
  const delay = Math.max(0, 50 - (performance.now() - lastDragSentAt));
  if (delay === 0) {
    sendQueuedDragUpdate();
  } else if (queuedDragTimer === null) {
    queuedDragTimer = window.setTimeout(sendQueuedDragUpdate, delay);
  }
}

function sendQueuedDragUpdate() {
  queuedDragTimer = null;
  if (!activeDrag) return;
  const joint = activeDrag.joint;
  const target = activeDrag.target;
  lastDragSentAt = performance.now();
  dragSendChain = dragSendChain
    .then(() => window.pywebview.api.update_drag(joint, target, nextSequence()))
    .catch(showBridgeError);
}

async function finishJointDrag(cancelled) {
  if (!activeDrag) return;
  if (queuedDragTimer !== null) {
    clearTimeout(queuedDragTimer);
    queuedDragTimer = null;
  }
  const { joint, target } = activeDrag;
  activeDrag = null;
  controls.enabled = true;
  canvas.classList.remove("joint-dragging");
  try {
    await dragSendChain;
    if (cancelled) {
      await window.pywebview.api.cancel_drag(joint, nextSequence());
      targetAngles.delete(joint);
    } else {
      await window.pywebview.api.end_drag(joint, target, nextSequence());
      targetAngles.set(joint, target);
    }
  } catch (error) {
    showBridgeError(error);
  }
  updateTargetIndicators();
}

function nextSequence() {
  requestSequence += 1;
  return requestSequence;
}

async function waitForBridge() {
  if (window.pywebview?.api) return;
  await new Promise((resolve, reject) => {
    const timeout = window.setTimeout(() => reject(new Error("Dashboard bridge did not initialize")), 8000);
    window.addEventListener("pywebviewready", () => {
      clearTimeout(timeout);
      resolve();
    }, { once: true });
  });
}

async function pollBridgeState() {
  if (stateRequestActive) return;
  stateRequestActive = true;
  try {
    const state = await window.pywebview.api.get_state();
    applyBridgeState(state);
  } catch (error) {
    showBridgeError(error);
  } finally {
    stateRequestActive = false;
    window.setTimeout(pollBridgeState, 50);
  }
}

function applyBridgeState(state) {
  bridgeState = state;
  if (state.hand !== hand) {
    showBridgeError(new Error("Dashboard hand selection changed"));
    return;
  }
  for (const [joint, jointState] of Object.entries(state.joints || {})) {
    if (Number.isFinite(jointState.measured_deg)) feedbackAngles.set(joint, Number(jointState.measured_deg));
    if (!activeDrag || activeDrag.joint !== joint) {
      if (Number.isFinite(jointState.target_deg)) targetAngles.set(joint, Number(jointState.target_deg));
      else if (jointState.status !== "moving") targetAngles.delete(joint);
    }
  }
  if (state.error) {
    setConnectionStatus("MOTION ERROR", "error");
    document.querySelector("#connection-detail").textContent = state.error;
  } else if (state.connected && state.receiving) {
    setConnectionStatus(state.busy ? "BUSY" : "LIVE FEEDBACK", state.busy ? "commanding" : "live");
    document.querySelector("#connection-detail").textContent = state.busy
      ? `Motion owner: ${state.owner}`
      : "Encoder pose is controlling the model";
  } else {
    setConnectionStatus("DISCONNECTED", "error");
    document.querySelector("#connection-detail").textContent = "Reconnect from the Simple Dashboard";
  }
  updateTargetIndicators();
  updateSelectionPanel();
}

function showBridgeError(error) {
  const message = error?.message || String(error);
  setConnectionStatus("BRIDGE ERROR", "error");
  document.querySelector("#connection-detail").textContent = message;
  controls.enabled = true;
  canvas.classList.remove("joint-dragging");
}

function setConnectionStatus(text, state) {
  const badge = document.querySelector("#mode-badge");
  badge.textContent = text;
  badge.dataset.state = state;
}

function pickMarker(event) {
  const bounds = canvas.getBoundingClientRect();
  pointer.x = ((event.clientX - bounds.left) / bounds.width) * 2 - 1;
  pointer.y = -((event.clientY - bounds.top) / bounds.height) * 2 + 1;
  raycaster.setFromCamera(pointer, camera);
  return raycaster.intersectObjects(markerTargets, false)[0]?.object.userData.marker || null;
}

function setHoveredMarker(marker) {
  if (hoveredMarker === marker) return;
  if (hoveredMarker && hoveredMarker !== selectedMarker) setMarkerState(hoveredMarker, "normal");
  hoveredMarker = marker;
  if (hoveredMarker && hoveredMarker !== selectedMarker) setMarkerState(hoveredMarker, "hover");
  canvas.style.cursor = marker ? "pointer" : "grab";
}

function selectMarker(marker) {
  if (selectedMarker && selectedMarker !== marker) setMarkerState(selectedMarker, "normal");
  selectedMarker = marker;
  if (selectedMarker) setMarkerState(selectedMarker, "selected");
  updateSelectionPanel();
}

function updateSelectionPanel() {
  if (!selectedMarker) {
    document.querySelector("#selection-name").textContent = "None";
    for (const id of ["selection-board", "selection-motor", "selection-side", "selection-measured", "selection-target"])
      document.querySelector(`#${id}`).textContent = "--";
    return;
  }
  const entry = selectedMarker.userData.metadata;
  document.querySelector("#selection-name").textContent = entry.label;
  document.querySelector("#selection-board").textContent = `0x${entry.boardId.toString(16).padStart(2, "0").toUpperCase()}`;
  document.querySelector("#selection-motor").textContent = String(entry.motor);
  document.querySelector("#selection-side").textContent = titleCase(entry.side);
  document.querySelector("#selection-measured").textContent = formatAngle(feedbackAngles.get(entry.joint));
  document.querySelector("#selection-target").textContent = formatAngle(targetAngles.get(entry.joint));
  document.querySelector("#drag-hint").textContent = entry.drag_axis === "horizontal"
    ? "Drag left/right to command spread"
    : "Drag up/down to command this joint";
}

function setMarkerState(marker, state) {
  const selected = state === "selected";
  const hovered = state === "hover";
  const material = marker.userData.visualMaterial;
  material.color.setHex(selected ? 0xe5a93d : hovered ? 0x55cee2 : 0x17a6c2);
  material.emissive.setHex(selected ? 0x6b3f00 : 0x073744);
  material.emissiveIntensity = selected ? 1.05 : hovered ? 0.85 : 0.55;
  marker.scale.copy(marker.userData.baseScale).multiplyScalar(selected ? 1.25 : hovered ? 1.13 : 1);
}

function updateTargetIndicators() {
  for (const marker of markerMeshes) {
    marker.userData.targetHalo.visible = targetAngles.has(marker.userData.metadata.joint);
  }
}

function applyRigPose() {
  const spreadEntry = metadataByJoint.get("finger_spread");
  const spreadAngle = displayAngles.get("finger_spread") || 0;
  for (const [finger, pivot] of spreadPivots) {
    const coupling = Number(spreadEntry.couplings?.[finger] || 0);
    pivot.rotation.z = THREE.MathUtils.degToRad(spreadAngle * coupling);
  }
  for (const [joint, pivot] of jointPivots) {
    if (joint === "finger_spread") continue;
    const angle = displayAngles.get(joint) || 0;
    pivot.quaternion.setFromAxisAngle(
      pivot.userData.axis,
      THREE.MathUtils.degToRad(angle * pivot.userData.visualSign),
    );
  }
}

function resetView() {
  fitView(true);
}

function fitView(animate = false) {
  const bounds = new THREE.Box3().setFromObject(handRoot);
  const sphere = bounds.getBoundingSphere(new THREE.Sphere());
  const distance = (sphere.radius / Math.sin(THREE.MathUtils.degToRad(camera.fov * 0.5))) * 1.25;
  const destination = sphere.center.clone().add(new THREE.Vector3(0.25 * mirror, 0.07, 1).normalize().multiplyScalar(distance));
  const fittedTarget = sphere.center.clone();
  if (!animate) {
    camera.position.copy(destination);
    controls.target.copy(fittedTarget);
    controls.update();
    return;
  }
  const startPosition = camera.position.clone();
  const startTarget = controls.target.clone();
  const started = performance.now();
  function step(now) {
    const t = Math.min(1, (now - started) / 320);
    const eased = 1 - Math.pow(1 - t, 3);
    camera.position.lerpVectors(startPosition, destination, eased);
    controls.target.lerpVectors(startTarget, fittedTarget, eased);
    if (t < 1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}

function resizeRenderer() {
  const width = viewer.clientWidth;
  const height = viewer.clientHeight;
  renderer.setSize(width, height, false);
  camera.aspect = width / Math.max(height, 1);
  camera.updateProjectionMatrix();
}

function render(now = performance.now()) {
  const delta = Math.min((now - lastRenderAt) / 1000, 0.1);
  lastRenderAt = now;
  const blend = 1 - Math.exp(-12 * delta);
  for (const [joint, measured] of feedbackAngles) {
    const displayed = displayAngles.get(joint) ?? measured;
    displayAngles.set(joint, THREE.MathUtils.lerp(displayed, measured, blend));
  }
  applyRigPose();
  controls.update();
  updateBoardLabels();
  renderer.render(scene, camera);
  if (document.body.dataset.renderReady !== "true") document.body.dataset.renderReady = "true";
}

function updateBoardLabels() {
  if (document.querySelector("#board-labels").hidden) return;
  const width = viewer.clientWidth;
  const height = viewer.clientHeight;
  document.querySelectorAll(".board-label").forEach((label) => {
    const world = new THREE.Vector3();
    const point = new THREE.Vector3();
    for (const marker of label._markers) world.add(marker.getWorldPosition(point));
    world.multiplyScalar(1 / Math.max(1, label._markers.length));
    world.project(camera);
    const visible = world.z > -1 && world.z < 1;
    label.style.display = visible ? "block" : "none";
    label.style.left = `${(world.x * 0.5 + 0.5) * width}px`;
    label.style.top = `${(-world.y * 0.5 + 0.5) * height}px`;
  });
}

function formatAngle(value) {
  return Number.isFinite(value) ? `${Number(value).toFixed(2)}°` : "--";
}

function titleCase(value) {
  return value.charAt(0).toUpperCase() + value.slice(1);
}
