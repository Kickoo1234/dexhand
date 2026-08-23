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
    this.activeTab = "joint";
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
      liveMode: document.querySelector("#mode-live"),
      stageMode: document.querySelector("#mode-stage"),
      previewBadge: document.querySelector("#preview-badge"),
      jointTab: document.querySelector("#tab-joint"),
      actionTab: document.querySelector("#tab-action"),
      jointPanel: document.querySelector("#joint-panel"),
      actionPanel: document.querySelector("#action-panel"),
      actionCount: document.querySelector("#action-count"),
      targetReadoutLabel: document.querySelector("#target-readout-label"),
      stageSelected: document.querySelector("#stage-selected"),
      removeSelectedStage: document.querySelector("#remove-selected-stage"),
      actionRows: document.querySelector("#action-rows"),
      actionEmpty: document.querySelector("#action-empty"),
      actionSettings: document.querySelector("#action-settings"),
      actionStatus: document.querySelector("#action-status"),
      clearStaged: document.querySelector("#clear-staged"),
      runStaged: document.querySelector("#run-staged"),
      stopStaged: document.querySelector("#stop-staged"),
    };

    document.querySelector("#reset-view").addEventListener("click", () => renderer.resetView(true));
    document.querySelector("#fit-view").addEventListener("click", () => renderer.fitView(true));
    this.elements.labelsButton.addEventListener("click", () => this.toggleLabels());
    this.bindStaging();
    this.bindSlider();
    this.buildBoardLabels();
    this.unsubscribe = state.subscribe(() => this.render());
    this.render();
  }

  bindStaging() {
    this.elements.liveMode.addEventListener("click", () => this.switchMode("live"));
    this.elements.stageMode.addEventListener("click", () => this.switchMode("stage"));
    this.elements.jointTab.addEventListener("click", () => this.switchTab("joint"));
    this.elements.actionTab.addEventListener("click", () => this.switchTab("action"));
    this.elements.stageSelected.addEventListener("click", async () => {
      const joint = this.state.selectedJoint;
      if (!joint || this.commands.isActive) return;
      try {
        await this.commands.begin(joint, "stage-button");
        this.commands.update(Number(this.elements.slider.value));
        await this.commands.commit();
      } catch (error) {
        this.onError(error);
      }
    });
    this.elements.removeSelectedStage.addEventListener("click", () => {
      if (this.state.selectedJoint) this.commands.removeStaged(this.state.selectedJoint);
    });
    this.elements.clearStaged.addEventListener("click", () => this.commands.clearStaged());
    this.elements.runStaged.addEventListener("click", () => this.commands.runStaged());
    this.elements.stopStaged.addEventListener("click", () => this.commands.stopStaged());
  }

  async switchMode(mode) {
    if (this.commands.isActive) await this.commands.cancel();
    if (mode === "live" && !this.state.stagedAction.editable) return;
    this.state.setInteractionMode(mode);
  }

  switchTab(tab) {
    this.activeTab = tab === "action" ? "action" : "joint";
    this.renderTabs();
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
    this.renderTabs();
    this.renderInspector();
    this.renderAction();
    this.updateOverlays();
  }

  renderTabs() {
    const action = this.activeTab === "action";
    this.elements.jointTab.setAttribute("aria-selected", String(!action));
    this.elements.actionTab.setAttribute("aria-selected", String(action));
    this.elements.jointPanel.hidden = action;
    this.elements.actionPanel.hidden = !action;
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
      this.elements.stageSelected.hidden = this.state.interactionMode !== "stage";
      this.elements.removeSelectedStage.hidden = this.state.interactionMode !== "stage";
      this.elements.stageSelected.disabled = true;
      this.elements.removeSelectedStage.disabled = true;
      return;
    }

    const measured = this.state.measured.get(joint);
    const stagedMode = this.state.interactionMode === "stage";
    const target = stagedMode ? this.state.stagedTarget(joint) : this.state.targets.get(joint);
    const [minimum, maximum] = entry.limits || [0, 100];
    const sliderValue = Number.isFinite(target) ? target : measured;
    this.elements.selectionName.textContent = entry.label;
    this.elements.motor.textContent = entry.motorId;
    this.elements.finger.textContent = entry.finger;
    this.elements.joint.textContent = entry.jointLabel;
    this.elements.measured.textContent = formatAngle(measured);
    this.elements.target.textContent = formatAngle(target);
    this.elements.targetReadoutLabel.textContent = stagedMode ? "STAGED" : "TARGET";
    this.elements.limits.textContent = `${formatAngle(minimum)} \u2013 ${formatAngle(maximum)}`;
    slider.min = String(minimum);
    slider.max = String(maximum);
    slider.step = "0.1";
    if (!this.sliderSession && Number.isFinite(sliderValue)) slider.value = String(sliderValue);
    this.elements.sliderValue.textContent = formatAngle(Number(slider.value));
    slider.disabled = (
      (!(stagedMode ? this.state.canStage(joint) : this.state.canCommand(joint))
        && this.commands.active?.joint !== joint)
      || Boolean(this.commands.active && this.commands.active.source !== "inspector")
    );
    this.elements.sliderHint.textContent = this.state.commandDisabledReason(joint);
    this.elements.stageSelected.hidden = !stagedMode;
    this.elements.removeSelectedStage.hidden = !stagedMode;
    this.elements.stageSelected.disabled = slider.disabled;
    this.elements.stageSelected.textContent = this.state.stagedTargets.has(joint)
      ? "Update Action"
      : "Add to Action";
    this.elements.removeSelectedStage.disabled = (
      !this.state.stagedTargets.has(joint) || !this.state.stagedAction.editable
    );
  }

  renderAction() {
    const staged = this.state.stagedAction;
    const targets = staged.targets || [];
    const stagedMode = this.state.interactionMode === "stage";
    this.viewer.dataset.interactionMode = this.state.interactionMode;
    this.elements.liveMode.setAttribute("aria-pressed", String(!stagedMode));
    this.elements.stageMode.setAttribute("aria-pressed", String(stagedMode));
    this.elements.liveMode.disabled = !staged.editable;
    this.elements.stageMode.disabled = !staged.editable;
    this.elements.previewBadge.hidden = !stagedMode;
    this.elements.actionCount.textContent = String(targets.length);
    this.elements.actionRows.replaceChildren();
    for (const target of targets) {
      const entry = this.state.byJoint.get(target.joint);
      const row = document.createElement("tr");
      if (target.joint === this.state.selectedJoint) row.classList.add("selected");
      row.tabIndex = 0;
      row.innerHTML = `<td>${entry?.label || target.joint}</td>`
        + `<td>${formatNumber(target.target_deg)}</td>`
        + `<td>${formatNumber(target.measured_deg)}</td>`
        + `<td>${formatSigned(target.delta_deg)}</td>`;
      const select = () => {
        this.state.select(target.joint);
        this.state.setInteractionMode("stage");
        this.switchTab("joint");
        this.renderer.focusJoint?.(target.joint, true);
      };
      row.addEventListener("click", select);
      row.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") select();
      });
      this.elements.actionRows.appendChild(row);
    }
    this.elements.actionEmpty.hidden = targets.length > 0;
    const settings = staged.settings;
    this.elements.actionSettings.textContent = settings
      ? `${settings.control_mode} · ${formatNumber(settings.velocity_degrees_per_second)} deg/s · `
        + `${settings.current} mA · guard ${formatNumber(settings.safety_guard_degrees)}°`
      : "Settings unavailable";
    const status = staged.error
      || (staged.phase === "running" ? `Running from ${staged.initiator || "dashboard"}` : null)
      || (staged.phase === "stopping" ? "Stopping and relaxing affected boards" : null)
      || staged.disabled_reason
      || (staged.phase === "completed" ? "Step complete; targets retained" : "Ready to run");
    this.elements.actionStatus.textContent = status;
    this.elements.actionStatus.dataset.state = staged.error ? "error" : staged.phase;
    this.elements.clearStaged.disabled = !staged.editable || targets.length === 0;
    this.elements.runStaged.disabled = !staged.can_run;
    this.elements.stopStaged.disabled = !staged.can_stop;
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

function formatNumber(value) {
  return Number.isFinite(value) ? Number(value).toFixed(1) : "—";
}

function formatSigned(value) {
  return Number.isFinite(value) ? `${Number(value) >= 0 ? "+" : ""}${Number(value).toFixed(1)}` : "—";
}
