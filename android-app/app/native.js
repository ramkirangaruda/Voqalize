// What only the phone can do, for the driver page running inside the app:
//  - real GPS that keeps running with the screen off, sent to the server once a second
//  - fixes saved on the phone while there is no signal, sent in a batch when it returns
//  - the phone's own text-to-speech (Kannada, Hindi, Tamil, English) as the voice fallback
//  - keeping the screen awake while driving
//  - call audio for voice calls: the phone's call mode (its echo canceller and noise
//    suppressor), a Bluetooth or wired headset when there is one, else the loudspeaker
//  - music in the driver's own music app: play from search, pause / next song as media keys
// The page finds this as window.SaathiNative. In a normal browser it does not exist.
import { Capacitor, CapacitorHttp, registerPlugin } from "@capacitor/core";
import { KeepAwake } from "@capacitor-community/keep-awake";
import { TextToSpeech } from "@capacitor-community/text-to-speech";

const BackgroundGeolocation = registerPlugin("BackgroundGeolocation");
const SaathiAudio = registerPlugin("SaathiAudio"); // android/app/src/main/java/.../SaathiAudioPlugin.java
const SaathiMusic = registerPlugin("SaathiMusic"); // android/app/src/main/java/.../SaathiMusicPlugin.java
const QKEY = "saathi-fixq";
const MAX_QUEUE = 900; // 15 minutes of fixes; older ones are dropped
// The sign-in of this phone (static/base.js), read each time: it can change while the app runs.
const headers = () => ({ "Content-Type": "application/json", ...(globalThis.SaathiAuth?.headers() || {}) });
const signedOut = (status) => status === 401 || status === 403 || status === 429 || status === 503;
const base = () => globalThis.SAATHI_BASE || "";

const state = { running: false, truck: null, last: null, lastFixAt: 0, fixes: 0, sent: 0, failed: 0, queued: 0, permission: "unknown" };
let queue = [];
try {
  queue = JSON.parse(localStorage.getItem(QKEY) || "[]");
} catch {}
state.queued = queue.length;
let watcher = null;
let flushing = false;
let nextTry = 0;

function saveQueue() {
  try {
    localStorage.setItem(QKEY, JSON.stringify(queue.slice(-MAX_QUEUE)));
  } catch {}
  state.queued = queue.length;
}

async function flush() {
  if (flushing || !queue.length || Date.now() < nextTry || !state.truck) return;
  flushing = true;
  try {
    const batch = queue.slice(0, 300);
    const r = await CapacitorHttp.post({ url: `${base()}/api/trucks/${state.truck}/fixes`, headers: headers(), data: batch, connectTimeout: 6000, readTimeout: 15000 });
    if (r.status >= 200 && r.status < 300) {
      queue = queue.slice(batch.length);
      saveQueue();
    } else if (signedOut(r.status)) {
      nextTry = Date.now() + 30000; // keep the fixes until the phone is connected again
    } else if (r.status >= 400 && r.status < 500) {
      queue = []; // the server refuses these (unknown truck, bad data): do not keep retrying
      saveQueue();
    } else {
      nextTry = Date.now() + 5000;
    }
  } catch {
    nextTry = Date.now() + 5000;
  } finally {
    flushing = false;
  }
}

async function sendFix(fix) {
  if (queue.length) {
    queue.push(fix);
    if (queue.length > MAX_QUEUE) queue.shift();
    saveQueue();
    return flush();
  }
  try {
    const r = await CapacitorHttp.post({ url: `${base()}/api/trucks/${state.truck}/fix`, headers: headers(), data: fix, connectTimeout: 4000, readTimeout: 6000 });
    if (r.status >= 200 && r.status < 300) {
      state.sent++;
      state.lastReply = r.data;
      return r.data;
    }
    if (r.status >= 500 || signedOut(r.status)) throw new Error(`server ${r.status}`);
    state.failed++; // refused (4xx): not worth saving
  } catch {
    state.failed++;
    queue.push(fix);
    saveQueue();
  }
}

const SaathiNative = {
  isNative: true,
  state,
  async startGps(truckId) {
    if (watcher || !truckId) return;
    state.truck = truckId;
    state.running = true;
    watcher = await BackgroundGeolocation.addWatcher(
      { backgroundTitle: "Highway Saathi", backgroundMessage: "Navigating your truck. Tap to open.", requestPermissions: true, stale: false, distanceFilter: 0 },
      (loc, err) => {
        if (err) {
          // The driver screen shows a card with an "Allow" button (retryGps) instead of
          // throwing the driver into the phone's settings without a word.
          state.permission = err.code === "NOT_AUTHORIZED" ? "denied" : "error";
          state.running = false;
          return;
        }
        state.permission = "granted";
        state.fixes++;
        state.lastFixAt = Date.now();
        state.last = { lat: loc.latitude, lng: loc.longitude, acc: loc.accuracy, speed: loc.speed, bearing: loc.bearing, mock: !!loc.simulated };
        sendFix({ lat: loc.latitude, lng: loc.longitude, t: loc.time, acc: loc.accuracy, speed: loc.speed ?? undefined, bearing: loc.bearing ?? undefined });
      },
    );
    if (!this._flushTimer) this._flushTimer = setInterval(flush, 4000);
  },
  // The "Allow" button on the driver screen: ask again; if the phone says the app may not ask
  // any more (the driver chose "Don't allow" before), open the app's settings page instead.
  async retryGps(truckId) {
    const denied = state.permission === "denied";
    await this.stopGps().catch(() => {});
    state.permission = "unknown";
    await this.startGps(truckId || state.truck);
    setTimeout(() => {
      if (denied && state.permission === "denied") BackgroundGeolocation.openSettings();
    }, 1500);
  },
  async stopGps() {
    if (watcher) await BackgroundGeolocation.removeWatcher({ id: watcher });
    watcher = null;
    state.running = false;
  },
  async keepAwake(on) {
    try {
      await (on ? KeepAwake.keepAwake() : KeepAwake.allowSleep());
    } catch {}
  },
  // Call audio around a voice call. Each returns {route: bluetooth|wired|speaker|default|off,
  // device, callMode, echoCanceller, noiseSuppressor, gainControl, bluetoothPermission}.
  audio: {
    start: () => SaathiAudio.startCall(),
    refresh: () => SaathiAudio.refresh(),
    stop: () => SaathiAudio.stopCall(),
    status: () => SaathiAudio.status(),
    onRoute: (cb) => SaathiAudio.addListener("route", cb),
  },
  // Music (static/music.js): play({query, package, url}) -> {ok, via}; key({op}) for
  // pause | resume | next_song; apps() -> {apps: ["youtube_music", ...]} installed on this phone.
  music: {
    play: (o) => SaathiMusic.play(o),
    key: (o) => SaathiMusic.key(o),
    apps: () => SaathiMusic.apps(),
  },
  // Speaks with the phone's own voice. Returns false when the phone has no voice for that language.
  async speak(text, lang) {
    const tag = { hi: "hi-IN", ta: "ta-IN", kn: "kn-IN", en: "en-IN" }[lang] || "en-IN";
    try {
      const { supported } = await TextToSpeech.isLanguageSupported({ lang: tag });
      if (!supported) return false;
      await TextToSpeech.stop().catch(() => {});
      await TextToSpeech.speak({ text, lang: tag, rate: 1.0, volume: 1.0 });
      return true;
    } catch {
      return false;
    }
  },
};
// Only inside the app: in a desktop browser the page must see no native layer at all.
if (Capacitor.isNativePlatform()) globalThis.SaathiNative = SaathiNative;
