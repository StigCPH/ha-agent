// Jarvis dashboard card: an animated orb that follows what the HA conversation agent is doing.
// Config: entity (default sensor.ha_conversation), optional satellite (assist_satellite.*),
// optional speaker (default select.ha_reply_speaker), optional name (default "JARVIS"),
// full_height (default true: fills the screen below the header, for a panel view),
// tap_action (default: open Assist and start listening; pipeline_id picks a pipeline).

const MOODS = {
  idle:      { color: [56, 189, 248],  energy: 0.18, label: "Venter" },
  listening: { color: [103, 232, 249], energy: 0.65, label: "Lytter" },
  thinking:  { color: [167, 139, 250], energy: 1.0,  label: "Tænker" },
  speaking:  { color: [45, 212, 191],  energy: 0.8,  label: "Taler" },
};
const ANSWER_SECONDS = 120;

class JarvisCard extends HTMLElement {
  setConfig(config) {
    this.config = {
      entity: "sensor.ha_conversation",
      speaker: "select.ha_reply_speaker",
      name: "JARVIS",
      ...config,
    };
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
  }

  disconnectedCallback() {
    cancelAnimationFrame(this._frame);
    this._frame = null;
    this._resize?.disconnect();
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
        ha-card.full { border-radius: 0; height: calc(100vh - var(--header-height, 56px)); }
        canvas { position: absolute; inset: 0; width: 100%; height: 100%; }
        .top { position: absolute; top: 4%; left: 0; right: 0; text-align: center; }
        .name { font-size: clamp(18px, 2.6vw, 40px); letter-spacing: 0.6em; font-weight: 300;
          padding-left: 0.6em; opacity: 0.9; }
        .status { margin-top: 0.4em; font-size: clamp(12px, 1.3vw, 22px); letter-spacing: 0.3em;
          text-transform: uppercase; opacity: 0.6; transition: color 0.6s; }
        .clock { position: absolute; top: 4%; right: 4%; font-size: clamp(14px, 1.6vw, 28px);
          opacity: 0.45; font-variant-numeric: tabular-nums; }
        .bottom { position: absolute; left: 8%; right: 8%; bottom: 6%; text-align: center;
          transition: opacity 1.2s; }
        .question { font-size: clamp(13px, 1.4vw, 24px); opacity: 0.55; margin-bottom: 0.6em; }
        .answer { font-size: clamp(16px, 2.2vw, 38px); font-weight: 300; line-height: 1.35;
          max-height: 6.8em; overflow: hidden; text-shadow: 0 0 18px rgba(56, 189, 248, 0.35); }
        canvas { cursor: pointer; }
        .hint { position: absolute; left: 0; right: 0; bottom: 6%; text-align: center; pointer-events: none;
          font-size: clamp(11px, 1.1vw, 18px); letter-spacing: 0.2em; opacity: 0.35; transition: opacity 1.2s; }
        .where { margin-top: 0.7em; font-size: clamp(11px, 1.1vw, 18px); opacity: 0.45; letter-spacing: 0.15em; }
      </style>
      <ha-card>
        <canvas></canvas>
        <div class="top"><div class="name"></div><div class="status"></div></div>
        <div class="clock"></div>
        <div class="hint">Tryk på kuglen for at tale</div>
        <div class="bottom"><div class="question"></div><div class="answer"></div><div class="where"></div></div>
      </ha-card>`;
    this._el = (selector) => root.querySelector(selector);
    if (this.config.full_height !== false) this._el("ha-card").classList.add("full");
    this._canvas = this._el("canvas");
    this._ctx = this._canvas.getContext("2d");
    this._resize = new ResizeObserver(() => this._fit());
    this._resize.observe(this._el("ha-card"));
    this._canvas.addEventListener("click", () => this._tap());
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
    const rect = this._canvas.getBoundingClientRect();
    const ratio = window.devicePixelRatio || 1;
    this._canvas.width = Math.max(1, rect.width * ratio);
    this._canvas.height = Math.max(1, rect.height * ratio);
    this._ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    this._size = { w: rect.width, h: rect.height };
  }

  _mood() {
    const hass = this._hass;
    const satellite = this.config.satellite && hass.states[this.config.satellite];
    if (satellite) {
      if (satellite.state === "listening") return "listening";
      if (satellite.state === "processing") return "thinking";
      if (satellite.state === "responding") return "speaking";
    }
    const conversation = hass.states[this.config.entity];
    if (!conversation) return "idle";
    if (conversation.state === "thinking") return "thinking";
    const { answer, answered_at: at } = conversation.attributes;
    if (answer && at) {
      const elapsed = (Date.now() - new Date(at).getTime()) / 1000;
      const speaking = Math.min(40, 1.5 + answer.length * 0.07);
      if (elapsed >= 0 && elapsed < speaking) return "speaking";
    }
    return "idle";
  }

  _tap() {
    const action = this.config.tap_action || {
      action: "assist",
      start_listening: true,
      ...(this.config.pipeline_id ? { pipeline_id: this.config.pipeline_id } : {}),
    };
    this._ripples.push({ born: performance.now() });
    this.dispatchEvent(new CustomEvent("hass-action", {
      bubbles: true,
      composed: true,
      detail: { config: { tap_action: action }, action: "tap" },
    }));
  }

  _render() {
    const conversation = this._hass.states[this.config.entity];
    const attrs = conversation ? conversation.attributes : {};
    const mood = this._mood();
    this._moodName = mood;
    this._el(".name").textContent = this.config.name;
    const status = this._el(".status");
    status.textContent = conversation ? MOODS[mood].label : `Mangler ${this.config.entity}`;
    status.style.color = `rgb(${MOODS[mood].color.join(",")})`;
    const age = attrs.answered_at ? (Date.now() - new Date(attrs.answered_at).getTime()) / 1000 : Infinity;
    const showAnswer = mood === "thinking" || age < ANSWER_SECONDS;
    this._el(".question").textContent = attrs.question ? `“${attrs.question}”` : "";
    this._el(".answer").textContent = mood === "thinking" ? "…" : attrs.answer || "";
    const speaker = attrs.speaker || this._hass.states[this.config.speaker]?.state;
    this._el(".where").textContent = speaker && speaker !== "Telefon" ? `🔊 ${speaker}` : "";
    this._el(".bottom").style.opacity = showAnswer ? 1 : 0;
    this._el(".hint").style.opacity = showAnswer || this.config.tap_action?.action === "none" ? 0 : 0.35;
  }

  _tick(time) {
    this._frame = requestAnimationFrame((t) => this._tick(t));
    if (!this._size || !this._hass) return;
    if (!this._lastRender || time - this._lastRender > 500) {
      this._lastRender = time;
      this._render();
      this._el(".clock").textContent = new Date().toLocaleTimeString("da-DK", { hour: "2-digit", minute: "2-digit" });
    }
    const mood = MOODS[this._moodName || "idle"];
    for (let i = 0; i < 3; i++) this._color[i] += (mood.color[i] - this._color[i]) * 0.07;
    this._energy += (mood.energy - this._energy) * 0.07;
    this._spin += 0.004 + this._energy * 0.02;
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
      p.angle += p.speed * (1 + e * 4);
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
