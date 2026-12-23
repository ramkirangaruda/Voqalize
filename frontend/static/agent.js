// In the Android app the pages are bundled into the APK and talk to a hosted server.
// SAATHI_BASE (set by the app shell before this module loads) is that server's address;
// in a normal browser it is empty and every call stays on the page's own origin.
const api = (path) => (globalThis.SAATHI_BASE || "") + path;

// The microphone as a phone call opens it: the browser's echo canceller (the agent's own
// voice from the loudspeaker), noise suppression and gain control, one channel. The voice
// transport asks for the first three already; they are spelled out here so nobody turns
// them off by accident. voiceIsolation is used only where the browser has it.
const MIC_CONSTRAINTS = { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1, voiceIsolation: true };
const HEADSET = /bluetooth|headset|hands-?free|\bsco\b|buds|airpods|earphone|neckband/i;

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
    this.lastBotAt = 0; // when the agent last produced words (voice call)
    this._botWaiters = [];
  }

  _botActivity() {
    this.lastBotAt = performance.now();
    const w = this._botWaiters;
    this._botWaiters = [];
    w.forEach((f) => f(true));
  }

  // Resolves true when the agent next produces words or a screen command, false on timeout.
  waitForBot(ms) {
    return new Promise((resolve) => {
      const t = setTimeout(() => {
        this._botWaiters = this._botWaiters.filter((f) => f !== done);
        resolve(false);
      }, ms);
      const done = (v) => {
        clearTimeout(t);
        resolve(v);
      };
      this._botWaiters.push(done);
    });
  }

  get inCall() {
    return !!this.voice;
  }

  static async voiceAvailable() {
    try {
      const r = await fetch(api("/api/voice/status"));
      return (await r.json()).enabled;
    } catch {
      return false;
    }
  }

  // ── text mode ──────────────────────────────────────────────
  async _chat(body) {
    const r = await fetch(api("/api/chat"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session: this.session, role: this.role, truck_id: this.truckId, lang: this.lang, ...body }),
    });
    if (!r.ok) throw new Error(`chat HTTP ${r.status}`);
    const data = await r.json();
    for (const a of data.actions || []) this.onAction(a.command, a.payload);
    if (data.text) {
      this.lang = data.lang || this.lang;
      this.onReply(data.text, data.lang);
      if (this.speakAloud) this._speakLocal(data.text, data.lang);
    }
    return data;
  }

  // The browser's own voice: the fallback when the voice call is down or not answering.
  // Returns false when the browser has no voice for this language (Kannada is often missing).
  _speakLocal(text, lang) {
    if (globalThis.SaathiNative?.speak) {
      globalThis.SaathiNative.speak(text, lang).then((ok) => {
        if (!ok) this._speakBrowser(text, lang);
      });
      return true;
    }
    return this._speakBrowser(text, lang);
  }

  _speakBrowser(text, lang) {
    if (!("speechSynthesis" in window)) return false;
    const tag = { hi: "hi-IN", ta: "ta-IN", kn: "kn-IN", en: "en-IN" }[lang] || "en-IN";
    const voices = speechSynthesis.getVoices();
    const voice = voices.find((v) => v.lang === tag) || voices.find((v) => v.lang.startsWith(tag.slice(0, 2)));
    if (!voice && voices.length && tag !== "en-IN") return false;
    const u = new SpeechSynthesisUtterance(text);
    u.lang = tag;
    if (voice) u.voice = voice;
    speechSynthesis.cancel();
    speechSynthesis.speak(u);
    return true;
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

  // Deliver one alert to the driver and say how it went: {path, replyMs, ok}.
  //  - in a call: ask the agent; if it has not answered in 6 s, or the send fails, read the
  //    same reply with the browser's voice so the warning is never lost
  //  - not in a call: ask the co-pilot over HTTP (the reply is read aloud if "read aloud" is on)
  async alertTurn(seq) {
    const t0 = performance.now();
    const line = `[sensor] alert ${seq}`;
    if (this.voice) {
      let sent = false;
      try {
        this.voice.sendText(line);
        sent = true;
      } catch (e) {
        console.warn("alert sendText failed", e);
      }
      if (sent && (await this.waitForBot(6000))) return { path: "voice", replyMs: Math.round(performance.now() - t0), ok: true };
    }
    // Fallback (or no call): get the localized text over HTTP and speak it here.
    const wasLoud = this.speakAloud;
    this.speakAloud = true;
    try {
      const data = await this._chat({ text: line });
      const spoke = !!data.text && "speechSynthesis" in window;
      return { path: this.voice ? "local" : "text", replyMs: Math.round(performance.now() - t0), ok: !!data.text || data.intent === "noop", note: this.voice ? "voice call did not answer" : "" , spoke };
    } catch (e) {
      return { path: this.voice ? "local" : "text", replyMs: null, ok: false, note: String(e) };
    } finally {
      this.speakAloud = wasLoud;
    }
  }

  // ── voice mode ─────────────────────────────────────────────
  async startVoice() {
    this.onStatus("connecting");
    // Bundled from @pipecat-ai/client-js and @voqalize/client-transport (see frontend/build).
    const { PipecatClient, RTVIEvent, createVoqalizeTransport, VoqalizeMediaManager } = await import("./vendor/voice.js");
    const r = await fetch(api("/api/voice/start"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role: this.role, truck_id: this.truckId, lang: this.lang }),
    });
    const body = await r.json();
    if (!r.ok) {
      this.onStatus("error", body.detail || body.error || body.message || `HTTP ${r.status}`);
      return false;
    }
    // The transport plays nothing by itself: the page owns the speaker element. Without
    // this the call connects, transcripts arrive, and the agent is silent.
    const audioEl = document.createElement("audio");
    audioEl.autoplay = true;
    audioEl.playsInline = true;
    audioEl.style.display = "none";
    document.body.appendChild(audioEl);
    // In the Android app: put the phone in call mode and route to a headset if there is one
    // (SaathiAudioPlugin.java). In a browser this does not exist and the browser decides.
    const nativeAudio = globalThis.SaathiNative?.audio;
    let route = null;
    if (nativeAudio) {
      route = await nativeAudio.start().catch((e) => (this.onStatus("log", `call audio: ${e}`), null));
      this._routeSub = await nativeAudio.onRoute?.((r) => this.onStatus("audio", r)).catch?.(() => null);
    }
    const mediaManager = new VoqalizeMediaManager({ audioConstraints: MIC_CONSTRAINTS });
    const detach = mediaManager.bindOutputElement(audioEl);
    this._cleanup = () => {
      try { detach(); } catch {}
      audioEl.srcObject = null;
      audioEl.remove();
    };
    const why = (h) => (h?.problem ? [h.problem.code, h.problem.by].filter(Boolean).join("/") : h?.state || "?");
    let lastHealth = "";
    const stopHealth = mediaManager.onCallHealthChanged(({ mic, speaker, connection }) => {
      // Every change is reported in full, so a test report shows exactly what the phone saw.
      const line = JSON.stringify({ mic: { state: mic.state, why: why(mic), device: mic.device?.label }, speaker: { state: speaker.state, why: why(speaker) }, connection });
      if (line !== lastHealth) {
        lastHealth = line;
        this.onStatus("log", line.slice(0, 400));
      }
      if (speaker.state === "blocked") this.onStatus("health", "The browser is blocking the agent's voice. Tap anywhere on the page, or check the tab isn't muted.");
      else if (speaker.state === "recovering") this.onStatus("health", "The speaker stalled; trying to recover…");
      else if (mic.state === "failed" || mic.state === "degraded") this.onStatus("health", `Microphone problem (${why(mic)}). Check the browser's mic permission and input device.`);
      else if (connection.downlink === "poor" || connection.downlink === "bad") this.onStatus("health", "Weak connection: the agent's voice may break up.");
    });
    const prevCleanup = this._cleanup;
    this._cleanup = () => { try { stopHealth(); } catch {} prevCleanup(); };
    const client = new PipecatClient({
      transport: createVoqalizeTransport({ mediaManager }),
      enableMic: true,
      enableCam: false,
      callbacks: {
        onTrackStarted: (track, participant) => {
          if (participant?.local || track.kind !== "audio") return;
          audioEl.srcObject = new MediaStream([track]);
          audioEl.play().catch(() => this.onStatus("health", "Tap anywhere on the page to let the browser play the agent's voice."));
        },
      },
    });
    client.on(RTVIEvent.UICommand, (msg) => {
      const m = msg && msg.command ? msg : msg?.data || {};
      this._botActivity();
      this.onAction(m.command, m.payload || {});
    });
    client.on(RTVIEvent.UserTranscript, (d) => {
      if (d?.final && d.text) this.onUser(d.text, false, true);
    });
    client.on(RTVIEvent.BotTranscript, (d) => {
      this._botActivity();
      if (d?.text) this.onReply(d.text, null, true);
    });
    client.on(RTVIEvent.Disconnected, (d) => {
      this.onStatus("log", `disconnected ${d ? JSON.stringify(d).slice(0, 200) : ""} after ${Math.round(performance.now() - (this._connectedAt || performance.now()))}ms`);
      this.voice = null;
      this._cleanup?.();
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
    this._connectedAt = performance.now();
    this.onStatus("live");
    await this._preferHeadsetMic(client);
    if (nativeAudio) route = (await nativeAudio.refresh().catch(() => null)) || route;
    if (route) this.onStatus("audio", route);
    return true;
  }

  // A headset microphone is next to the driver's mouth: always better than the phone's own
  // in a cab. Switch to it when the browser lists one (labels are visible once mic access
  // is granted). The phone app also routes the call to it natively.
  async _preferHeadsetMic(client) {
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      const headset = devices.find((d) => d.kind === "audioinput" && HEADSET.test(d.label || ""));
      if (headset && client.selectedMic?.deviceId !== headset.deviceId) {
        await client.updateMic(headset.deviceId);
        this.onStatus("log", `microphone: ${headset.label}`);
      }
    } catch (e) {
      this.onStatus("log", `headset check failed: ${e}`);
    }
  }

  async stopVoice() {
    const c = this.voice;
    this.voice = null;
    this._cleanup?.();
    try { this._routeSub?.remove?.(); } catch {}
    this._routeSub = null;
    globalThis.SaathiNative?.audio?.stop().catch(() => {});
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
