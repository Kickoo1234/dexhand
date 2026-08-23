import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const COLORS = {
  viewport: 0xe7eaec,
  shell: 0xf4f3ef,
  graphite: 0x2b3237,
  rubber: 0x151a1d,
  metal: 0x737d83,
  marker: 0x667279,
  cyan: 0x00a6c7,
};

export class HandRenderer {
  constructor(canvas, viewer, metadata, state, hand) {
    this.canvas = canvas;
    this.viewer = viewer;
    this.metadata = metadata;
    this.state = state;
    this.hand = hand;
    this.mirror = hand === "left" ? 1 : -1;
    this.jointPivots = new Map();
    this.spreadPivots = new Map();
    this.segments = new Map();
    this.markers = new Map();
    this.markerTargets = [];
    this.gizmoTargets = [];
    this.displayAngles = new Map(metadata.map((entry) => [entry.joint, 0]));
    this.raycaster = new THREE.Raycaster();
    this.pointer = new THREE.Vector2();
    this.lastRenderAt = performance.now();
    this.cameraTween = null;
    this.onFrame = null;

    this.renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      powerPreference: "high-performance",
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.04;
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(COLORS.viewport);
    this.scene.fog = new THREE.Fog(COLORS.viewport, 31, 50);
    this.camera = new THREE.PerspectiveCamera(33, 1, 0.1, 100);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.075;
    this.controls.minDistance = 10;
    this.controls.maxDistance = 38;
    this.controls.minPolarAngle = 0.35;
    this.controls.maxPolarAngle = Math.PI - 0.25;

    this.materials = {
      shell: new THREE.MeshStandardMaterial({ color: COLORS.shell, roughness: 0.76, metalness: 0.02 }),
      structure: new THREE.MeshStandardMaterial({ color: COLORS.graphite, roughness: 0.62, metalness: 0.24 }),
      rubber: new THREE.MeshStandardMaterial({ color: COLORS.rubber, roughness: 0.9, metalness: 0.02 }),
      joint: new THREE.MeshStandardMaterial({ color: COLORS.metal, roughness: 0.5, metalness: 0.48 }),
    };

    this.configureScene();
    this.handRoot = new THREE.Group();
    this.handRoot.name = "dexhand-model";
    this.handRoot.scale.x = this.mirror;
    this.scene.add(this.handRoot);
    this.buildHand();
    this.buildMarkers();
    this.resetView(false);
    this.resize();

    this.unsubscribe = this.state.subscribe((_nextState, reason) => {
      if (["selection", "hover", "target", "stage-draft", "staged-action", "bridge"].includes(reason)) {
        this.syncInteractionState();
      }
    });
    this.syncInteractionState();
    this.renderer.setAnimationLoop((now) => this.render(now));
  }

  configureScene() {
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x778087, 1.65));

    const key = new THREE.DirectionalLight(0xffffff, 3.15);
    key.position.set(-9, 15, 12);
    key.castShadow = true;
    key.shadow.mapSize.set(2048, 2048);
    key.shadow.camera.left = -14;
    key.shadow.camera.right = 14;
    key.shadow.camera.top = 17;
    key.shadow.camera.bottom = -11;
    key.shadow.bias = -0.0003;
    key.shadow.normalBias = 0.035;
    this.scene.add(key);

    const fill = new THREE.DirectionalLight(0xffffff, 1.05);
    fill.position.set(11, 8, 7);
    this.scene.add(fill);

    const edge = new THREE.DirectionalLight(0xf3f5f6, 0.75);
    edge.position.set(2, 11, -10);
    this.scene.add(edge);

    const floor = new THREE.Mesh(
      new THREE.PlaneGeometry(70, 70),
      new THREE.MeshStandardMaterial({ color: 0xdfe3e5, roughness: 0.98, metalness: 0 }),
    );
    floor.rotation.x = -Math.PI / 2;
    floor.position.y = -5.8;
    floor.receiveShadow = true;
    this.scene.add(floor);
    this.scene.add(this.createContactShadow());
  }

  createContactShadow() {
    const shadowCanvas = document.createElement("canvas");
    shadowCanvas.width = 256;
    shadowCanvas.height = 256;
    const context = shadowCanvas.getContext("2d");
    const gradient = context.createRadialGradient(128, 128, 12, 128, 128, 124);
    gradient.addColorStop(0, "rgba(25, 31, 35, 0.24)");
    gradient.addColorStop(0.5, "rgba(25, 31, 35, 0.08)");
    gradient.addColorStop(1, "rgba(25, 31, 35, 0)");
    context.fillStyle = gradient;
    context.fillRect(0, 0, 256, 256);
    const texture = new THREE.CanvasTexture(shadowCanvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    const shadow = new THREE.Mesh(
      new THREE.PlaneGeometry(10, 7),
      new THREE.MeshBasicMaterial({ map: texture, transparent: true, depthWrite: false }),
    );
    shadow.rotation.x = -Math.PI / 2;
    shadow.position.set(0, -5.77, -0.15);
    shadow.renderOrder = 1;
    return shadow;
  }

  buildHand() {
    const byJoint = new Map(this.metadata.map((entry) => [entry.joint, entry]));
    const palm = roundedPanel(7.3, 6.9, 1.05, 0.85, this.materials.structure);
    palm.position.set(0, 0.15, 0);
    setShadows(palm);
    this.handRoot.add(palm);
    const palmShell = roundedPanel(6.25, 5.45, 0.33, 0.72, this.materials.shell);
    palmShell.position.set(0, 0.35, 0.69);
    setShadows(palmShell);
    this.handRoot.add(palmShell);
    const wrist = roundedPanel(5.45, 3.1, 1.18, 1.1, this.materials.rubber);
    wrist.position.set(0, -4.35, -0.05);
    setShadows(wrist);
    this.handRoot.add(wrist);
    const plate = new THREE.Mesh(new THREE.BoxGeometry(3.8, 0.18, 0.9), this.materials.joint);
    plate.position.set(0, 3.37, 0.02);
    setShadows(plate);
    this.handRoot.add(plate);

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
      spreadPivot.position.copy(mcpPosition);
      this.handRoot.add(spreadPivot);
      this.spreadPivots.set(finger.name, spreadPivot);

      const mcpPivot = this.createJointPivot(mcpEntry, new THREE.Vector3());
      spreadPivot.add(mcpPivot);
      const proximalLength = dipPosition.y - mcpPosition.y;
      const proximal = fingerSegmentLocal(proximalLength, finger.radius, this.materials);
      mcpPivot.add(proximal);
      this.registerSegment(`${finger.name}-proximal`, proximal);
      this.addJointAxle(mcpPivot, new THREE.Vector3());

      const dipPivot = this.createJointPivot(dipEntry, new THREE.Vector3(0, proximalLength, 0));
      mcpPivot.add(dipPivot);
      const distal = fingerSegmentLocal(finger.tip - dipPosition.y, finger.radius * 0.94, this.materials);
      dipPivot.add(distal);
      this.registerSegment(`${finger.name}-distal`, distal);
      this.addJointAxle(dipPivot, new THREE.Vector3());
    }

    const thumbRotation = byJoint.get("thumb_rotation");
    const thumbMcp = byJoint.get("thumb_mcp");
    const thumbDip = byJoint.get("thumb_dip");
    const rotationPosition = new THREE.Vector3(...thumbRotation.pivot);
    const mcpPosition = new THREE.Vector3(...thumbMcp.pivot);
    const dipPosition = new THREE.Vector3(...thumbDip.pivot);
    const tipPosition = new THREE.Vector3(-6.15, 6.65, 0);

    const rotationPivot = this.createJointPivot(thumbRotation, rotationPosition);
    this.handRoot.add(rotationPivot);
    const thumbBase = fingerSegmentBetweenLocal(
      new THREE.Vector3(), mcpPosition.clone().sub(rotationPosition), 0.82, this.materials,
    );
    rotationPivot.add(thumbBase);
    this.registerSegment("thumb-base", thumbBase);
    this.addJointAxle(rotationPivot, new THREE.Vector3(), 1.05);

    const mcpPivot = this.createJointPivot(thumbMcp, mcpPosition.clone().sub(rotationPosition));
    rotationPivot.add(mcpPivot);
    const thumbProximal = fingerSegmentBetweenLocal(
      new THREE.Vector3(), dipPosition.clone().sub(mcpPosition), 0.78, this.materials,
    );
    mcpPivot.add(thumbProximal);
    this.registerSegment("thumb-proximal", thumbProximal);
    this.addJointAxle(mcpPivot, new THREE.Vector3(), 0.95);

    const dipPivot = this.createJointPivot(thumbDip, dipPosition.clone().sub(mcpPosition));
    mcpPivot.add(dipPivot);
    const thumbDistal = fingerSegmentBetweenLocal(
      new THREE.Vector3(), tipPosition.clone().sub(dipPosition), 0.72, this.materials,
    );
    dipPivot.add(thumbDistal);
    this.registerSegment("thumb-distal", thumbDistal);
    this.addJointAxle(dipPivot, new THREE.Vector3(), 0.88);
  }

  createJointPivot(entry, position) {
    const pivot = new THREE.Group();
    pivot.name = `pivot-${entry.joint}`;
    pivot.position.copy(position);
    pivot.userData.axis = new THREE.Vector3(...entry.axis).normalize();
    pivot.userData.visualSign = Number(entry.visual_sign ?? 1);
    this.jointPivots.set(entry.joint, pivot);
    return pivot;
  }

  addJointAxle(parent, position, length = 0.86) {
    const axle = new THREE.Mesh(new THREE.CylinderGeometry(0.23, 0.23, length, 18), this.materials.joint);
    axle.position.copy(position);
    axle.rotation.x = Math.PI / 2;
    setShadows(axle);
    parent.add(axle);
  }

  registerSegment(name, group) {
    group.name = name;
    group.traverse((object) => {
      if (!object.isMesh || !object.material) return;
      object.material = object.material.clone();
      object.userData.baseColor = object.material.color?.clone();
      object.userData.baseEmissive = object.material.emissive?.clone();
      object.userData.baseEmissiveIntensity = object.material.emissiveIntensity || 0;
    });
    this.segments.set(name, group);
  }

  buildMarkers() {
    this.handRoot.updateMatrixWorld(true);
    for (const entry of this.metadata) {
      const marker = new THREE.Group();
      marker.name = `motor-${entry.joint}`;
      marker.userData.entry = entry;
      const material = new THREE.MeshStandardMaterial({
        color: COLORS.marker,
        emissive: 0x000000,
        roughness: 0.58,
        metalness: 0.25,
      });
      const dot = new THREE.Mesh(new THREE.SphereGeometry(entry.kind === "spread" ? 0.19 : 0.16, 18, 12), material);
      dot.renderOrder = 3;
      marker.add(dot);
      marker.userData.dot = dot;
      marker.userData.material = material;

      const hit = new THREE.Mesh(
        new THREE.SphereGeometry(entry.kind === "spread" ? 0.55 : 0.46, 12, 8),
        new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false, colorWrite: false }),
      );
      hit.userData.joint = entry.joint;
      hit.userData.role = "marker";
      marker.add(hit);
      this.markerTargets.push(hit);

      const gizmo = entry.kind === "spread" ? spreadGizmo() : jointGizmo(entry.axis);
      gizmo.userData.hitTarget.userData.joint = entry.joint;
      gizmo.userData.hitTarget.userData.role = "gizmo";
      this.gizmoTargets.push(gizmo.userData.hitTarget);
      gizmo.visible = false;
      marker.add(gizmo);
      marker.userData.gizmo = gizmo;

      const targetIndicator = new THREE.Mesh(
        new THREE.TorusGeometry(0.27, 0.025, 8, 28),
        new THREE.MeshBasicMaterial({ color: COLORS.cyan, transparent: true, opacity: 0.78, depthTest: false }),
      );
      targetIndicator.position.z = 0.02;
      targetIndicator.visible = false;
      targetIndicator.renderOrder = 4;
      marker.add(targetIndicator);
      marker.userData.targetIndicator = targetIndicator;

      const parent = this.segments.get(entry.segment) || this.handRoot;
      const worldPosition = this.handRoot.localToWorld(new THREE.Vector3(...entry.position));
      parent.updateMatrixWorld(true);
      marker.position.copy(parent.worldToLocal(worldPosition));
      parent.add(marker);
      this.markers.set(entry.joint, marker);
    }
    this.viewer.dataset.markerCount = String(this.markers.size);
    this.viewer.dataset.hitTargetCount = String(this.markerTargets.length + this.gizmoTargets.length);
  }

  syncInteractionState() {
    for (const [joint, marker] of this.markers) {
      const selected = joint === this.state.selectedJoint;
      const hovered = joint === this.state.hoveredJoint;
      const interactive = selected || hovered;
      marker.userData.material.color.setHex(interactive ? COLORS.cyan : COLORS.marker);
      marker.userData.material.emissive.setHex(interactive ? 0x00495a : 0x000000);
      marker.userData.material.emissiveIntensity = selected ? 0.7 : hovered ? 0.42 : 0;
      marker.userData.dot.scale.setScalar(selected ? 1.35 : hovered ? 1.55 : 1);
      marker.userData.gizmo.visible = selected;
      const hasVisibleTarget = this.state.interactionMode === "stage"
        ? Number.isFinite(this.state.stagedTarget(joint))
        : this.state.targets.has(joint);
      marker.userData.targetIndicator.visible = (
        hasVisibleTarget && !selected
      );
    }
    this.updateSegmentHighlights();
  }

  updateSegmentHighlights() {
    for (const segment of this.segments.values()) {
      segment.traverse((object) => {
        if (!object.isMesh || !object.material) return;
        if (object.userData.baseColor) object.material.color.copy(object.userData.baseColor);
        if (object.userData.baseEmissive) object.material.emissive.copy(object.userData.baseEmissive);
        object.material.emissiveIntensity = object.userData.baseEmissiveIntensity || 0;
      });
    }
    const entry = this.state.byJoint.get(this.state.selectedJoint);
    for (const segmentName of entry?.affectedSegments || []) {
      this.segments.get(segmentName)?.traverse((object) => {
        if (!object.isMesh || !object.userData.baseColor || !object.material?.emissive) return;
        object.material.color.lerp(new THREE.Color(COLORS.cyan), 0.09);
        object.material.emissive.setHex(0x006077);
        object.material.emissiveIntensity = 0.22;
      });
    }
  }

  pick(clientX, clientY) {
    const bounds = this.canvas.getBoundingClientRect();
    this.pointer.x = ((clientX - bounds.left) / bounds.width) * 2 - 1;
    this.pointer.y = -((clientY - bounds.top) / bounds.height) * 2 + 1;
    this.raycaster.setFromCamera(this.pointer, this.camera);
    // The selected gizmo is authoritative wherever its grab band overlaps the
    // compact marker. Otherwise Three.js distance sorting can classify a ring
    // drag as a marker/camera gesture on tightly spaced fingers.
    const selectedMarker = this.markers.get(this.state.selectedJoint);
    const selectedGizmo = selectedMarker?.userData.gizmo?.userData.hitTarget;
    const gizmoIntersection = selectedGizmo
      ? this.raycaster.intersectObject(selectedGizmo, false)[0]
      : null;
    if (gizmoIntersection) {
      return { joint: this.state.selectedJoint, role: "gizmo" };
    }

    const markerIntersection = this.raycaster.intersectObjects(this.markerTargets, false)[0];
    if (markerIntersection) {
      return { joint: markerIntersection.object.userData.joint, role: "marker" };
    }
    return null;
  }

  projectJoint(joint) {
    const marker = this.markers.get(joint);
    if (!marker) return null;
    const point = marker.getWorldPosition(new THREE.Vector3()).project(this.camera);
    if (point.z < -1 || point.z > 1) return null;
    return {
      x: (point.x * 0.5 + 0.5) * this.viewer.clientWidth,
      y: (-point.y * 0.5 + 0.5) * this.viewer.clientHeight,
    };
  }

  projectJoints(joints) {
    const world = new THREE.Vector3();
    const scratch = new THREE.Vector3();
    let count = 0;
    for (const joint of joints) {
      const marker = this.markers.get(joint);
      if (!marker) continue;
      world.add(marker.getWorldPosition(scratch));
      count += 1;
    }
    if (!count) return null;
    world.multiplyScalar(1 / count).project(this.camera);
    if (world.z < -1 || world.z > 1) return null;
    return {
      x: (world.x * 0.5 + 0.5) * this.viewer.clientWidth,
      y: (-world.y * 0.5 + 0.5) * this.viewer.clientHeight,
    };
  }

  setControlsEnabled(enabled) {
    this.controls.enabled = enabled;
  }

  fitView(animate = true) {
    const direction = this.camera.position.clone().sub(this.controls.target).normalize();
    this.moveCamera(direction.lengthSq() > 0 ? direction : this.canonicalDirection(), animate);
  }

  resetView(animate = true) {
    this.moveCamera(this.canonicalDirection(), animate);
  }

  canonicalDirection() {
    return new THREE.Vector3(0.52 * this.mirror, 0.18, 1).normalize();
  }

  moveCamera(direction, animate) {
    const bounds = new THREE.Box3().setFromObject(this.handRoot);
    const sphere = bounds.getBoundingSphere(new THREE.Sphere());
    const distance = (sphere.radius / Math.sin(THREE.MathUtils.degToRad(this.camera.fov * 0.5))) * 1.08;
    const destinationTarget = sphere.center.clone();
    const destinationPosition = destinationTarget.clone().add(direction.clone().normalize().multiplyScalar(distance));
    if (!animate) {
      this.camera.position.copy(destinationPosition);
      this.controls.target.copy(destinationTarget);
      this.controls.update();
      return;
    }
    this.cameraTween = {
      started: performance.now(),
      duration: 380,
      startPosition: this.camera.position.clone(),
      startTarget: this.controls.target.clone(),
      destinationPosition,
      destinationTarget,
    };
  }

  focusJoint(joint, animate = true) {
    const marker = this.markers.get(joint);
    if (!marker) return;
    const destinationTarget = marker.getWorldPosition(new THREE.Vector3());
    const direction = this.camera.position.clone().sub(this.controls.target).normalize();
    const distance = Math.max(7, this.camera.position.distanceTo(this.controls.target));
    const destinationPosition = destinationTarget.clone().add(direction.multiplyScalar(distance));
    if (!animate) {
      this.camera.position.copy(destinationPosition);
      this.controls.target.copy(destinationTarget);
      this.controls.update();
      return;
    }
    this.cameraTween = {
      started: performance.now(),
      duration: 320,
      startPosition: this.camera.position.clone(),
      startTarget: this.controls.target.clone(),
      destinationPosition,
      destinationTarget,
    };
  }

  cameraSnapshot() {
    return { position: this.camera.position.toArray(), target: this.controls.target.toArray() };
  }

  resize() {
    const width = this.viewer.clientWidth;
    const height = this.viewer.clientHeight;
    this.renderer.setSize(width, height, false);
    this.camera.aspect = width / Math.max(height, 1);
    this.camera.updateProjectionMatrix();
  }

  render(now = performance.now()) {
    const delta = Math.min((now - this.lastRenderAt) / 1000, 0.1);
    this.lastRenderAt = now;
    const blend = 1 - Math.exp(-12 * delta);
    for (const joint of this.state.measured.keys()) {
      const poseAngle = this.state.poseAngle(joint);
      if (!Number.isFinite(poseAngle)) continue;
      const displayed = this.displayAngles.get(joint) ?? poseAngle;
      this.displayAngles.set(joint, THREE.MathUtils.lerp(displayed, poseAngle, blend));
    }
    this.applyRigPose();
    this.updateCameraTween(now);
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
    this.onFrame?.();
    if (document.body.dataset.renderReady !== "true") document.body.dataset.renderReady = "true";
  }

  updateCameraTween(now) {
    if (!this.cameraTween) return;
    const tween = this.cameraTween;
    const t = Math.min(1, (now - tween.started) / tween.duration);
    const eased = 1 - Math.pow(1 - t, 3);
    this.camera.position.lerpVectors(tween.startPosition, tween.destinationPosition, eased);
    this.controls.target.lerpVectors(tween.startTarget, tween.destinationTarget, eased);
    if (t >= 1) this.cameraTween = null;
  }

  applyRigPose() {
    const spreadEntry = this.state.byJoint.get("finger_spread");
    const spreadAngle = this.displayAngles.get("finger_spread") || 0;
    for (const [finger, pivot] of this.spreadPivots) {
      const coupling = Number(spreadEntry.couplings?.[finger] || 0);
      pivot.rotation.z = THREE.MathUtils.degToRad(spreadAngle * coupling);
    }
    for (const [joint, pivot] of this.jointPivots) {
      if (joint === "finger_spread") continue;
      const angle = this.displayAngles.get(joint) || 0;
      pivot.quaternion.setFromAxisAngle(
        pivot.userData.axis,
        THREE.MathUtils.degToRad(angle * pivot.userData.visualSign),
      );
    }
  }
}

function jointGizmo(axis) {
  const group = new THREE.Group();
  const material = new THREE.MeshBasicMaterial({
    color: COLORS.cyan,
    transparent: true,
    opacity: 0.9,
    depthTest: false,
  });
  const ring = new THREE.Mesh(new THREE.TorusGeometry(0.58, 0.055, 10, 48), material);
  ring.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), new THREE.Vector3(...axis).normalize());
  ring.renderOrder = 5;
  group.add(ring);
  const hitTarget = new THREE.Mesh(
    new THREE.TorusGeometry(0.58, 0.22, 8, 36),
    new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false, colorWrite: false }),
  );
  hitTarget.quaternion.copy(ring.quaternion);
  group.add(hitTarget);
  group.userData.hitTarget = hitTarget;
  return group;
}

function spreadGizmo() {
  const group = new THREE.Group();
  const curve = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-3.2, -0.05, 0),
    new THREE.Vector3(-1.6, 0.16, 0.1),
    new THREE.Vector3(0, 0.24, 0.14),
    new THREE.Vector3(1.6, 0.16, 0.1),
    new THREE.Vector3(3.2, -0.05, 0),
  ]);
  const mesh = new THREE.Mesh(
    new THREE.TubeGeometry(curve, 48, 0.055, 10, false),
    new THREE.MeshBasicMaterial({ color: COLORS.cyan, transparent: true, opacity: 0.9, depthTest: false }),
  );
  mesh.renderOrder = 5;
  group.add(mesh);
  const hitTarget = new THREE.Mesh(
    new THREE.TubeGeometry(curve, 36, 0.22, 8, false),
    new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false, colorWrite: false }),
  );
  group.add(hitTarget);
  group.userData.hitTarget = hitTarget;
  return group;
}

function fingerSegmentLocal(length, radius, materials) {
  return fingerSegmentBetweenLocal(
    new THREE.Vector3(0, 0.18, 0),
    new THREE.Vector3(0, Math.max(0.3, length - 0.18), 0),
    radius,
    materials,
  );
}

function fingerSegmentBetweenLocal(start, end, radius, materials) {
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
  shell.scale.z = 0.4;
  group.add(shell);
  return group;
}

function capsuleBetween(start, end, radius, material) {
  const direction = end.clone().sub(start);
  const length = Math.max(0.05, direction.length() - radius * 2);
  const mesh = new THREE.Mesh(new THREE.CapsuleGeometry(radius, length, 8, 18), material);
  mesh.position.copy(start).add(end).multiplyScalar(0.5);
  mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), direction.normalize());
  setShadows(mesh);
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

function setShadows(object) {
  object.castShadow = true;
  object.receiveShadow = true;
}
