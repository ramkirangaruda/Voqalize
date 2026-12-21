// One interface over two ways of talking to the co-pilot:
//  - voice: a Voqalize call (WebRTC), the brain answers with speech + ui-commands
//  - text:  POST /api/chat, which runs the same co-pilot code and returns the same commands
// The page handles both identically through onReply / onAction.

export class Agent {
  constructor({ role, truckId, lang, onReply, onAction, onUser, onStatus }) {
    this.role = role;
    this.truckId = truckId;
    this.lang = lang;
    this.onReply = onReply || (() => {});
    this.onAction = onAction || (() => {});
    this.onUser = onUser || (() => {});
    this.onStatus = onStatus || (() => {});
    this.session = sessionStorage.getItem("saathi-session") || Math.random().toString(36).slice(2);
    sessionStorage.setItem("saathi-session", this.session);
    this.voice = null; // PipecatClient when a call is live
    this.speakAloud = false; // text mode: read replies with the browser's own speech
  }

  get inCall() {
    return !!this.voice;
  }

  static async voiceAvailable() {
    try {
      const r = await fetch("/api/voice/status");
      return (await r.json()).enabled;
    } catch {
      return false;
    }
  }

  // ── text mode ──────────────────────────────────────────────
  async _chat(body) {
    const r = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session: this.session, role: this.role, truck_id: this.truckId, lang: this.lang, ...body }),
    });
    const data = await r.json();
    for (const a of data.actions || []) this.onAction(a.command, a.payload);
    if (data.text) {
      this.lang = data.lang || this.lang;
      this.onReply(data.text, data.lang);
      if (this.speakAloud) this._speakLocal(data.text, data.lang);
    }
    return data;
  }

  _speakLocal(text, lang) {
    if (!("speechSynthesis" in window)) return;
    const u = new SpeechSynthesisUtterance(text);
    u.lang = { hi: "hi-IN", ta: "ta-IN", en: "en-IN" }[lang] || "en-IN";
    speechSynthesis.cancel();
    speechSynthesis.speak(u);
  }

  async greet() {
    if (this.voice) return;
    return this._chat({ greet: true });
  }

  // A typed line, or a tapped chip. In a call it is sent as a typed user turn.
  async send(text) {
    if (!text) return;
    if (!text.startsWith("[sensor]")) this.onUser(text, false);
    if (this.voice) {
      try {
        this.voice.sendText(text);
      } catch (e) {
        console.warn("sendText failed", e);
      }
      return;
    }
    return this._chat({ text });
  }

  // A simulated sensor event (lane drift, a new restriction). The co-pilot treats
  // it as its cue to speak up without being asked.
  async sensor(event) {
    this.onUser(event, true);
    return this.send(`[sensor] ${event}`);
  }

  // ── voice mode ─────────────────────────────────────────────
  async startVoice() {
    this.onStatus("connecting");
    // Bundled from @pipecat-ai/client-js and @voqalize/client-transport (see frontend/build).
    const { PipecatClient, RTVIEvent, createVoqalizeTransport } = await import("./vendor/voice.js");
    const r = await fetch("/api/voice/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role: this.role, truck_id: this.truckId, lang: this.lang }),
    });
    const body = await r.json();
    if (!r.ok) {
      this.onStatus("error", body.detail || body.error || body.message || `HTTP ${r.status}`);
      return false;
    }
    const client = new PipecatClient({ transport: createVoqalizeTransport(), enableMic: true, enableCam: false });
    client.on(RTVIEvent.UICommand, (msg) => {
      const m = msg && msg.command ? msg : msg?.data || {};
      this.onAction(m.command, m.payload || {});
    });
    client.on(RTVIEvent.UserTranscript, (d) => {
      if (d?.final && d.text) this.onUser(d.text, false, true);
    });
    client.on(RTVIEvent.BotTranscript, (d) => {
      if (d?.text) this.onReply(d.text, null, true);
    });
    client.on(RTVIEvent.Disconnected, () => {
      this.voice = null;
      this.onStatus("ended");
    });
    // The transport wants the headers as a real Headers object.
    const params = {
      ...body,
      webrtc_request_params: { ...body.webrtc_request_params, headers: new Headers(body.webrtc_request_params?.headers || {}) },
    };
    try {
      await client.connect(params);
    } catch (e) {
      this.onStatus("error", String(e));
      return false;
    }
    this.voice = client;
    this.onStatus("live");
    return true;
  }

  async stopVoice() {
    const c = this.voice;
    this.voice = null;
    if (c) {
      try {
        await c.disconnectBot();
      } catch {}
      try {
        await c.disconnect();
      } catch {}
    }
    this.onStatus("ended");
  }
}
