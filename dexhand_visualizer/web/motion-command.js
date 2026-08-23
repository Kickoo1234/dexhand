import { clampTarget } from "./viewer-state.js";

export class MotionCommandController {
  constructor(api, state, options = {}) {
    this.api = api;
    this.state = state;
    this.onError = options.onError || (() => {});
    this.now = options.now || (() => performance.now());
    this.setTimer = options.setTimer || ((callback, delay) => window.setTimeout(callback, delay));
    this.clearTimer = options.clearTimer || ((timer) => window.clearTimeout(timer));
    this.minimumInterval = options.minimumInterval ?? 50;
    this.heartbeatInterval = options.heartbeatInterval ?? 1000;
    this.sequence = 0;
    this.active = null;
    this.timer = null;
    this.heartbeatTimer = null;
    this.lastSentAt = 0;
    this.sendChain = Promise.resolve();
  }

  get isActive() {
    return Boolean(this.active);
  }

  async begin(joint, source = "viewport") {
    if (this.active?.joint === joint) {
      if (this.active.startPromise) await this.active.startPromise;
      return this.active;
    }
    if (this.active) throw new Error("Another viewer command is already active");
    const staged = this.state.interactionMode === "stage";
    if (staged ? !this.state.canStage(joint) : !this.state.canCommand(joint)) {
      throw new Error(this.state.commandDisabledReason(joint));
    }
    const measured = this.state.measured.get(joint);
    const startAngle = staged ? (this.state.stagedTarget(joint) ?? measured) : measured;
    const session = {
      joint,
      source,
      kind: staged ? "stage" : "live",
      startAngle,
      target: startAngle,
      originalStagedTarget: this.state.stagedTargets.get(joint) ?? null,
      startPromise: null,
    };
    this.active = session;
    if (staged) {
      this.state.setStageDraft(joint, startAngle);
      return session;
    }
    session.startPromise = this.api.begin_drag(joint, this.nextSequence());
    try {
      await session.startPromise;
    } catch (error) {
      if (this.active === session) this.active = null;
      throw error;
    }
    session.startPromise = null;
    this.state.setTarget(joint, measured);
    this.startHeartbeat();
    return session;
  }

  update(value) {
    if (!this.active) return null;
    const entry = this.state.byJoint.get(this.active.joint);
    const target = clampTarget(value, entry?.limits);
    this.active.target = target;
    if (this.active.kind === "stage") {
      this.state.setStageDraft(this.active.joint, target);
      return target;
    }
    this.state.setTarget(this.active.joint, target);
    this.queueUpdate();
    return target;
  }

  queueUpdate() {
    if (!this.active) return;
    const delay = Math.max(0, this.minimumInterval - (this.now() - this.lastSentAt));
    if (delay === 0) {
      this.sendUpdate();
    } else if (this.timer === null) {
      this.timer = this.setTimer(() => this.sendUpdate(), delay);
    }
  }

  sendUpdate() {
    this.timer = null;
    if (!this.active) return;
    const { joint, target } = this.active;
    this.lastSentAt = this.now();
    this.sendChain = this.sendChain
      .then(() => this.api.update_drag(joint, target, this.nextSequence()))
      .catch((error) => {
        this.stopHeartbeat();
        this.onError(error);
      });
  }

  startHeartbeat() {
    if (this.heartbeatTimer !== null || this.heartbeatInterval <= 0 || typeof window === "undefined") return;
    this.heartbeatTimer = window.setTimeout(() => {
      this.heartbeatTimer = null;
      if (!this.active) return;
      this.sendUpdate();
      this.startHeartbeat();
    }, this.heartbeatInterval);
  }

  stopHeartbeat() {
    if (this.heartbeatTimer !== null && typeof window !== "undefined") {
      window.clearTimeout(this.heartbeatTimer);
    }
    this.heartbeatTimer = null;
  }

  async commit() {
    if (!this.active) return;
    this.stopHeartbeat();
    if (this.timer !== null) {
      this.clearTimer(this.timer);
      this.timer = null;
    }
    const { joint, target } = this.active;
    const kind = this.active.kind;
    const originalStagedTarget = this.active.originalStagedTarget;
    this.active = null;
    if (kind === "stage") {
      try {
        const response = await this.api.stage_target(joint, target);
        this.state.clearStageDraft(joint);
        this.state.applyStagedAction(response.staged_action);
      } catch (error) {
        this.state.clearStageDraft(joint);
        if (Number.isFinite(originalStagedTarget)) {
          this.state.stagedTargets.set(joint, originalStagedTarget);
        }
        this.onError(error);
      }
      return;
    }
    await this.sendChain;
    try {
      await this.api.end_drag(joint, target, this.nextSequence());
      this.state.setTarget(joint, target);
    } catch (error) {
      this.onError(error);
    }
  }

  async cancel() {
    if (!this.active) return;
    this.stopHeartbeat();
    if (this.timer !== null) {
      this.clearTimer(this.timer);
      this.timer = null;
    }
    const { joint } = this.active;
    const kind = this.active.kind;
    this.active = null;
    if (kind === "stage") {
      this.state.clearStageDraft(joint);
      return;
    }
    await this.sendChain;
    try {
      await this.api.cancel_drag(joint, this.nextSequence());
    } catch (error) {
      this.onError(error);
    } finally {
      this.state.clearTarget(joint);
    }
  }

  nextSequence() {
    this.sequence += 1;
    return this.sequence;
  }

  async removeStaged(joint) {
    try {
      const response = await this.api.remove_staged_target(joint);
      this.state.clearStageDraft(joint);
      this.state.applyStagedAction(response.staged_action);
    } catch (error) {
      this.onError(error);
    }
  }

  async clearStaged() {
    try {
      const response = await this.api.clear_staged_action();
      this.state.stageDrafts.clear();
      this.state.applyStagedAction(response.staged_action);
    } catch (error) {
      this.onError(error);
    }
  }

  async runStaged() {
    try {
      const response = await this.api.run_staged_action();
      this.state.applyStagedAction(response.staged_action);
    } catch (error) {
      this.onError(error);
    }
  }

  async stopStaged() {
    try {
      const response = await this.api.stop_staged_action();
      this.state.applyStagedAction(response.staged_action);
    } catch (error) {
      this.onError(error);
    }
  }
}
