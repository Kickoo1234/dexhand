import { hexAddress } from "./viewer-state.js";

const COMMAND_KEYS = new Set(["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown"]);

export class ViewerUI {
  constructor(viewer, metadata, state, renderer, commands, onError) {
    this.viewer = viewer;
    this.metadata = metadata;
    this.state = state;
    this.renderer = renderer;
    this.commands = commands;
    this.onError = onError;
    this.sliderSession = null;
    this.labelsVisible = false;
    this.boardLabels = [];

    this.elements = {
      badge: document.querySelector("#mode-badge"),
      badgeLabel: document.querySelector("#mode-badge span:last-child"),
      detail: document.querySelector("#connection-detail"),
      selectionName: document.querySelector("#selection-name"),
      motor: document.querySelector("#selection-motor"),
      finger: document.querySelector("#selection-finger"),
      joint: document.querySelector("#selection-joint"),
      measured: document.querySelector("#selection-measured"),
      target: document.querySelector("#selection-target"),
      limits: document.querySelector("#selection-limits"),
      slider: document.querySelector("#target-slider"),
      sliderValue: document.querySelector("#target-slider-value"),
      sliderHint: document.querySelector("#target-slider-hint"),
      tooltip: document.querySelector("#joint-tooltip"),
      labels: document.querySelector("#board-labels"),
      labelsButton: document.querySelector("#toggle-labels"),
    };

    document.querySelector("#reset-view").addEventListener("click", () => renderer.resetView(true));
    document.querySelector("#fit-view").addEventListener("click", () => renderer.fitView(true));
    this.elements.labelsButton.addEventListener("click", () => this.toggleLabels());
    this.bindSlider();
    this.buildBoardLabels();
    this.unsubscribe = state.subscribe(() => this.render());
    this.render();
  }

  bindSlider() {
    const slider = this.elements.slider;
    slider.addEventListener("pointerdown", (event) => {
      if (slider.disabled || event.button !== 0) return;
      this.startSliderSession(event.pointerId);
    });
    slider.addEventListener("input", () => {
      if (slider.disabled) return;
      if (!this.sliderSession) this.startSliderSession(null);
      this.sliderSession.pendingValue = Number(slider.value);
      this.applyPendingSliderValue();
    });
    slider.addEventListener("change", () => this.commitSliderSession());
    slider.addEventListener("pointercancel", () => this.cancelSliderSession());
    slider.addEventListener("keydown", (event) => {
      if (COMMAND_KEYS.has(event.key) && !this.sliderSession) this.startSliderSession(null);
      if (event.key === "Escape") {
        event.preventDefault();
        this.cancelSliderSession();
      }
    });
    slider.addEventListener("keyup", (event) => {
      if (COMMAND_KEYS.has(event.key)) this.commitSliderSession();
    });
    window.addEventListener("pointerup", (event) => {
      if (this.sliderSession?.pointerId === event.pointerId) this.commitSliderSession();
    });
    window.addEventListener("blur", () => this.cancelSliderSession());
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.cancelSliderSession();
    });
  }

  startSliderSession(pointerId) {
    if (this.sliderSession || !this.state.selectedJoint) return;
    const session = {
      joint: this.state.selectedJoint,
      pointerId,
      pendingValue: Number(this.elements.slider.value),
      ready: false,
      promise: null,
    };
    this.sliderSession = session;
    session.promise = this.commands.begin(session.joint, "inspector")
      .then(() => {
        session.ready = true;
        this.applyPendingSliderValue();
      })
      .catch((error) => {
        if (this.sliderSession === session) this.sliderSession = null;
        this.onError(error);
      });
  }

  applyPendingSliderValue() {
    const session = this.sliderSession;
    if (!session?.ready || session.joint !== this.state.selectedJoint) return;
    this.commands.update(session.pendingValue);
  }

  async commitSliderSession() {
    const session = this.sliderSession;
    if (!session) return;
    this.sliderSession = null;
    await session.promise;
    if (session.ready && this.commands.active?.source === "inspector") {
      this.commands.update(session.pendingValue);
      await this.commands.commit();
    }
  }

  async cancelSliderSession() {
    const session = this.sliderSession;
    if (!session) return;
    this.sliderSession = null;
    await session.promise;
    if (session.ready && this.commands.active?.source === "inspector") await this.commands.cancel();
  }

  toggleLabels() {
    this.labelsVisible = !this.labelsVisible;
    this.elements.labelsButton.setAttribute("aria-pressed", String(this.labelsVisible));
    this.elements.labels.setAttribute("aria-hidden", String(!this.labelsVisible));
    this.elements.labels.hidden = !this.labelsVisible;
    this.updateOverlays();
  }

  buildBoardLabels() {
    const groups = new Map();
    for (const entry of this.metadata) {
      if (!groups.has(entry.boardId)) groups.set(entry.boardId, []);
      groups.get(entry.boardId).push(entry.joint);
    }
    for (const [boardId, joints] of groups) {
      const label = document.createElement("div");
      label.className = "board-label";
      label.textContent = hexAddress(boardId);
      label.dataset.boardId = String(boardId);
      this.elements.labels.appendChild(label);
      this.boardLabels.push({ label, joints });
    }
  }

  render() {
    this.renderStatus();
    this.renderInspector();
    this.updateOverlays();
  }

  renderStatus() {
    const connection = this.state.connection;
    const labels = {
      connecting: "CONNECTING",
      live: "LIVE",
      commanding: "COMMANDING",
      disconnected: "DISCONNECTED",
      error: "ERROR",
    };
    this.elements.badgeLabel.textContent = labels[connection.phase] || "DISCONNECTED";
    this.elements.badge.dataset.state = connection.phase;
    this.elements.detail.textContent = connection.detail;
  }

  renderInspector() {
    const joint = this.state.selectedJoint;
    const entry = this.state.byJoint.get(joint);
    const slider = this.elements.slider;
    if (!entry) {
      this.elements.selectionName.textContent = "No selection";
      for (const key of ["motor", "finger", "joint", "measured", "target", "limits"]) {
        this.elements[key].textContent = "\u2014";
      }
      slider.disabled = true;
      slider.min = "0";
      slider.max = "100";
      slider.value = "0";
      this.elements.sliderValue.textContent = "\u2014";
      this.elements.sliderHint.textContent = "Select a joint in the viewport";
      return;
    }

    const measured = this.state.measured.get(joint);
    const target = this.state.targets.get(joint);
    const [minimum, maximum] = entry.limits || [0, 100];
    const sliderValue = Number.isFinite(target) ? target : measured;
    this.elements.selectionName.textContent = entry.label;
    this.elements.motor.textContent = entry.motorId;
    this.elements.finger.textContent = entry.finger;
    this.elements.joint.textContent = entry.jointLabel;
    this.elements.measured.textContent = formatAngle(measured);
    this.elements.target.textContent = formatAngle(target);
    this.elements.limits.textContent = `${formatAngle(minimum)} \u2013 ${formatAngle(maximum)}`;
    slider.min = String(minimum);
    slider.max = String(maximum);
    slider.step = "0.1";
    if (!this.sliderSession && Number.isFinite(sliderValue)) slider.value = String(sliderValue);
    this.elements.sliderValue.textContent = formatAngle(Number(slider.value));
    slider.disabled = (
      (!this.state.canCommand(joint) && this.commands.active?.joint !== joint)
      || Boolean(this.commands.active && this.commands.active.source !== "inspector")
    );
    this.elements.sliderHint.textContent = this.state.commandDisabledReason(joint);
  }

  updateOverlays() {
    const hovered = this.state.hoveredJoint;
    const tooltip = this.elements.tooltip;
    const entry = this.state.byJoint.get(hovered);
    const position = hovered ? this.renderer.projectJoint(hovered) : null;
    if (!entry || !position) {
      tooltip.hidden = true;
    } else {
      tooltip.hidden = false;
      tooltip.textContent = `${entry.label} \u00B7 ${entry.motorId}`;
      tooltip.style.left = `${position.x}px`;
      tooltip.style.top = `${position.y}px`;
    }

    if (!this.labelsVisible) return;
    for (const { label, joints } of this.boardLabels) {
      const labelPosition = this.renderer.projectJoints(joints);
      label.hidden = !labelPosition;
      if (labelPosition) {
        label.style.left = `${labelPosition.x}px`;
        label.style.top = `${labelPosition.y}px`;
      }
    }
  }
}

function formatAngle(value) {
  return Number.isFinite(value) ? `${Number(value).toFixed(1)}\u00B0` : "\u2014";
}
