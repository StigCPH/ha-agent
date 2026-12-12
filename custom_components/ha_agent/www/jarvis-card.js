// Jarvis dashboard card: an animated orb that follows what the HA conversation agent is doing.
// Config: entity (default sensor.ha_conversation), optional satellite (assist_satellite.*),
// optional speaker (default select.ha_reply_speaker), optional name (default "JARVIS"),
// full_height (default true: fills the screen below the header, for a panel view),
// tap_action (default: open Assist and start listening; pipeline_id picks a pipeline),
// mode: "auto" (default: Jarvis live when the integration offers it, else Assist), "live" or "assist".
// Jarvis live = a free-flowing realtime voice conversation through this device's mic and speaker;
// Home Assistant runs every tool call. Tap the orb again to end it; it also ends after LIVE_IDLE_SECONDS.

const MOODS = {
  idle:      { color: [56, 189, 248],  energy: 0.18, label: "Venter" },
  listening: { color: [103, 232, 249], energy: 0.65, label: "Lytter" },
  thinking:  { color: [167, 139, 250], energy: 1.0,  label: "Tænker" },
  speaking:  { color: [45, 212, 191],  energy: 0.8,  label: "Taler" },
};
const ANSWER_SECONDS = 120;
const VERSION = (() => {
  try {
    return new URL(document.currentScript.src).searchParams.get("version") || "";
  } catch (error) {
    return "";
  }
})();
const LIVE_IDLE_SECONDS = 90;
const MOTION = 0.6; // pace of the orb, as a share of the old 60-frames-a-second speed

// Wait until a peer connection has found its addresses (no trickle; same home network).
function iceGathered(pc) {
  return new Promise((resolve) => {
    if (pc.iceGatheringState === "complete") return resolve();
    const timer = setTimeout(resolve, 3000);
    pc.addEventListener("icegatheringstatechange", () => {
      if (pc.iceGatheringState === "complete") { clearTimeout(timer); resolve(); }
    });
  });
}

class JarvisCard extends HTMLElement {
  static get observedAttributes() { return ["compact"]; }

  attributeChangedCallback() {
    // The TV turns compact on and off without resizing the card (and its browser may not report resizes).
    if (this._canvas) this._fit();
  }

  setConfig(config) {
    this.config = Object.assign({
      entity: "sensor.ha_conversation",
      speaker: "select.ha_reply_speaker",
      volume: "number.ha_live_volume",
      name: "JARVIS",
    }, config);
  }

  static getStubConfig() {
    return { entity: "sensor.ha_conversation" };
  }

  getCardSize() {
    return 8;
  }

  getGridOptions() {
    return { columns: "full", rows: 8 };
  }

  set hass(hass) {
    this._hass = hass;
    if (!this.shadowRoot) this._build();
    this._render();
  }

  connectedCallback() {
    if (this.shadowRoot && !this._frame) this._frame = requestAnimationFrame((t) => this._tick(t));
    if (!this._onHidden) {
      // A phone that locks or leaves the page drops the connection; end the conversation cleanly.
      this._onHidden = () => {
        this._log("visibility", document.hidden ? "hidden" : "visible");
        if (document.hidden) this._stopLive("Live stoppede, da siden blev forladt");
      };
      document.addEventListener("visibilitychange", this._onHidden);
    }
  }

  disconnectedCallback() {
    document.removeEventListener("visibilitychange", this._onHidden);
    this._onHidden = null;
    cancelAnimationFrame(this._frame);
    this._frame = null;
    this._stopLive();
    if (this._resize) this._resize.disconnect();
    window.removeEventListener("resize", this._onResize);
  }

  _build() {
    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `
      <style>
        :host { display: block; height: 100%; }
        ha-card { display: block; box-sizing: border-box; position: relative; overflow: hidden; height: 100%; min-height: 420px;
          background: radial-gradient(ellipse at center, #0b1a2e 0%, #04070d 70%); border: none;
          border-radius: var(--ha-card-border-radius, 12px); color: #e6f6ff;
          font-family: "Segoe UI", Roboto, system-ui, sans-serif; }
        ha-card.compact { min-height: 0; background: none; }
        ha-card.compact > :not(canvas) { display: none !important; }
        ha-card.full { border-radius: 0; height: calc(100vh - var(--header-height, 56px)); }
        canvas { position: absolute; top: 0; left: 0; width: 100%; height: 100%; }
        .top { position: absolute; top: 4%; left: 0; right: 0; text-align: center; }
        .name { font-size: 2.6vw; font-size: clamp(18px, 2.6vw, 40px); letter-spacing: 0.6em; font-weight: 300;
          padding-left: 0.6em; opacity: 0.9; }
        .status { margin-top: 0.4em; font-size: 1.3vw; font-size: clamp(12px, 1.3vw, 22px); letter-spacing: 0.3em;
          text-transform: uppercase; opacity: 0.6; transition: color 0.6s; }
        .clock { position: absolute; top: 4%; right: 4%; font-size: 1.6vw; font-size: clamp(14px, 1.6vw, 28px);
          opacity: 0.45; font-variant-numeric: tabular-nums; }
        .bottom { position: absolute; left: 8%; right: 8%; bottom: 6%; text-align: center;
          transition: opacity 1.2s; }
        .question { font-size: 1.4vw; font-size: clamp(13px, 1.4vw, 24px); opacity: 0.55; margin-bottom: 0.6em; }
        .answer { font-size: 2.2vw; font-size: clamp(16px, 2.2vw, 38px); font-weight: 300; line-height: 1.35;
          max-height: 6.8em; overflow-y: auto; scrollbar-width: none; text-shadow: 0 0 18px rgba(56, 189, 248, 0.35); }
        canvas { cursor: pointer; touch-action: none; -webkit-user-select: none; user-select: none;
          -webkit-touch-callout: none; }
        .end { position: absolute; left: 4%; top: 4%; display: none; background: none; color: inherit;
          border: 1px solid rgba(230, 246, 255, 0.5); border-radius: 2em; padding: 0.5em 1.4em;
          font-size: 14px; letter-spacing: 0.15em; cursor: pointer; opacity: 0.8; }
        .hint { position: absolute; left: 0; right: 0; bottom: 6%; text-align: center; pointer-events: none;
          font-size: 1.1vw; font-size: clamp(11px, 1.1vw, 18px); letter-spacing: 0.2em; opacity: 0.35; transition: opacity 1.2s; }
        .footer { position: absolute; left: 3%; bottom: 2%; display: flex; align-items: center; gap: 0.8em;
          font-size: 0.9vw; font-size: clamp(10px, 0.9vw, 14px); opacity: 0.3; letter-spacing: 0.1em; }
        ha-card.tv .footer { top: 4%; bottom: auto; left: auto; right: 4%; margin-top: 2.6em; opacity: 0.45; }
        .stop { display: none; background: none; border: 1px solid currentColor; color: inherit; border-radius: 50%;
          width: 2.2em; height: 2.2em; font-size: inherit; cursor: pointer; padding: 0; }
        ha-card.live .stop { display: inline-block; }
        .reload { background: none; border: 1px solid currentColor; color: inherit; border-radius: 50%;
          width: 2.2em; height: 2.2em; font-size: inherit; cursor: pointer; padding: 0; }
        .where { margin-top: 0.7em; font-size: 1.1vw; font-size: clamp(11px, 1.1vw, 18px); opacity: 0.45; letter-spacing: 0.15em; }
      </style>
      <ha-card>
        <canvas></canvas>
        <div class="top"><div class="name"></div><div class="status"></div></div>
        <div class="clock"></div>
        <div class="hint">Tryk på kuglen for at tale</div>
        <div class="footer"><button class="stop" title="Stop Jarvis">■</button><button class="reload" title="Genindlæs">↻</button><span class="version"></span></div>
        <div class="bottom"><div class="question"></div><div class="answer"></div><div class="where"></div></div>
        <button class="end">AFSLUT</button>
      </ha-card>`;
    this._el = (selector) => root.querySelector(selector);
    if (this.config.full_height !== false) this._el("ha-card").classList.add("full");
    if (this.config.tv) this._el("ha-card").classList.add("tv");
    this._canvas = this._el("canvas");
    this._ctx = this._canvas.getContext("2d");
    // Old TV browsers (Tizen 5) have no ResizeObserver: fall back to window resizes and a slow check.
    this._onResize = () => this._fit();
    if (window.ResizeObserver) {
      this._resize = new ResizeObserver(this._onResize);
      this._resize.observe(this._el("ha-card"));
    } else {
      window.addEventListener("resize", this._onResize);
    }
    if (this.config.tv) {
      // Phone as the TV's microphone: hold the orb to talk, Jarvis answers from the TV.
      this._el(".hint").textContent = "Tryk på kuglen for at starte Jarvis på tv'et";
      this._canvas.addEventListener("pointerdown", (event) => {
        event.preventDefault();
        // Keep the finger on the orb even if it slides a little off its edge.
        try { this._canvas.setPointerCapture(event.pointerId); } catch (error) { /* older browsers */ }
        this._downAt = Date.now();
        this._log("press", `${event.pointerType} ${this._live ? (this._live.mood || "") : "start"}`);
        this._press(true);
      });
      ["pointerup", "pointercancel"].forEach((name) => this._canvas.addEventListener(name, () => {
        this._log(name === "pointerup" ? "release" : "cancel", `held ${Date.now() - (this._downAt || Date.now())} ms`);
        this._press(false);
      }));
      this._canvas.addEventListener("lostpointercapture", () => this._log("lost_capture", null));
      this._canvas.addEventListener("contextmenu", (event) => event.preventDefault());
      this._el(".end").addEventListener("click", () => this._stopLive("Samtalen er afsluttet"));
    } else {
      this._canvas.addEventListener("click", () => this._tap());
    }
    this._el(".reload").addEventListener("click", () => location.reload());
    this._el(".stop").addEventListener("click", () => this._silence(this._live));
    this._el(".version").textContent = VERSION ? `v${VERSION}` : "";
    this._particles = Array.from({ length: 70 }, () => ({
      angle: Math.random() * Math.PI * 2,
      radius: 1.25 + Math.random() * 1.6,
      speed: (Math.random() - 0.5) * 0.004,
      size: 0.6 + Math.random() * 1.6,
      phase: Math.random() * Math.PI * 2,
    }));
    this._ripples = [];
    this._color = [...MOODS.idle.color];
    this._energy = MOODS.idle.energy;
    this._spin = 0;
    this._fit();
    this._frame = requestAnimationFrame((t) => this._tick(t));
  }

  _fit() {
    // A small card (the TV's corner orb) shows only the orb.
    this._hostHeight = this.getBoundingClientRect().height;
    this._el("ha-card").classList.toggle("compact", this.hasAttribute("compact") || (this._hostHeight > 0 && this._hostHeight < 260));
    const rect = this._canvas.getBoundingClientRect();
    const ratio = window.devicePixelRatio || 1;
    this._canvas.width = Math.max(1, rect.width * ratio);
    this._canvas.height = Math.max(1, rect.height * ratio);
    this._ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    this._size = { w: rect.width, h: rect.height };
  }

  _mood() {
    if (this._live) return this._live.mood;
    const hass = this._hass;
    const satellite = this.config.satellite && hass.states[this.config.satellite];
    if (satellite) {
      if (satellite.state === "listening") return "listening";
      if (satellite.state === "processing") return "thinking";
      if (satellite.state === "responding") return "speaking";
    }
    const conversation = hass.states[this.config.entity];
    if (!conversation) return "idle";
    const { answer, answered_at: at, live: liveMood, reported_at: reported } = conversation.attributes;
    // A live conversation on another screen (the phone) reports its mood; follow it while fresh.
    if (liveMood && liveMood !== "idle" && MOODS[liveMood] && reported
        && (Date.now() - new Date(reported).getTime()) / 1000 < LIVE_IDLE_SECONDS) return liveMood;
    if (conversation.state === "thinking") return "thinking";
    if (answer && at) {
      const elapsed = (Date.now() - new Date(at).getTime()) / 1000;
      const speaking = Math.min(40, 1.5 + answer.length * 0.07);
      if (elapsed >= 0 && elapsed < speaking) return "speaking";
    }
    return "idle";
  }

  async _tap() {
    this._ripples.push({ born: performance.now() });
    if (this._live) {
      const dead = this._live.channel && this._live.channel.readyState !== "open" && this._live.mood !== "thinking";
      this._stopLive();
      if (!dead) return;
    }
    const mode = this.config.mode || "auto";
    if (!this.config.tap_action && mode !== "assist") {
      this._unlockAudio();
      try {
        return await this._startLive();
      } catch (error) {
        this._stopLive();
        if (mode === "live" || error.code !== "live_off") return this._flash(`Live fejlede: ${error.message || error}`);
      }
    }
    this._assist();
  }

  async _press(down) {
    const live = this._live;
    if (down && !live) {
      this._ripples.push({ born: performance.now() });
      this._unlockAudio();
      try {
        await this._startLive();
      } catch (error) {
        this._stopLive();
        this._flash(`Live fejlede: ${error.message || error}`);
      }
      return;
    }
    if (!live || !live.mic || live.held === down) return;
    live.held = down;
    live.last = Date.now();
    if (!this.config.tv) {
      live.mic.getAudioTracks().forEach((track) => { track.enabled = down; });
      return;
    }
    if (this._handsFree) {
      // Touching the orb interrupts Jarvis and listens at once; Azure hears when you are done.
      if (!down) return;
      this._silence(live);
      clearTimeout(live.reopen);
      live.jarvisTalking = false;
      live.mic.getAudioTracks().forEach((track) => { track.enabled = true; });
      this._ripples.push({ born: performance.now() });
      Object.assign(live, { mood: "listening", status: "Lytter" });
      this._render();
      return;
    }
    // TV mode is push to talk: holding the orb always means "I am talking now".
    clearTimeout(live.release);
    if (down) {
      this._silence(live);
      this._send(live, { type: "input_audio_buffer.clear" });
      live.pressedAt = Date.now();
      live.mic.getAudioTracks().forEach((track) => { track.enabled = true; });
      this._ripples.push({ born: performance.now() });
      Object.assign(live, { mood: "listening", status: "Lytter", question: "…", answer: "" });
    } else {
      const short = Date.now() - live.pressedAt < 300;
      // Keep the microphone open a moment, so the last word is not cut off.
      live.release = setTimeout(() => {
        live.mic.getAudioTracks().forEach((track) => { track.enabled = false; });
        if (this._live !== live || live.held) return;
        if (short) {
          this._send(live, { type: "input_audio_buffer.clear" });
          Object.assign(live, { mood: "idle", status: "Hold inde for at tale" });
        } else {
          this._send(live, { type: "input_audio_buffer.commit" });
          live.committedAt = Date.now();
          this._send(live, { type: "response.create" });
          Object.assign(live, { mood: "thinking", status: "Tænker" });
        }
        this._render();
      }, short ? 0 : 350);
    }
    this._render();
  }

  // TV conversation mode: talk freely, no holding. The phone's echo cancelling only knows sound the phone
  // plays itself, so while Jarvis speaks from the TV the microphone is off, and it opens again shortly after.
  get _handsFree() { return !!this.config.tv && this.config.tv_talk !== "hold"; }
  _waitText() { return this._handsFree ? "Tal bare" : "Hold inde for at tale"; }
  _jarvisTalks(live, talking) {
    clearTimeout(live.reopen);
    const apply = () => {
      live.jarvisTalking = talking;
      const open = !talking || !live.onTv || live.via === "phone";
      live.mic.getAudioTracks().forEach((track) => { track.enabled = open; });
      if (!talking && this._live === live) Object.assign(live, { mood: "listening", status: "Lytter" });
      this._render();
    };
    if (!this._handsFree || !live.mic) return;
    // The TV plays the voice a little later than the phone gets it (more via Home Assistant): wait for the room.
    if (talking) apply(); else live.reopen = setTimeout(() => { if (this._live === live) apply(); }, live.via === "relay" ? 1600 : 800);
  }

  // Stop what Jarvis is saying or about to say.
  _silence(live) {
    if (!live) return;
    if (live.mood === "speaking" || live.mood === "thinking") {
      this._send(live, { type: "response.cancel" });
      this._send(live, { type: "output_audio_buffer.clear" });
    }
    Object.assign(live, { mood: "idle", status: this._waitText() });
    this._render();
  }

  async _callTv(live, track, stream) {
    try {
      const tvStarted = Date.now();
      const tv = (live.tv = new RTCPeerConnection());
      this._log("tv_call", null);
      tv.oniceconnectionstatechange = () => {
        this._log("tv_ice", `${tv.iceConnectionState} ${Date.now() - tvStarted} ms`);
        // Lost the TV mid-call (e.g. wifi gone, now on mobile data): carry on through Home Assistant.
        clearTimeout(live.tvLost);
        if (this._live !== live || live.via !== "direct") return;
        if (tv.iceConnectionState === "failed") this._relayToTv(live);
        else if (tv.iceConnectionState === "disconnected") {
          live.tvLost = setTimeout(() => this._live === live && live.via === "direct" && this._relayToTv(live), 3000);
        }
      };
      tv.addTrack(track, stream);
      await tv.setLocalDescription(await tv.createOffer());
      await iceGathered(tv);
      if (this._live !== live) return;
      live.status = "Starter tv";
      this._render();
      const answer = await this._hass.callWS({
        type: "ha_agent/tv/call",
        sdp: tv.localDescription.sdp,
        media_player: this.config.tv_player,
        app: this.config.tv_app,
      });
      if (this._live !== live) return;
      live.tvAnswered = true;  // the TV is on Jarvis: if the direct line fails, the voice can go through Home Assistant
      await tv.setRemoteDescription({ type: "answer", sdp: answer.sdp });
      // The TV is only reachable on the home network: give up after a few seconds (e.g. on mobile data).
      for (let i = 0; i < 32 && !["connected", "completed"].includes(tv.iceConnectionState); i++) {
        if (tv.iceConnectionState === "failed") break;
        await new Promise((resolve) => setTimeout(resolve, 250));
      }
      if (!["connected", "completed"].includes(tv.iceConnectionState)) {
        throw new Error("telefonen kan ikke nå tv'et – er den på hjemmets wifi?");
      }
      live.onTv = true;
      live.via = "direct";
      this._hello(live);
      this._log("tv_connected", `${Date.now() - tvStarted} ms`);
    } catch (error) {
      if (this._live !== live) return;
      this._log("tv_failed", error.message || String(error));
      if (!live.tvAnswered || !this._relayToTv(live)) {
        live.audio.muted = false; // fall back to the phone's own speaker
        live.via = "phone";
        this._hello(live);
        this._flash(`Tv'et svarede ikke (${error.message || error}) – lyden kommer fra telefonen`);
      }
    } finally {
      if (live.tvDone) live.tvDone();
    }
    if (this._live === live) Object.assign(live, this._handsFree ? { mood: "listening", status: "Lytter" }
      : { mood: "idle", status: "Hold inde for at tale" });
    this._render();
  }

  // The voice to the TV through Home Assistant instead of straight over the home network:
  // works on mobile data too, a little later. Returns false if it could not start.
  _relayToTv(live) {
    if (live.relay) return true;
    const context = this._audioContext;
    if (!context || !live.tvStream) return false;
    try {
      const RATE = 24000;
      const source = context.createMediaStreamSource(live.tvStream);
      const processor = context.createScriptProcessor(4096, 1, 1);
      const silent = context.createGain();
      silent.gain.value = 0;  // the processor only runs while connected to the output
      processor.onaudioprocess = (event) => {
        if (this._live !== live) return;
        const input = event.inputBuffer.getChannelData(0);
        const step = context.sampleRate / RATE;
        const count = Math.floor(input.length / step);
        let loudest = 0;
        const bytes = new Uint8Array(count * 2);
        const view = new DataView(bytes.buffer);
        for (let i = 0; i < count; i++) {
          // Average the samples that become one (a simple low-pass), instead of dropping them: no harsh edges.
          const from = Math.floor(i * step), to = Math.max(from + 1, Math.floor((i + 1) * step));
          let sum = 0;
          for (let j = from; j < to && j < input.length; j++) sum += input[j];
          const value = Math.max(-1, Math.min(1, sum / (to - from)));
          loudest = Math.max(loudest, Math.abs(value));
          view.setInt16(i * 2, value * 32767, true);
        }
        // Long silence: nothing to send. Short pauses between words are sent, so the TV keeps the rhythm.
        if (loudest < 0.003) {
          live.quietSince = live.quietSince || Date.now();
          if (Date.now() - live.quietSince > 1000) return;
        } else live.quietSince = 0;
        let text = "";
        for (let i = 0; i < bytes.length; i += 4096) text += String.fromCharCode.apply(null, bytes.subarray(i, i + 4096));
        this._hass.connection.sendMessage({ type: "ha_agent/tv/audio", rate: RATE, pcm: btoa(text) });
      };
      source.connect(processor);
      processor.connect(silent).connect(context.destination);
      context.resume().catch(() => {});
      live.relay = { source, processor, silent };
      live.onTv = true;
      live.via = "relay";
      live.audio.muted = true;
      this._hello(live);
      this._log("tv_relay", `${context.sampleRate} Hz`);
      this._render();
      return true;
    } catch (error) {
      this._log("tv_relay_failed", error.message || String(error));
      return false;
    }
  }

  // Tell the TV this phone is there and how its voice gets there; repeated while the call lasts.
  _hello(live) {
    if (!this.config.tv || this._live !== live) return;
    const connection = navigator.connection || {};
    const net = connection.type === "wifi" ? "wifi" : connection.type === "cellular" ? "mobil" : "";
    live.net = net;
    this._hass.callWS({ type: "ha_agent/tv/hello", via: live.via || "phone", net }).catch(() => {});
    clearTimeout(live.helloTimer);
    live.helloTimer = setTimeout(() => this._hello(live), 15000);
    this._render();
  }

  // Android and iOS only let a page play sound that starts inside the tap itself, so the
  // speaker element and audio context are created and started here, before any await.
  _unlockAudio() {
    if (!this._speaker) {
      this._speaker = document.createElement("audio");
      this._speaker.autoplay = true;
      this._speaker.setAttribute("playsinline", "");
      this._el("ha-card").appendChild(this._speaker);
    }
    this._speaker.play().catch(() => {});
    if (!this._audioContext) this._audioContext = new (window.AudioContext || window.webkitAudioContext)();
    this._audioContext.resume().catch(() => {});
  }

  _flash(text) {
    this._notice = { text, until: Date.now() + 8000 };
    this._log("notice", text);
    this._render();
  }

  // What happens to the connections, kept on the phone and sent to Home Assistant in batches,
  // also after a while without network (ha_agent/live/log, read with ha_agent/live/log/read).
  _log(kind, detail) {
    const connection = navigator.connection || {};
    const net = `${navigator.onLine === false ? "offline " : ""}${connection.type || ""}${connection.effectiveType ? "/" + connection.effectiveType : ""}`;
    const queue = this._logQueue || (this._logQueue = []);
    queue.push({ t: new Date().toISOString(), kind, detail: detail == null ? null : String(detail).slice(0, 300), net });
    if (queue.length > 300) queue.splice(0, queue.length - 300);
    clearTimeout(this._logTimer);
    this._logTimer = setTimeout(() => this._flushLog(), 2000);
  }

  _flushLog() {
    const queue = this._logQueue;
    if (!queue || !queue.length || !this._hass) return;
    const batch = queue.splice(0, queue.length);
    this._hass.callWS({ type: "ha_agent/live/log", entries: batch }).catch(() => {
      this._logQueue = batch.concat(this._logQueue || []).slice(-300);
      clearTimeout(this._logTimer);
      this._logTimer = setTimeout(() => this._flushLog(), 5000);
    });
  }

  _watchNetwork() {
    if (this._netWatched) return;
    this._netWatched = true;
    window.addEventListener("online", () => this._log("online", null));
    window.addEventListener("offline", () => this._log("offline", null));
    if (navigator.connection) navigator.connection.addEventListener("change", () => this._log("network", null));
    const connection = this._hass && this._hass.connection;
    if (connection && connection.addEventListener) {
      connection.addEventListener("disconnected", () => this._log("ha_disconnected", null));
      connection.addEventListener("ready", () => { this._log("ha_ready", null); this._flushLog(); });
    }
  }

  async _startLive() {
    const live = (this._live = { mood: "thinking", question: "", answer: "", status: "Forbinder", last: Date.now() });
    const started = Date.now();
    const since = () => `${Date.now() - started} ms`;
    this._watchNetwork();
    this._log("start", this.config.tv ? "tv" : "phone");
    if (this.config.tv) live.tvReady = new Promise((resolve) => { live.tvDone = resolve; });
    this._render();
    const session = await this._hass.callWS({ type: "ha_agent/live/session", push_to_talk: !!this.config.tv && !this._handsFree });
    this._log("session", since());
    const pc = (live.pc = new RTCPeerConnection());
    live.audio = this._speaker;
    pc.ontrack = (event) => {
      const stream = event.streams[0];
      if (this.config.tv) {
        // The voice goes to the TV; the phone keeps a muted copy only to draw the orb.
        live.audio.srcObject = stream;
        live.audio.muted = true;
        live.audio.play().catch(() => {});
        live.outLevel = this._meter(stream);
        live.tvStream = stream;
        this._callTv(live, event.track, stream);
        return;
      }
      // Chrome only delivers a remote WebRTC stream to Web Audio while a media element plays it.
      live.audio.srcObject = stream;
      live.audio.play().catch((error) => this._flash(`Lyden blev blokeret: ${error.message}`));
      const context = this._audioContext;
      if (context) {
        // Louder than the device alone: the voice goes through a gain set by the Live volume number.
        // The plain element stays audible until the audio context really runs.
        live.gain = context.createGain();
        context.createMediaStreamSource(stream).connect(live.gain).connect(context.destination);
        this._applyVolume();
        const route = () => {
          live.boosted = context.state === "running";
          live.audio.muted = live.boosted;
        };
        route();
        context.onstatechange = () => this._live === live && route();
        context.resume().then(route).catch(() => {});
      }
      live.outLevel = this._meter(stream);
    };
    live.mic = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    if (this._live !== live) throw new Error("stoppet");
    this._log("mic", since());
    if (this.config.tv && !this._handsFree) live.mic.getAudioTracks().forEach((track) => { track.enabled = false; });
    live.mic.getTracks().forEach((track) => pc.addTrack(track, live.mic));
    live.inLevel = this._meter(live.mic);
    live.channel = pc.createDataChannel("oai-events");
    live.channel.onmessage = (message) => this._onLiveEvent(live, JSON.parse(message.data));
    live.channel.onclose = () => {
      this._log("channel_closed", since());
      if (this._live === live) this._stopLive("Forbindelsen blev afbrudt");
    };
    // A short "disconnected" (e.g. wifi to mobile data) often recovers: wait a moment before giving up.
    const watch = (name, state) => {
      this._log(name, `${state} ${since()}`);
      if (this._live !== live) return;
      clearTimeout(live.lostTimer);
      if (state === "failed" || state === "closed") {
        this._stopLive("Forbindelsen blev afbrudt");
      } else if (state === "disconnected") {
        live.lostTimer = setTimeout(() => {
          if (this._live === live && pc.connectionState !== "connected") this._stopLive("Forbindelsen blev afbrudt");
        }, 6000);
      }
    };
    pc.oniceconnectionstatechange = () => watch("azure_ice", pc.iceConnectionState);
    live.channel.onopen = () => {
      this._log("channel_open", since());
      if (!this.config.tv) Object.assign(live, { mood: "listening", status: "Lytter" });
      const greet = () => {
        if (session.greeting && this._live === live) {
          this._send(live, { type: "response.create", response: { instructions: session.greeting } });
        }
      };
      // On the TV, greet once the TV plays the voice.
      Promise.resolve(live.tvReady).then(greet);
    };
    pc.onconnectionstatechange = () => watch("azure_conn", pc.connectionState);
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    const response = await fetch(session.calls_url, {
      method: "POST",
      body: offer.sdp,
      headers: { Authorization: `Bearer ${session.client_secret}`, "Content-Type": "application/sdp" },
    });
    this._log("azure_answer", `${response.status} ${since()}`);
    if (!response.ok) throw new Error(`Azure svarede ${response.status}`);
    await pc.setRemoteDescription({ type: "answer", sdp: await response.text() });
    live.idle = setInterval(() => {
      if (Date.now() - live.last > LIVE_IDLE_SECONDS * 1000) this._stopLive("Live sluttede efter stilhed");
    }, 5000);
  }

  _applyVolume() {
    const gain = this._live && this._live.gain;
    const volume = this._hass.states[this.config.volume];
    const value = Number(volume && volume.state);
    if (gain) gain.gain.value = Number.isFinite(value) ? value / 100 : 2;
  }

  _stopLive(notice) {
    const live = this._live;
    if (!live) return;
    this._live = null;
    clearInterval(live.idle);
    clearTimeout(live.lostTimer);
    clearTimeout(live.release);
    this._log("stop", notice || "closed");
    if (live.mic) live.mic.getTracks().forEach((track) => track.stop());
    if (live.channel) live.channel.close();
    if (live.pc) live.pc.close();
    if (live.tv) live.tv.close();
    clearTimeout(live.helloTimer);
    clearTimeout(live.tvLost);
    if (live.relay) { live.relay.source.disconnect(); live.relay.processor.disconnect(); live.relay.silent.disconnect(); }
    if (this.config.tv && live.via) this._hass.callWS({ type: "ha_agent/tv/hangup" }).catch(() => {});
    if (live.tvDone) live.tvDone();
    if (live.audio) Object.assign(live.audio, { srcObject: null, muted: false });
    if (live.gain) live.gain.disconnect();
    if (live.question || live.answer) this._report("idle", live.question, live.answer);
    if (notice) this._flash(notice);
    this._render();
  }

  _meter(stream) {
    const context = this._audioContext;
    const analyser = context.createAnalyser();
    analyser.fftSize = 512;
    context.createMediaStreamSource(stream).connect(analyser);
    const data = new Uint8Array(analyser.fftSize);
    return () => {
      analyser.getByteTimeDomainData(data);
      let sum = 0;
      for (const value of data) sum += ((value - 128) / 128) ** 2;
      return Math.min(1, Math.sqrt(sum / data.length) * 4);
    };
  }

  _send(live, event) {
    if (live.channel && live.channel.readyState === "open") live.channel.send(JSON.stringify(event));
  }

  _reportMood() {
    // Other screens (the TV) follow this conversation: tell Home Assistant when the mood changes,
    // and while speaking, the growing answer about once a second.
    const live = this._live;
    if (!live) return;
    const now = Date.now();
    const moodChanged = live.reportedMood !== live.mood;
    const textChanged = live.reportedText !== `${live.question}|${live.answer}` && now - (live.reportedAt || 0) > 1000;
    if (!moodChanged && !textChanged) return;
    Object.assign(live, { reportedMood: live.mood, reportedText: `${live.question}|${live.answer}`, reportedAt: now });
    this._report(live.mood, live.question === "…" ? null : live.question, live.answer);
  }

  _report(state, question, answer) {
    this._hass.callWS({ type: "ha_agent/live/report", state, question: question || null, answer: answer || null }).catch(() => {});
  }

  async _onLiveEvent(live, event) {
    if (this._live !== live) return;
    live.last = Date.now();
    switch (event.type) {
      case "input_audio_buffer.speech_started":
        Object.assign(live, { mood: "listening", status: "Lytter", question: "…", answer: "", heard: "" });
        break;
      case "conversation.item.input_audio_transcription.delta":
        live.heard = (live.heard || "") + event.delta;
        live.question = live.heard;
        break;
      case "conversation.item.input_audio_transcription.failed":
        live.question = "";
        break;
      case "conversation.item.input_audio_transcription.completed":
        live.question = event.transcript.trim();
        this._log("heard", live.question);
        this._report("thinking", live.question, null);
        break;
      case "input_audio_buffer.speech_stopped":
      case "response.created":
        Object.assign(live, { mood: "thinking", status: "Tænker" });
        break;
      case "response.output_audio_transcript.delta":
        if (live.newAnswer) Object.assign(live, { answer: "", newAnswer: false });
        live.answer += event.delta;
        Object.assign(live, { mood: "speaking", status: "Taler" });
        break;
      case "output_audio_buffer.started":
        if (live.committedAt) {
          this._log("answer_audio", `${Date.now() - live.committedAt} ms after release`);
          live.committedAt = 0;
        }
        Object.assign(live, { mood: "speaking", status: "Taler" });
        this._jarvisTalks(live, true);
        break;
      case "output_audio_buffer.stopped":
      case "output_audio_buffer.cleared":
        if (this._handsFree) {
          Object.assign(live, { mood: "speaking", status: "Taler" });
          this._jarvisTalks(live, false);
          break;
        }
        Object.assign(live, this.config.tv && !live.held
          ? { mood: "idle", status: "Hold inde for at tale" } : { mood: "listening", status: "Lytter" });
        break;
      case "response.done": {
        live.newAnswer = true;
        if (event.response.status === "cancelled") break;
        const calls = (event.response.output || []).filter((item) => item.type === "function_call");
        if (!calls.length) {
          if (live.answer) this._report("idle", live.question, live.answer);
          break;
        }
        Object.assign(live, { mood: "thinking", status: "Arbejder" });
        for (const call of calls) {
          let output;
          try {
            output = await this._hass.callWS({ type: "ha_agent/live/tool", name: call.name, arguments: call.arguments || "{}" });
          } catch (error) {
            output = { error: error.message || String(error) };
          }
          this._send(live, { type: "conversation.item.create", item: { type: "function_call_output", call_id: call.call_id, output: JSON.stringify(output) } });
        }
        // The user started talking while the tools ran: let them finish instead.
        if (!live.held) this._send(live, { type: "response.create" });
        break;
      }
      case "error":
        this._log("error", (event.error && (event.error.code || "") + " " + (event.error.message || "")) || "fejl");
        this._flash(`Live: ${(event.error && event.error.message) || "fejl"}`);
        break;
    }
    this._render();
  }

  _assist() {
    const action = this.config.tap_action || Object.assign(
      { action: "assist", start_listening: true },
      this.config.pipeline_id ? { pipeline_id: this.config.pipeline_id } : {});
    this.dispatchEvent(new CustomEvent("hass-action", {
      bubbles: true,
      composed: true,
      detail: { config: { tap_action: action }, action: "tap" },
    }));
  }

  _render() {
    this._applyVolume();
    this._reportMood();
    const conversation = this._hass.states[this.config.entity];
    const live = this._live;
    const attrs = live ? { question: live.question, answer: live.answer } : conversation ? conversation.attributes : {};
    const mood = this._mood();
    this._moodName = mood;
    this._el(".name").textContent = this.config.name;
    const status = this._el(".status");
    status.textContent = live ? `Live · ${live.status}` : conversation ? MOODS[mood].label : `Mangler ${this.config.entity}`;
    status.style.color = `rgb(${MOODS[mood].color.join(",")})`;
    const age = attrs.answered_at ? (Date.now() - new Date(attrs.answered_at).getTime()) / 1000 : Infinity;
    const mirrored = !live && conversation && conversation.attributes.live && mood !== "idle";
    const showAnswer = Boolean(live) || mirrored || mood === "thinking" || age < ANSWER_SECONDS;
    this._el(".question").textContent = attrs.question ? `“${attrs.question}”` : "";
    const answer = this._el(".answer");
    const answerText = mood === "thinking" && !attrs.answer ? "…" : attrs.answer || "";
    if (answer.textContent !== answerText) {
      answer.textContent = answerText;
      answer.style.fontSize = answerText.length > 160 ? "clamp(14px, 1.6vw, 28px)" : "";
      answer.scrollTop = answer.scrollHeight;
    }
    const speakerState = this._hass.states[this.config.speaker];
    const speaker = attrs.speaker || (speakerState && speakerState.state);
    const notice = this._notice && this._notice.until > Date.now() ? this._notice.text : "";
    const sound = live && live.gain ? (live.boosted ? ` · lyd ×${live.gain.gain.value.toFixed(1)}` : " · lyd ikke forstærket") : "";
    const liveHint = this.config.tv
      ? (live && live.via === "phone" ? `📱 Jarvis svarer på telefonen${live.net ? " · " + live.net : ""}`
        : live && live.onTv ? `📺 Tv · ${live.via === "relay" ? "via Home Assistant" : "direkte"}${live.net ? " · " + live.net : ""} · `
          + (this._handsFree ? "tal bare; tryk på kuglen for at afbryde" : "hold kuglen inde for at tale")
        : "Forbinder til tv'et …")
      : `Tryk på kuglen for at stoppe${sound}`;
    this._el(".end").style.display = live && this.config.tv ? "block" : "none";
    this._el("ha-card").classList.toggle("live", !!live);
    this._el(".where").textContent = notice || (live ? liveHint : speaker && speaker !== "Telefon" ? `🔊 ${speaker}` : "");
    this._el(".bottom").style.opacity = showAnswer || notice ? 1 : 0;
    this._el(".hint").style.opacity = showAnswer || (this.config.tap_action && this.config.tap_action.action) === "none" ? 0 : 0.35;
  }

  _tick(time) {
    this._frame = requestAnimationFrame((t) => this._tick(t));
    if (!this._size || !this._hass) return;
    if (!this._lastRender || time - this._lastRender > 500) {
      this._lastRender = time;
      if (this.getBoundingClientRect().height !== this._hostHeight) this._fit();
      if (!this._resize) {
        const rect = this._canvas.getBoundingClientRect();
        if (rect.width !== this._size.w || rect.height !== this._size.h) this._fit();
      }
      this._render();
      this._el(".clock").textContent = new Date().toLocaleTimeString("da-DK", { hour: "2-digit", minute: "2-digit" });
    }
    // Movement follows time, not frames, so a 120 Hz phone and a 46 Hz TV turn alike.
    const frames = Math.min(4, ((time - (this._lastFrame || time)) / 1000) * 60 * MOTION);
    this._lastFrame = time;
    this._step = frames;
    const ease = 1 - Math.pow(0.93, frames / MOTION);
    const mood = MOODS[this._moodName || "idle"];
    for (let i = 0; i < 3; i++) this._color[i] += (mood.color[i] - this._color[i]) * ease;
    const live = this._live;
    // A screen that only shows the conversation (the TV) can hand in the level of the voice it plays.
    const level = live
      ? Math.max(live.inLevel ? live.inLevel() : 0, live.outLevel ? live.outLevel() : 0)
      : this.voiceLevel ? this.voiceLevel() : 0;
    this._energy += (mood.energy + level * 0.8 - this._energy) * ease;
    this._spin += (0.004 + this._energy * 0.02) * frames;
    if (this._moodName === "listening" && (!this._lastRipple || time - this._lastRipple > 700)) {
      this._lastRipple = time;
      this._ripples.push({ born: time });
    }
    this._draw(time / 1000);
  }

  _draw(t) {
    const ctx = this._ctx;
    const { w, h } = this._size;
    const cx = w / 2;
    const cy = h * 0.47;
    const r = Math.min(w, h) * 0.16;
    const e = this._energy;
    const rgb = this._color.map(Math.round).join(",");
    const rgba = (a) => `rgba(${rgb},${a})`;
    ctx.clearRect(0, 0, w, h);

    // Outer glow and breathing core.
    const breath = 1 + Math.sin(t * (1 + e * 2)) * (0.03 + e * 0.04);
    const glow = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * 3.2);
    glow.addColorStop(0, rgba(0.35 * (0.6 + e)));
    glow.addColorStop(0.35, rgba(0.08));
    glow.addColorStop(1, rgba(0));
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, w, h);
    const core = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * 0.62 * breath);
    core.addColorStop(0, "rgba(255,255,255,0.95)");
    core.addColorStop(0.25, rgba(0.9));
    core.addColorStop(1, rgba(0));
    ctx.fillStyle = core;
    ctx.beginPath();
    ctx.arc(cx, cy, r * 0.62 * breath, 0, Math.PI * 2);
    ctx.fill();

    // Segmented rings turning at different speeds.
    ctx.lineCap = "round";
    [
      { radius: 0.82, segments: 3, width: 3, speed: 1, gap: 0.5 },
      { radius: 1.0, segments: 8, width: 1.5, speed: -0.6, gap: 0.35 },
      { radius: 1.18, segments: 2, width: 2, speed: 0.35, gap: 1.2 },
    ].forEach((ring, index) => {
      const step = (Math.PI * 2) / ring.segments;
      ctx.strokeStyle = rgba(0.5 + 0.3 * e - index * 0.1);
      ctx.lineWidth = ring.width;
      for (let s = 0; s < ring.segments; s++) {
        const start = this._spin * ring.speed * 3 + s * step;
        ctx.beginPath();
        ctx.arc(cx, cy, r * ring.radius, start, start + step - ring.gap);
        ctx.stroke();
      }
    });

    // Speaking: a living waveform around the orb.
    if (e > 0.3 && this._moodName === "speaking") {
      const bars = 96;
      ctx.lineWidth = 2;
      ctx.strokeStyle = rgba(0.75);
      for (let i = 0; i < bars; i++) {
        const a = (i / bars) * Math.PI * 2;
        const wave = Math.abs(Math.sin(t * 6 + i * 0.45) * Math.sin(t * 2.3 + i * 0.13) + Math.sin(t * 9 + i) * 0.25);
        const inner = r * 1.32;
        const outer = inner + r * (0.05 + wave * 0.35);
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(a) * inner, cy + Math.sin(a) * inner);
        ctx.lineTo(cx + Math.cos(a) * outer, cy + Math.sin(a) * outer);
        ctx.stroke();
      }
    }

    // Listening: ripples moving outwards.
    const now = t * 1000;
    this._ripples = this._ripples.filter((ripple) => now - ripple.born < 2400);
    this._ripples.forEach((ripple) => {
      const p = (now - ripple.born) / 2400;
      ctx.strokeStyle = rgba(0.6 * (1 - p));
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(cx, cy, r * (1.2 + p * 1.6), 0, Math.PI * 2);
      ctx.stroke();
    });

    // Orbiting particles.
    this._particles.forEach((p) => {
      p.angle += p.speed * (1 + e * 4) * (this._step || 1);
      const wobble = Math.sin(t + p.phase) * 0.08;
      const dist = r * (p.radius + wobble);
      ctx.fillStyle = rgba(0.25 + 0.5 * Math.abs(Math.sin(t * 0.8 + p.phase)));
      ctx.beginPath();
      ctx.arc(cx + Math.cos(p.angle) * dist, cy + Math.sin(p.angle) * dist, p.size, 0, Math.PI * 2);
      ctx.fill();
    });
  }
}

if (!customElements.get("jarvis-card")) {
  customElements.define("jarvis-card", JarvisCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "jarvis-card",
    name: "Jarvis",
    description: "Animated orb for the HA conversation agent, with the latest question and answer.",
  });
}

// Your own instructions for Jarvis live: a multi-line box on the dashboard, saved with the button.
// Config: optional title (default "Instrukser"), optional rows (default 8).
class JarvisInstructionsCard extends HTMLElement {
  setConfig(config) {
    this.config = Object.assign({ title: "Instrukser", rows: 8 }, config || {});
    if (this._box) this._head.textContent = this.config.title;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._box) this._build();
    if (!this._loaded && !this._loading) this._load();
  }

  getCardSize() { return 4; }
  getGridOptions() { return { columns: 12, rows: "auto" }; }

  _build() {
    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `
      <style>
        ha-card { padding: 16px; }
        .head { font-size: 16px; font-weight: 500; margin-bottom: 10px; }
        textarea {
          box-sizing: border-box; width: 100%; resize: vertical; min-height: 9em;
          font: 14px/1.5 var(--paper-font-body1_-_font-family, inherit);
          color: var(--primary-text-color); background: var(--input-fill-color, var(--secondary-background-color));
          border: 1px solid var(--divider-color); border-radius: 8px; padding: 10px 12px; outline: none;
        }
        textarea:focus { border-color: var(--primary-color); }
        .foot { display: flex; align-items: center; margin-top: 10px; }
        .note { flex: 1; font-size: 12px; color: var(--secondary-text-color); }
        .note.bad { color: var(--error-color); }
        button {
          border: 0; border-radius: 18px; padding: 8px 18px; font-size: 14px; font-weight: 500; font-family: inherit; cursor: pointer;
          background: var(--primary-color); color: var(--text-primary-color, #fff);
        }
        button[disabled] { opacity: 0.4; cursor: default; }
      </style>
      <ha-card>
        <div class="head"></div>
        <textarea spellcheck="true" placeholder="Fx: Kald mig Stig. Svar kort. Start hver samtale med et sci-fi-citat."></textarea>
        <div class="foot"><span class="note"></span><button disabled>Gem</button></div>
      </ha-card>`;
    this._head = root.querySelector(".head");
    this._box = root.querySelector("textarea");
    this._note = root.querySelector(".note");
    this._button = root.querySelector("button");
    this._head.textContent = this.config.title;
    this._box.rows = this.config.rows;
    this._box.disabled = true;
    this._box.addEventListener("input", () => this._changed());
    this._box.addEventListener("keydown", (event) => {
      if (event.key === "s" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); this._save(); }
    });
    this._button.addEventListener("click", () => this._save());
  }

  async _load() {
    this._loading = true;
    try {
      const result = await this._hass.callWS({ type: "ha_agent/instructions" });
      this._saved = result.text || "";
      this._max = result.max || 2000;
      this._box.maxLength = this._max;
      this._box.value = this._saved;
      this._box.disabled = false;
      this._loaded = true;
      this._changed();
    } catch (error) {
      this._show("Kunne ikke hente instrukserne: " + (error.message || error.code || error), true);
    } finally {
      this._loading = false;
    }
  }

  _changed() {
    const dirty = this._box.value !== this._saved;
    this._button.disabled = !dirty || this._saving;
    this._show(`${this._box.value.length} / ${this._max} tegn` + (dirty ? " · ikke gemt" : " · gælder fra næste samtale"));
  }

  async _save() {
    if (!this._loaded || this._saving || this._box.value === this._saved) return;
    this._saving = true;
    this._button.disabled = true;
    try {
      const result = await this._hass.callWS({ type: "ha_agent/instructions/save", text: this._box.value });
      this._saved = result.text;
      if (this._box.value.trim() === result.text) this._box.value = result.text;
      this._saving = false;
      this._changed();
      this._show("Gemt ✓ · gælder fra næste samtale");
    } catch (error) {
      this._saving = false;
      this._changed();
      this._show("Ikke gemt: " + (error.message || error.code || error), true);
    }
  }

  _show(text, bad) {
    this._note.textContent = text;
    this._note.className = bad ? "note bad" : "note";
  }
}

if (!customElements.get("jarvis-instructions-card")) {
  customElements.define("jarvis-instructions-card", JarvisInstructionsCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "jarvis-instructions-card",
    name: "Jarvis instructions",
    description: "Your own instructions for Jarvis live, in a multi-line box.",
  });
}
