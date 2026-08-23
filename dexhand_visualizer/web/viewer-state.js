const FINGER_NAMES = ["thumb", "index", "middle", "ring", "little"];

export function normalizeMetadata(entries, hand) {
  const boardBase = hand === "left" ? 0x01 : 0x07;
  return entries.map((entry) => ({
    ...entry,
    boardId: boardBase + Number(entry.board_offset),
    side: hand,
    finger: fingerName(entry.joint),
    jointLabel: jointName(entry.joint),
    motorId: `${hexAddress(boardBase + Number(entry.board_offset))} / M${entry.motor}`,
    affectedSegments: affectedSegments(entry.joint),
  }));
}

export function fingerName(joint) {
  if (joint === "finger_spread") return "All fingers";
  const finger = FINGER_NAMES.find((name) => joint.startsWith(`${name}_`));
  return finger ? titleCase(finger) : "Hand";
}

export function jointName(joint) {
  if (joint === "finger_spread") return "Spread";
  const suffix = joint.split("_").slice(1).join("_");
  if (suffix === "mcp" || suffix === "dip") return suffix.toUpperCase();
  return suffix.split("_").map(titleCase).join(" ");
}

export function affectedSegments(joint) {
  if (joint === "finger_spread") {
    return ["index-proximal", "middle-proximal", "ring-proximal", "little-proximal"];
  }
  if (joint === "thumb_rotation") return ["thumb-base", "thumb-proximal", "thumb-distal"];
  if (joint === "thumb_mcp") return ["thumb-proximal", "thumb-distal"];
  if (joint === "thumb_dip") return ["thumb-distal"];
  const [finger, kind] = joint.split("_");
  if (kind === "mcp") return [`${finger}-proximal`, `${finger}-distal`];
  if (kind === "dip") return [`${finger}-distal`];
  return [];
}

export function clampTarget(value, limits) {
  const minimum = Number(limits?.[0] ?? 0);
  const maximum = Number(limits?.[1] ?? 100);
  return Math.min(maximum, Math.max(minimum, Number(value)));
}

export class ViewerState {
  constructor(metadata) {
    this.metadata = metadata;
    this.byJoint = new Map(metadata.map((entry) => [entry.joint, entry]));
    this.measured = new Map(metadata.map((entry) => [entry.joint, null]));
    // Live command targets are transient; staged targets are persistent and
    // shared with the Simple Dashboard.
    this.targets = new Map();
    this.stagedTargets = new Map();
    this.stageDrafts = new Map();
    this.interactionMode = "live";
    this.stagedAction = emptyStagedAction();
    this.selectedJoint = null;
    this.hoveredJoint = null;
    this.connection = {
      phase: "connecting",
      connected: false,
      receiving: false,
      busy: false,
      owner: null,
      error: null,
      detail: "Connecting to the Simple Dashboard...",
    };
    this.listeners = new Set();
  }

  subscribe(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  emit(reason = "state") {
    for (const listener of this.listeners) listener(this, reason);
  }

  select(joint) {
    const next = this.byJoint.has(joint) ? joint : null;
    if (this.selectedJoint === next) return;
    this.selectedJoint = next;
    this.emit("selection");
  }

  hover(joint) {
    const next = this.byJoint.has(joint) ? joint : null;
    if (this.hoveredJoint === next) return;
    this.hoveredJoint = next;
    this.emit("hover");
  }

  setMeasuredAngles(angles) {
    for (const [joint, value] of Object.entries(angles || {})) {
      if (this.byJoint.has(joint) && value !== null && Number.isFinite(Number(value))) {
        this.measured.set(joint, Number(value));
      }
    }
    this.emit("feedback");
  }

  setTarget(joint, value) {
    const entry = this.byJoint.get(joint);
    if (!entry) return null;
    const target = clampTarget(value, entry.limits);
    this.targets.set(joint, target);
    this.emit("target");
    return target;
  }

  setInteractionMode(mode) {
    const next = mode === "stage" ? "stage" : "live";
    if (next === this.interactionMode) return;
    this.interactionMode = next;
    this.emit("interaction-mode");
  }

  setStageDraft(joint, value) {
    const entry = this.byJoint.get(joint);
    if (!entry) return null;
    const target = clampTarget(value, entry.limits);
    this.stageDrafts.set(joint, target);
    this.emit("stage-draft");
    return target;
  }

  clearStageDraft(joint) {
    if (this.stageDrafts.delete(joint)) this.emit("stage-draft");
  }

  stagedTarget(joint) {
    return this.stageDrafts.get(joint) ?? this.stagedTargets.get(joint) ?? null;
  }

  poseAngle(joint) {
    if (this.interactionMode === "stage") {
      const staged = this.stagedTarget(joint);
      if (Number.isFinite(staged)) return staged;
    }
    return this.measured.get(joint) ?? null;
  }

  applyStagedAction(stagedAction) {
    if (!stagedAction || typeof stagedAction !== "object") return;
    const targets = new Map();
    for (const entry of stagedAction.targets || []) {
      if (!this.byJoint.has(entry.joint) || !Number.isFinite(entry.target_deg)) continue;
      targets.set(entry.joint, Number(entry.target_deg));
    }
    this.stagedTargets = targets;
    for (const joint of [...this.stageDrafts.keys()]) {
      if (!this.byJoint.has(joint)) this.stageDrafts.delete(joint);
    }
    this.stagedAction = { ...emptyStagedAction(), ...stagedAction, targets: stagedAction.targets || [] };
    if (!this.stagedAction.editable) this.interactionMode = "stage";
    this.emit("staged-action");
  }

  clearTarget(joint) {
    if (this.targets.delete(joint)) this.emit("target");
  }

  applyBridgeState(bridgeState) {
    for (const [joint, jointState] of Object.entries(bridgeState.joints || {})) {
      if (!this.byJoint.has(joint)) continue;
      if (Number.isFinite(jointState.measured_deg)) {
        this.measured.set(joint, Number(jointState.measured_deg));
      }
      if (Number.isFinite(jointState.target_deg)) {
        this.targets.set(joint, Number(jointState.target_deg));
      } else if (jointState.status !== "moving") {
        this.targets.delete(joint);
      }
    }

    const hasError = Boolean(bridgeState.error);
    const isLive = Boolean(bridgeState.connected && bridgeState.receiving);
    const isBusy = Boolean(bridgeState.busy);
    this.connection = {
      phase: hasError ? "error" : isLive ? (isBusy ? "commanding" : "live") : "disconnected",
      connected: Boolean(bridgeState.connected),
      receiving: Boolean(bridgeState.receiving),
      busy: isBusy,
      owner: bridgeState.owner || null,
      error: bridgeState.error || null,
      detail: hasError
        ? String(bridgeState.error)
        : isLive
          ? (isBusy ? `Motion owner: ${bridgeState.owner || "viewer"}` : "Encoder feedback active")
          : "Reconnect from the Simple Dashboard",
    };
    this.applyStagedAction(bridgeState.staged_action);
    this.emit("bridge");
  }

  setBridgeError(error) {
    const message = error?.message || String(error);
    this.connection = {
      ...this.connection,
      phase: "error",
      error: message,
      detail: message,
    };
    this.emit("bridge-error");
  }

  canCommand(joint) {
    const measured = this.measured.get(joint);
    const connection = this.connection;
    return this.byJoint.has(joint)
      && Number.isFinite(measured)
      && connection.connected
      && connection.receiving
      && !connection.error
      && (!connection.busy || connection.owner === `viewer:${joint}`);
  }

  canStage(joint) {
    return this.byJoint.has(joint)
      && Number.isFinite(this.measured.get(joint))
      && Boolean(this.stagedAction.editable)
      && this.connection.connected
      && this.connection.receiving
      && !this.connection.error;
  }

  commandDisabledReason(joint) {
    if (this.interactionMode === "stage") {
      if (!this.byJoint.has(joint)) return "Select a joint to stage a target";
      if (this.connection.error) return this.connection.error;
      if (!this.connection.connected || !this.connection.receiving) return "Live feedback required";
      if (!Number.isFinite(this.measured.get(joint))) return "Measured angle unavailable";
      if (!this.stagedAction.editable) return "The staged action is locked while running";
      return "Drag to preview; release to add or update the staged target";
    }
    if (!this.byJoint.has(joint)) return "Select a joint to set a target";
    if (this.connection.error) return this.connection.error;
    if (!this.connection.connected || !this.connection.receiving) return "Live feedback required";
    if (!Number.isFinite(this.measured.get(joint))) return "Measured angle unavailable";
    if (this.connection.busy && this.connection.owner !== `viewer:${joint}`) return "Another motion is active";
    return "Drag the selected cyan gizmo or use this slider";
  }

  jointSnapshot(joint) {
    return {
      measured: this.measured.get(joint) ?? null,
      displayed: this.measured.get(joint) ?? null,
      target: this.targets.get(joint) ?? null,
      stagedTarget: this.stagedTarget(joint),
      interactionMode: this.interactionMode,
    };
  }
}

function emptyStagedAction() {
  return {
    targets: [],
    phase: "idle",
    run_id: 0,
    initiator: null,
    editable: true,
    can_run: false,
    can_stop: false,
    disabled_reason: "Stage at least one joint",
    settings: null,
    result: null,
    error: null,
  };
}

export function hexAddress(value) {
  return `0x${Number(value).toString(16).padStart(2, "0").toUpperCase()}`;
}

function titleCase(value) {
  return value.charAt(0).toUpperCase() + value.slice(1);
}
