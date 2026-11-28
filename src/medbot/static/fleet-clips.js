/* Record the displayed receive-only video track. The camera stream stays owned by the drive page. */
(() => {
  const MAX_MS = 10000;
  const MAX_BYTES = 12 * 1024 * 1024;

  function supportedType() {
    if (!window.MediaRecorder?.isTypeSupported || !window.MediaStream) return null;
    return ["video/webm;codecs=vp8", "video/webm;codecs=vp9", "video/webm"]
      .find(type => MediaRecorder.isTypeSupported(type));
  }

  function livePreview() {
    const video = document.querySelector("#preview video");
    const track = video?.srcObject?.getVideoTracks?.().find(track =>
      track.readyState === "live" && track.enabled && !track.muted);
    return video?.readyState >= 2 && video.videoWidth && track ? {video, track} : null;
  }

  class FleetClips extends HTMLElement {
    connectedCallback() {
      if (!this.shadowRoot) {
        this.attachShadow({mode: "open"}).innerHTML = `
          <link rel="stylesheet" href="/static/fleet-clips.css">
          <section aria-label="Station video clips">
            <h2>Station clips</h2>
            <label><input type="checkbox"> Participants consented to this video recording.</label>
            <div class="buttons">
              <button data-id="record">Record 10 seconds</button>
              <button data-id="discard" hidden>Discard</button>
              <button data-id="refresh">Refresh clips</button>
            </div>
            <p role="status"></p>
            <ul aria-label="Saved clips"></ul>
            <video controls playsinline preload="none" aria-label="Saved station clip" hidden></video>
          </section>`;
      }
      this.$ = selector => this.shadowRoot.querySelector(selector);
      this.robot = this.getAttribute("robot-id") || "";
      this.base = "/api/fleet/" + encodeURIComponent(this.robot) + "/clips";
      this.lifecycle = new AbortController();
      this.$("input").checked = false;
      this.epoch = 0;
      this.permit = null;
      this.busy = false;
      this.active = null;
      this.upload = null;
      this.fetching = false;
      this.mime = supportedType();
      const on = (target, name, callback) =>
        target.addEventListener(name, callback, {signal: this.lifecycle.signal});
      on(this.$("input"), "change", () => this.draw());
      on(this.$('[data-id="record"]'), "click", () => {
        if (this.active) this.finish(); else this.begin();
      });
      on(this.$('[data-id="discard"]'), "click", () => this.cancel("Recording discarded."));
      on(this.$('[data-id="refresh"]'), "click", () => this.refresh(true));
      on(window, "pagehide", () => this.lock("Recording ended when you left the console."));
      on(window, "medbot:grant-revoked", () => this.lock("Verify access to this robot again."));
      on(document, "visibilitychange", () => {
        if (document.hidden) this.lock("Recording paused while the console was hidden.");
        else this.refresh(true);
      });
      on(window, "pageshow", () => this.refresh(true));
      this.clock = setInterval(() => {
        const a = this.active;
        if (a && livePreview()?.track !== a.track) this.cancel("Camera disconnected. Recording discarded.");
        if (a && performance.now() - this.lastProbe >= 1200) this.refresh(false);
        if (!a && this.permit && this.mime && livePreview() &&
            this.$('[role="status"]').textContent === "Waiting for live robot video.") {
          this.message("Video only. Clips expire after 24 hours.");
        }
        this.draw();
      }, 250);
      this.refresh(true);
    }

    disconnectedCallback() {
      clearInterval(this.clock);
      this.lock("Recording ended.");
      this.lifecycle.abort();
    }

    message(text) { this.$('[role="status"]').textContent = text; }

    draw() {
      const recording = !!this.active;
      const button = this.$('[data-id="record"]');
      button.textContent = recording ? "Stop and save" : "Record 10 seconds";
      button.disabled = !recording && (!this.permit || !this.mime || !livePreview()
        || !this.$("input").checked || this.busy || document.hidden);
      this.$("input").disabled = recording || this.busy || !this.permit || !this.mime;
      this.$('[data-id="discard"]').hidden = !recording;
      this.$('[data-id="refresh"]').disabled = this.busy || recording;
    }

    lock(text) {
      this.epoch++;
      this.permit = null;
      this.cancel(text);
      this.$("input").checked = false;
      this.$("ul").replaceChildren();
      const player = this.$("video");
      player.pause();
      player.removeAttribute("src");
      player.load();
      player.hidden = true;
      this.draw();
    }

    cancel(text) {
      this.epoch++;
      this.busy = false;
      this.upload?.abort();
      this.upload = null;
      this.$("input").checked = false;
      const a = this.active;
      this.active = null;
      if (a) {
        clearTimeout(a.timer);
        a.parts.length = 0;
        if (a.recorder.state !== "inactive") a.recorder.stop();
      }
      this.message(text);
      this.draw();
    }

    async check() {
      const response = await fetch(this.base, {credentials: "same-origin", cache: "no-store",
        signal: AbortSignal.any([this.lifecycle.signal, AbortSignal.timeout(3000)])});
      if (!response.ok) {
        throw new Error(response.status === 503 ? "Station recording storage is unavailable."
          : [401, 403].includes(response.status) ? "Verify access to this robot to use clips."
          : "Unable to load station clips.");
      }
      const permit = response.headers.get("X-MedBot-Clip-Grant");
      if (!permit) throw new Error("Unable to confirm recording access.");
      return {permit, clips: (await response.json()).clips};
    }

    async refresh(showList) {
      if (document.hidden || this.fetching || this.busy) return;
      this.fetching = true;
      this.lastProbe = performance.now();
      const epoch = this.epoch;
      try {
        const {permit, clips} = await this.check();
        if (!this.isConnected || epoch !== this.epoch || document.hidden) return;
        if (this.permit && this.permit !== permit) {
          this.lock("Robot access changed. Recording discarded.");
          if (!showList) return;
        }
        this.permit = permit;
        if (showList) {
          this.list(clips);
          if (!this.active) this.message(!this.mime ? "WebM recording is unavailable in this browser."
            : !livePreview() ? "Waiting for live robot video." : "Video only. Clips expire after 24 hours.");
        }
      } catch (error) {
        if (this.isConnected && epoch === this.epoch) this.lock(error.message || "Unable to confirm recording access.");
      } finally {
        this.fetching = false;
        this.draw();
      }
    }

    list(clips) {
      const items = [];
      for (const clip of clips.slice(0, 10)) {
        if (!/^[a-f0-9]{32}$/.test(clip.clip_id) || clip.robot_id !== this.robot) continue;
        const li = document.createElement("li");
        const button = document.createElement("button");
        const expiry = new Date(clip.expires_at);
        button.textContent = "Play clip · " + (clip.bytes / 1024).toFixed(0)
          + " KiB · expires " + expiry.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
        button.addEventListener("click", () => {
          const video = this.$("video");
          video.hidden = false;
          video.src = this.base + "/" + clip.clip_id;
          video.play().catch(() => this.message("Use the playback controls, or refresh your robot access."));
        });
        li.append(button);
        items.push(li);
      }
      this.$("ul").replaceChildren(...items);
    }

    async begin() {
      if (this.busy || !this.$("input").checked || !this.permit || document.hidden) return;
      this.busy = true;
      this.draw();
      const epoch = this.epoch;
      try {
        const {permit} = await this.check();
        if (epoch !== this.epoch || !this.isConnected || document.hidden) return;
        if (permit !== this.permit) { this.lock("Robot access changed. Confirm consent again."); return; }
        const preview = livePreview();
        if (!preview || !this.mime) throw new Error("Live WebM video recording is unavailable.");
        const {video, track} = preview;
        const recorder = new MediaRecorder(new MediaStream([track]), {
          mimeType: this.mime, videoBitsPerSecond: 1_500_000});
        const a = {recorder, track, permit, parts: [], bytes: 0, width: video.videoWidth,
          height: video.videoHeight, started: performance.now(), duration: 0};
        this.active = a;
        this.lastProbe = a.started;
        recorder.ondataavailable = event => {
          if (this.active !== a || !event.data.size) return;
          a.bytes += event.data.size;
          if (a.bytes > MAX_BYTES) this.cancel("Clip exceeded the size limit and was discarded.");
          else a.parts.push(event.data);
        };
        recorder.onerror = () => { if (this.active === a) this.cancel("Camera recording failed."); };
        recorder.onstop = () => this.save(a);
        recorder.start(250);
        a.timer = setTimeout(() => this.finish(), MAX_MS);
        this.message("Recording video · stops after 10 seconds.");
      } catch (error) {
        if (this.epoch === epoch) this.cancel(error.message);
      } finally {
        if (this.epoch === epoch) this.busy = false;
        this.draw();
      }
    }

    finish() {
      const a = this.active;
      if (a && a.recorder.state !== "inactive") {
        a.duration = Math.max(1, Math.round(performance.now() - a.started));
        a.recorder.stop();
      }
    }

    async save(a) {
      clearTimeout(a.timer);
      if (this.active !== a) return;
      if (!a.duration || !a.bytes || document.hidden || livePreview()?.track !== a.track) {
        this.cancel("Camera recording ended before a clip could be saved.");
        return;
      }
      this.active = null;
      this.busy = true;
      this.upload = new AbortController();
      this.$("input").checked = false;
      this.draw();
      this.message("Saving station clip…");
      const epoch = this.epoch;
      try {
        const params = new URLSearchParams({consent: "true", width: a.width, height: a.height,
          duration_ms: a.duration});
        const response = await fetch(this.base + "?" + params, {
          method: "POST", credentials: "same-origin",
          headers: {"Content-Type": "video/webm", "X-MedBot-Clip-Grant": a.permit},
          body: new Blob(a.parts, {type: "video/webm"}),
          signal: AbortSignal.any([this.upload.signal, AbortSignal.timeout(60000)])});
        if (!response.ok) {
          const body = await response.json().catch(() => ({}));
          throw new Error(typeof body.detail === "string" ? body.detail : "Clip could not be saved.");
        }
        if (this.epoch !== epoch) return;
        const fresh = await this.check();
        if (this.epoch !== epoch) return;
        if (fresh.permit !== a.permit) { this.lock("Verify this robot again to review clips."); return; }
        this.list(fresh.clips);
        this.message("Station clip saved.");
      } catch (error) {
        if (this.epoch === epoch) this.lock(error.message || "Clip could not be saved.");
      } finally {
        a.parts.length = 0;
        if (this.epoch === epoch) { this.upload = null; this.busy = false; }
        this.draw();
      }
    }
  }
  if (!customElements.get("fleet-clips")) customElements.define("fleet-clips", FleetClips);
})();
