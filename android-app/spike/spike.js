// Phone test page: can this phone do real GPS (screen off), the microphone, the Voqalize
// voice call in a WebView, and speak Indian languages with its own voice?
import { Capacitor, CapacitorHttp, registerPlugin } from "@capacitor/core";
import { KeepAwake } from "@capacitor-community/keep-awake";
import { TextToSpeech } from "@capacitor-community/text-to-speech";

const BackgroundGeolocation = registerPlugin("BackgroundGeolocation");
const $ = (id) => document.getElementById(id);
const log = [];
const note = (m) => log.push(`${new Date().toISOString().slice(11, 19)} ${m}`);

// ── 1. server ───────────────────────────────────────────────
// The hosted server (docs/DEPLOY.md), unless the start screen saved another address.
const LIVE = "https://highway-saathi.onrender.com";
$("base").value = localStorage.getItem("saathi-base") || LIVE;
const base = () => {
  const v = $("base").value.trim().replace(/\/+$/, "") || LIVE;
  $("base").value = v;
  localStorage.setItem("saathi-base", v);
  globalThis.SAATHI_BASE = v;
  return v;
};
let health = null;
$("check").onclick = async () => {
  const t0 = performance.now();
  try {
    const r = await CapacitorHttp.get({ url: base() + "/healthz" });
    health = r.data;
    const ms = Math.round(performance.now() - t0);
    $("serverOut").textContent = `Reached the server in ${ms} ms. Version ${health.version}, roads: ${health.roads}.`;
    note(`server ok ${ms}ms v${health.version}`);
  } catch (e) {
    $("serverOut").innerHTML = `<span class="bad">Could not reach it:</span> ${e}`;
    note(`server FAIL ${e}`);
  }
};

// ── 2. GPS ──────────────────────────────────────────────────
const g = { n: 0, first: 0, last: 0, maxGap: 0, acc: null, sent: 0, sendErr: 0, lat: null, lng: null, speed: null, bearing: null, mock: false };
let watcher = null;
function renderGps() {
  const age = g.last ? ((Date.now() - g.last) / 1000).toFixed(1) + " s ago" : "—";
  const rate = g.n > 1 ? (g.n / ((g.last - g.first) / 1000)).toFixed(2) + " /s" : "—";
  $("gps").innerHTML = [
    ["Position", g.lat == null ? "—" : `${g.lat.toFixed(5)}, ${g.lng.toFixed(5)}`],
    ["Accuracy", g.acc == null ? "—" : `${Math.round(g.acc)} m`],
    ["Speed", g.speed == null ? "—" : `${(g.speed * 3.6).toFixed(0)} km/h`],
    ["Heading", g.bearing == null ? "—" : `${Math.round(g.bearing)}°`],
    ["Fixes", `${g.n} (${rate})`],
    ["Last fix", age],
    ["Longest gap", `${(g.maxGap / 1000).toFixed(1)} s`],
    ["Sent to server", `${g.sent} ok, ${g.sendErr} failed`],
    ["Mock location", g.mock ? "YES (fake GPS app)" : "no"],
  ].map(([k, v]) => `<b>${k}</b><span>${v}</span>`).join("");
}
$("gpsStart").onclick = async () => {
  if (watcher) return;
  base();
  try { await KeepAwake.keepAwake(); } catch {}
  watcher = await BackgroundGeolocation.addWatcher(
    { backgroundTitle: "Highway Saathi", backgroundMessage: "Tracking your truck for navigation.", requestPermissions: true, stale: false, distanceFilter: 0 },
    async (loc, err) => {
      if (err) {
        note(`gps error ${err.code}`);
        if (err.code === "NOT_AUTHORIZED") BackgroundGeolocation.openSettings();
        return;
      }
      const now = Date.now();
      if (g.last) g.maxGap = Math.max(g.maxGap, now - g.last);
      else g.first = now;
      g.last = now; g.n++;
      Object.assign(g, { lat: loc.latitude, lng: loc.longitude, acc: loc.accuracy, speed: loc.speed, bearing: loc.bearing, mock: !!loc.simulated });
      // Send with the phone's native HTTP so it is not throttled in the background.
      if (globalThis.SAATHI_BASE) {
        CapacitorHttp.post({
          url: globalThis.SAATHI_BASE + "/api/spike/fix",
          headers: { "Content-Type": "application/json", ...(globalThis.SaathiAuth?.headers() || {}) },
          data: { lat: loc.latitude, lng: loc.longitude, acc: loc.accuracy, speed: loc.speed, bearing: loc.bearing, t: loc.time, sent: now },
        }).then(() => g.sent++).catch(() => g.sendErr++);
      }
    },
  );
  note("gps started");
};
$("gpsStop").onclick = async () => {
  if (watcher) await BackgroundGeolocation.removeWatcher({ id: watcher });
  watcher = null;
  try { await KeepAwake.allowSleep(); } catch {}
  note("gps stopped");
};
setInterval(renderGps, 500);
renderGps();

// ── 3. microphone ───────────────────────────────────────────
$("micStart").onclick = async () => {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    const ctx = new AudioContext();
    const an = ctx.createAnalyser();
    ctx.createMediaStreamSource(stream).connect(an);
    const buf = new Uint8Array(an.fftSize);
    let peak = 0;
    const t = setInterval(() => {
      an.getByteTimeDomainData(buf);
      const lvl = Math.max(...buf.map((v) => Math.abs(v - 128))) / 128;
      peak = Math.max(peak, lvl);
      $("meter").firstChild.style.width = Math.round(lvl * 100) + "%";
    }, 80);
    $("micOut").innerHTML = "Speak now for 4 seconds…";
    setTimeout(() => {
      clearInterval(t); stream.getTracks().forEach((x) => x.stop()); ctx.close();
      const ok = peak > 0.05;
      $("micOut").innerHTML = ok ? `<span class="ok">Microphone works</span> (peak ${Math.round(peak * 100)}%).` : `<span class="bad">Heard almost nothing.</span> Check the permission and the input.`;
      note(`mic ${ok ? "ok" : "SILENT"} peak ${Math.round(peak * 100)}%`);
    }, 4000);
  } catch (e) {
    $("micOut").innerHTML = `<span class="bad">Microphone blocked:</span> ${e.name}`;
    note(`mic FAIL ${e.name}`);
  }
};

// ── 4. voice call ───────────────────────────────────────────
let agent = null;
$("voiceStart").onclick = async () => {
  base();
  const { Agent } = await import("/static/agent.js");
  const lang = $("lang").value;
  const t0 = performance.now();
  agent = new Agent({
    role: "driver", truckId: globalThis.SaathiAuth?.truck || health?.trucks?.[0] || "T2", lang,
    onReply: (t) => { $("voiceOut").textContent = `Agent: ${t}`; if (!globalThis.__firstWords) { globalThis.__firstWords = Math.round(performance.now() - t0); note(`voice first words ${globalThis.__firstWords}ms after tap`); } },
    onUser: (t) => note(`heard: ${t}`),
    onAction: () => {},
    onStatus: (s, d) => { if (s !== "log") $("voiceOut").append(Object.assign(document.createElement("div"), { textContent: `${s}${d ? ": " + d : ""}` })); note(`voice ${s} ${d || ""}`); },
  });
  globalThis.__firstWords = 0;
  const ok = await agent.startVoice();
  note(ok ? `voice connected in ${Math.round(performance.now() - t0)}ms` : "voice FAILED to connect");
};
$("voiceStop").onclick = () => agent?.stopVoice();

// ── 5. the phone's own voice ────────────────────────────────
document.querySelectorAll("[data-tts]").forEach((b) => {
  b.onclick = async () => {
    const [lang, text] = b.dataset.tts.split("|");
    try {
      const { supported } = await TextToSpeech.isLanguageSupported({ lang });
      if (!supported) { $("ttsOut").innerHTML = `<span class="bad">No ${lang} voice installed.</span> Install it in Android settings, Text-to-speech.`; note(`tts ${lang} MISSING`); return; }
      await TextToSpeech.speak({ text, lang, rate: 1, volume: 1 });
      $("ttsOut").innerHTML = `<span class="ok">${lang} spoke.</span>`;
      note(`tts ${lang} ok`);
    } catch (e) {
      $("ttsOut").innerHTML = `<span class="bad">${lang} failed:</span> ${e}`;
      note(`tts ${lang} FAIL ${e}`);
    }
  };
});

// ── report ──────────────────────────────────────────────────
$("report").onclick = () => {
  $("reportOut").textContent = [
    `platform ${Capacitor.getPlatform()}`,
    `ua ${navigator.userAgent}`,
    `network ${navigator.connection ? [navigator.connection.type, navigator.connection.effectiveType, navigator.connection.downlink + "Mbps", navigator.connection.rtt + "ms"].join(" ") : "unknown"}`,
    `server ${globalThis.SAATHI_BASE || "(none)"} ${health ? "v" + health.version : ""}`,
    `gps fixes ${g.n}, longest gap ${(g.maxGap / 1000).toFixed(1)}s, acc ${g.acc == null ? "-" : Math.round(g.acc)}m, sent ${g.sent} failed ${g.sendErr}, mock ${g.mock}`,
    ...log,
  ].join("\n");
};
