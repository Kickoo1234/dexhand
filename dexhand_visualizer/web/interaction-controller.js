export const CLICK_TOLERANCE = 4;

export function pointerIntent(role, distance) {
  if (role === "gizmo") return distance > CLICK_TOLERANCE ? "command-joint" : "arm-gizmo";
  if (role === "marker") return distance <= CLICK_TOLERANCE ? "select-marker" : "navigate-camera";
  return "navigate-camera";
}

export class InteractionController {
  constructor(canvas, renderer, state, commands, onError) {
    this.canvas = canvas;
    this.renderer = renderer;
    this.state = state;
    this.commands = commands;
    this.onError = onError;
    this.pointer = null;

    // Capture-phase handling lets an explicit gizmo drag claim the pointer before
    // OrbitControls sees it. Marker and background gestures continue through to
    // OrbitControls, so camera navigation never becomes a motor command.
    canvas.addEventListener("pointerdown", (event) => this.onPointerDown(event), { capture: true });
    canvas.addEventListener("pointermove", (event) => this.onPointerMove(event), { capture: true });
    document.addEventListener("pointerup", (event) => this.onPointerUp(event), { capture: true });
    document.addEventListener("pointercancel", (event) => this.onPointerCancel(event), { capture: true });
    canvas.addEventListener("lostpointercapture", () => {
      if (this.pointer?.role === "gizmo") this.cancel();
    });
    canvas.addEventListener("pointerleave", () => {
      if (!this.pointer || this.pointer.role !== "gizmo") this.state.hover(null);
    });
    window.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && this.pointer?.role === "gizmo") this.cancel();
    });
    window.addEventListener("blur", () => {
      if (this.pointer?.role === "gizmo") this.cancel();
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden && this.pointer?.role === "gizmo") this.cancel();
    });
  }

  onPointerDown(event) {
    if (event.button !== 0 || this.commands.isActive) return;
    const hit = this.renderer.pick(event.clientX, event.clientY);
    if (!hit) return;

    this.pointer = {
      id: event.pointerId,
      joint: hit.joint,
      role: hit.role,
      startX: event.clientX,
      startY: event.clientY,
      currentX: event.clientX,
      currentY: event.clientY,
      starting: false,
      started: false,
      failed: false,
      startPromise: null,
    };

    if (hit.role === "gizmo") {
      event.preventDefault();
      event.stopImmediatePropagation();
      this.canvas.setPointerCapture(event.pointerId);
      this.renderer.setControlsEnabled(false);
      this.canvas.dataset.dragAxis = this.state.byJoint.get(hit.joint)?.drag_axis || "vertical";
      this.canvas.classList.add("gizmo-armed");
    }
  }

  onPointerMove(event) {
    if (this.pointer?.id === event.pointerId) {
      this.pointer.currentX = event.clientX;
      this.pointer.currentY = event.clientY;
      const distance = pointerDistance(this.pointer);

      if (this.pointer.role === "gizmo") {
        event.preventDefault();
        event.stopImmediatePropagation();
        if (pointerIntent(this.pointer.role, distance) === "command-joint"
          && !this.pointer.starting && !this.pointer.failed) {
          this.beginDrag(this.pointer);
        } else if (this.pointer.started) {
          this.updateDrag(this.pointer);
        }
        return;
      }

      // A marker press is only a click candidate. Its drag is deliberately left
      // to OrbitControls for camera movement.
      return;
    }

    const hit = this.renderer.pick(event.clientX, event.clientY);
    this.state.hover(hit?.joint || null);
    if (hit?.role === "gizmo") {
      const entry = this.state.byJoint.get(hit.joint);
      this.canvas.style.cursor = entry?.drag_axis === "horizontal" ? "ew-resize" : "ns-resize";
    } else {
      this.canvas.style.cursor = hit ? "pointer" : "grab";
    }
  }

  beginDrag(pointer) {
    pointer.starting = true;
    pointer.startPromise = this.commands.begin(pointer.joint, "viewport")
      .then(() => {
        pointer.started = true;
        if (this.pointer === pointer) this.updateDrag(pointer);
        this.canvas.classList.remove("gizmo-armed");
        this.canvas.classList.add("joint-dragging");
      })
      .catch((error) => {
        pointer.failed = true;
        this.onError(error);
      });
  }

  updateDrag(pointer) {
    const active = this.commands.active;
    if (!active) return;
    const entry = this.state.byJoint.get(active.joint);
    const pixelDelta = entry.drag_axis === "horizontal"
      ? pointer.currentX - pointer.startX
      : pointer.startY - pointer.currentY;
    this.commands.update(active.startAngle + pixelDelta * Number(entry.drag_degrees_per_pixel));
  }

  async onPointerUp(event) {
    const pointer = this.pointer;
    if (!pointer || pointer.id !== event.pointerId) return;
    this.pointer = null;

    if (pointer.role === "marker") {
      if (pointerIntent(pointer.role, pointerDistance(pointer)) === "select-marker") {
        this.state.select(pointer.joint);
      }
      return;
    }

    event.preventDefault();
    event.stopImmediatePropagation();
    if (this.canvas.hasPointerCapture(event.pointerId)) this.canvas.releasePointerCapture(event.pointerId);
    if (pointer.startPromise) await pointer.startPromise;
    if (pointer.started && this.commands.isActive) {
      this.updateDrag(pointer);
      await this.commands.commit();
    }
    this.finishDragVisuals();
  }

  onPointerCancel(event) {
    if (this.pointer?.role === "gizmo") {
      event.preventDefault();
      event.stopImmediatePropagation();
      this.cancel();
    } else {
      this.pointer = null;
    }
  }

  async cancel() {
    const pointer = this.pointer;
    this.pointer = null;
    if (pointer?.startPromise) await pointer.startPromise;
    if (this.commands.isActive && this.commands.active.source === "viewport") {
      await this.commands.cancel();
    }
    this.finishDragVisuals();
  }

  finishDragVisuals() {
    this.renderer.setControlsEnabled(true);
    this.canvas.classList.remove("gizmo-armed", "joint-dragging");
    delete this.canvas.dataset.dragAxis;
  }
}

function pointerDistance(pointer) {
  return Math.hypot(pointer.currentX - pointer.startX, pointer.currentY - pointer.startY);
}
