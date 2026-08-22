export class ViewerBridgeAdapter {
  constructor(api, state, options = {}) {
    this.api = api;
    this.state = state;
    this.hand = options.hand;
    this.pollInterval = options.pollInterval ?? 50;
    this.timer = null;
    this.running = false;
    this.requestActive = false;
  }

  async start() {
    this.running = true;
    await this.poll();
  }

  stop() {
    this.running = false;
    if (this.timer !== null) window.clearTimeout(this.timer);
    this.timer = null;
  }

  async poll() {
    if (!this.running || this.requestActive) return;
    this.requestActive = true;
    try {
      const bridgeState = await this.api.get_state();
      if (bridgeState.hand !== this.hand) throw new Error("Dashboard hand selection changed");
      this.state.applyBridgeState(bridgeState);
    } catch (error) {
      this.state.setBridgeError(error);
    } finally {
      this.requestActive = false;
      if (this.running) this.timer = window.setTimeout(() => this.poll(), this.pollInterval);
    }
  }
}

export async function waitForBridge(timeoutMilliseconds = 8000) {
  if (window.pywebview?.api) return;
  await new Promise((resolve, reject) => {
    const timeout = window.setTimeout(
      () => reject(new Error("Dashboard bridge did not initialize")),
      timeoutMilliseconds,
    );
    window.addEventListener("pywebviewready", () => {
      window.clearTimeout(timeout);
      resolve();
    }, { once: true });
  });
}
