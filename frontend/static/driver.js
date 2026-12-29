// The driver screen: a navigation app for a truck.
//
//   explore   no trip planned: search bar on top, map around the truck
//   preview   a destination is set: route choices at the bottom (fastest legal route for this
//             truck plus alternatives), the routes on the map, Start
//   nav       driving: the next turn in a big card on top, the map turning with the truck,
//             speed bottom-left, time / distance / arrival at the bottom, spoken turn prompts
//   arrived   the destination card
//
// The server decides the route (truck-legal), the steps, the alerts and the reports; this page
// shows them and moves the truck's arrow smoothly between the 1-second updates.
import { Agent } from "./agent.js?v=8";
import { AlertDelivery, openAlertStream } from "./alerts.js?v=8";
import { blocksTruck, chime, escapeHtml, hazardTitle, HAZARD_ICON, TRUCK_COLORS } from "./map.js?v=8";
import { bearing, hav, NavMap } from "./navmap.js?v=8";
import { arrowSvg, fmtClock, fmtDist, fmtDuration, instruction, prompt, UI } from "./navtext.js?v=8";
import { prefetchRoute } from "./tilecache.js?v=8";
import { GLYPHS, TILES } from "./navstyle.js?v=8";
import { MusicPanel } from "./music.js?v=8";
import { FOOD_T, FoodUI } from "./foodui.js?v=8";

const $ = (id) => document.getElementById(id);
const qs = new URLSearchParams(location.search);
const store = {
  get: (k, d) => {
    try {
      return localStorage.getItem(k) ?? d;
    } catch {
      return d;
    }
  },
  set: (k, v) => {
    try {
      localStorage.setItem(k, v);
    } catch {}
  },
};

// Which trucks exist depends on the road data loaded: Delhi NCR trucks T1-T3, Bengaluru truck T4.
const health = await fetch("/healthz").then((r) => r.json()).catch(() => ({ trucks: ["T1", "T2", "T3"] }));
const TRUCK_INFO = {
  T1: "T1 · Gurpreet (4.2 m, 31 t)",
  T2: "T2 · Ramesh (3.4 m, 16 t)",
  T3: "T3 · Murugan (3.6 m, 19 t)",
  T4: "T4 · Manjunath, Bengaluru (3.8 m, 21 t)",
};
// A driver's phone is connected to one truck (static/base.js); the owner can open any.
const myTruck = globalThis.SaathiAuth?.truck;
const trucksList = myTruck ? [myTruck] : health.trucks || ["T1", "T2", "T3"];
const truckId = trucksList.includes(qs.get("truck")) ? qs.get("truck") : trucksList.includes("T2") ? "T2" : trucksList[0];
const DEFAULT_LANG = { T1: "hi", T2: "hi", T3: "ta", T4: "kn" };
const LANGS = ["hi", "en", "ta", "kn"];
let lang = LANGS.includes(qs.get("lang")) ? qs.get("lang") : DEFAULT_LANG[truckId] || "en";
const t = () => UI[lang] || UI.en;

$("truck").innerHTML = trucksList.map((x) => `<option value="${x}">${TRUCK_INFO[x] || x}</option>`).join("");
$("truck").value = truckId;
$("lang").value = lang;
$("truck").onchange = (e) => (location.search = `?truck=${e.target.value}`);
$("lang").onchange = (e) => (location.search = `?truck=${truckId}&lang=${e.target.value}`);
for (const id of ["truckBadge", "tcTruck"]) {
  $(id).textContent = truckId;
  $(id).style.background = TRUCK_COLORS[truckId] || "#e76624";
}

const CHIPS = {
  en: ["Start trip", "What's ahead?", "How far?", "What has been reported on my route?", "Find another route", "Help"],
  hi: ["सफ़र शुरू करो", "आगे क्या है?", "कितना दूर है?", "मेरे रास्ते पर क्या रिपोर्ट हुआ है?", "दूसरा रास्ता बताओ", "मदद"],
  ta: ["பயணம் தொடங்கு", "முன்னால் என்ன?", "எவ்வளவு தூரம்?", "என் வழியில் என்ன புகார்கள்?", "வேறு வழி", "உதவி"],
  kn: ["ಪ್ರಯಾಣ ಪ್ರಾರಂಭಿಸು", "ಮುಂದೆ ಏನಿದೆ?", "ಎಷ್ಟು ದೂರ?", "ನನ್ನ ದಾರಿಯಲ್ಲಿ ಏನು ವರದಿಯಾಗಿದೆ?", "ಬೇರೆ ದಾರಿ ತೋರಿಸು", "ಸಹಾಯ"],
};

// Quick-report buttons: each says the same thing a driver would say out loud.
const REPORTS = [
  ["low_clearance", { en: "Low bridge", hi: "नीचा पुल", ta: "தாழ்வான பாலம்", kn: "ಕಡಿಮೆ ಸೇತುವೆ" }, { en: "low bridge here", hi: "यहाँ पुल है", ta: "இங்கே பாலம்", kn: "ಇಲ್ಲಿ ಸೇತುವೆ ಇದೆ" }],
  ["weight_limit", { en: "Weight limit", hi: "वज़न सीमा", ta: "எடை வரம்பு", kn: "ತೂಕ ಮಿತಿ" }, { en: "weight limit here", hi: "यहाँ वज़न सीमा है", ta: "இங்கே எடை வரம்பு", kn: "ಇಲ್ಲಿ ತೂಕ ಮಿತಿ ಇದೆ" }],
  ["police_check", { en: "Police", hi: "पुलिस", ta: "போலீஸ்", kn: "ಪೊಲೀಸ್" }, { en: "police check here", hi: "यहाँ पुलिस चेकिंग है", ta: "இங்கே போலீஸ் சோதனை", kn: "ಇಲ್ಲಿ ಪೊಲೀಸ್ ತಪಾಸಣೆ ಇದೆ" }],
  ["accident", { en: "Accident", hi: "एक्सीडेंट", ta: "விபத்து", kn: "ಅಪಘಾತ" }, { en: "accident here", hi: "यहाँ एक्सीडेंट है", ta: "இங்கே விபத்து", kn: "ಇಲ್ಲಿ ಅಪಘಾತ ಆಗಿದೆ" }],
  ["pothole", { en: "Potholes", hi: "गड्ढे", ta: "பள்ளம்", kn: "ಗುಂಡಿಗಳು" }, { en: "potholes here", hi: "यहाँ गड्ढे हैं", ta: "இங்கே பள்ளம்", kn: "ಇಲ್ಲಿ ಗುಂಡಿಗಳಿವೆ" }],
  ["road_closed", { en: "Road closed", hi: "रास्ता बंद", ta: "சாலை மூடல்", kn: "ರಸ್ತೆ ಬಂದ್" }, { en: "road closed here", hi: "यहाँ रास्ता बंद है", ta: "இங்கே சாலை மூடல்", kn: "ಇಲ್ಲಿ ರಸ್ತೆ ಮುಚ್ಚಿದೆ" }],
  ["construction", { en: "Roadwork", hi: "निर्माण", ta: "கட்டுமானம்", kn: "ಕಾಮಗಾರಿ" }, { en: "construction here", hi: "यहाँ निर्माण कार्य है", ta: "இங்கே கட்டுமான பணி", kn: "ಇಲ್ಲಿ ನಿರ್ಮಾಣ ಕಾರ್ಯ ನಡೆಯುತ್ತಿದೆ" }],
  ["waterlogging", { en: "Water", hi: "जलभराव", ta: "தண்ணீர்", kn: "ನೀರು" }, { en: "waterlogging here", hi: "यहाँ जलभराव है", ta: "இங்கே தண்ணீர் தேக்கம்", kn: "ಇಲ್ಲಿ ನೀರು ನಿಂತಿದೆ" }],
];
const LIMITS = ["low_clearance", "weight_limit", "axle_limit"];

// ── settings ──────────────────────────────────────────────────────────────
let themePref = store.get("saathi-theme", "auto");
let voiceGuide = store.get("saathi-voice-guide", "1") === "1";
let tilt = store.get("saathi-tilt", "1") === "1";
let headingUp = store.get("saathi-heading-up", "1") === "1";
const themeNow = () => (themePref === "auto" ? (isNight() ? "night" : "day") : themePref);
function isNight() {
  const h = new Date().getHours();
  return h < 6 || h >= 19;
}
$("theme").value = themePref;
$("voiceGuide").checked = voiceGuide;
$("tilt").checked = tilt;

// ── map ───────────────────────────────────────────────────────────────────
let mode = "loading";
let cam = "overview"; // overview | follow | free
const nav = new NavMap("map", {
  theme: themeNow(),
  center: [77.1, 28.7],
  zoom: 10,
  onAltClick: (i) => chooseOption(i),
  onUserMove: () => {
    if (mode === "nav" || mode === "preview") setCam("free");
  },
});
applyTheme();
window.__nav = nav; // for tests and debugging
// What the photo-check panel (idcheck.js) needs from this screen.
window.SaathiDriver = { truckId, lang: () => lang, speak: (text) => speak(text) };
// Food stops along the route: pins, the food sheet, the meal pick (foodui.js).
const food = new FoodUI({ nav, truckId, lang: () => lang, onToast: (msg) => banner("info", msg, "") });
window.__food = food;

function applyTheme() {
  const th = themeNow();
  document.body.classList.toggle("night", th === "night");
  document.querySelector('meta[name="theme-color"]').content = th === "night" ? "#202631" : "#ffffff";
  nav.setTheme(th);
}
setInterval(() => themePref === "auto" && applyTheme(), 60000);

function setCam(c) {
  cam = c;
  $("recentre").hidden = !(c === "free" && (mode === "nav" || mode === "preview"));
}

// Space taken by the cards, so the map keeps the route clear of them.
function chrome() {
  const top = [$("turn"), $("tripcard"), $("searchbar")].map((e) => e.getBoundingClientRect()).find((r) => r.height > 0);
  const sheet = $("sheet").getBoundingClientRect();
  const topH = top ? top.bottom : 60;
  document.documentElement.style.setProperty("--top-h", `${Math.round(topH)}px`);
  const desktop = innerWidth >= 800;
  const sheetH = desktop ? 0 : Math.max(0, innerHeight - sheet.top);
  document.documentElement.style.setProperty("--sheet-h", `${Math.round(sheetH)}px`);
  return { top: topH, bottom: sheetH, left: desktop ? 450 : 0 };
}
new ResizeObserver(chrome).observe($("sheet"));
addEventListener("resize", chrome);

function overview(duration = 800) {
  const c = chrome();
  const pts = [...(me?.route?.points || [])];
  for (const o of options) if (o.points) pts.push(...o.points);
  if (!pts.length && me) pts.push([me.lat, me.lng]);
  nav.fit(pts, { top: c.top + 50, bottom: c.bottom + 40, left: c.left + 50, right: 90 }, duration);
}

// ── shared state from the server ──────────────────────────────────────────
let me = null;
let lastStatus = null;
let routeKey = "";
let steps = [];
let options = [];
let selected = 0;
let optionsFor = "";
let simFactor = 20;
let lastAlert = null;

// Smooth movement: where the truck is shown, between the server's 1-second updates.
const motion = { km: 0, shownKm: 0, at: 0, v: 0, lat: null, lng: null, heading: 0, shownHeading: 0, speedKmh: 0, viewZoom: 16 };

function modeFor(v) {
  if (!v) return "loading";
  if (["driving", "paused", "held"].includes(v.status)) return "nav";
  if (v.status === "arrived") return "arrived";
  return v.route ? "preview" : "explore";
}

function setMode(m) {
  if (m === mode) return;
  const was = mode;
  mode = m;
  document.body.classList.remove("mode-loading", "mode-explore", "mode-preview", "mode-nav", "mode-arrived");
  document.body.classList.add(`mode-${m}`);
  $("nvPanel").classList.remove("open");
  requestAnimationFrame(() => {
    chrome();
    if (m === "nav") {
      setCam("follow");
      motion.shownKm = me?.km ?? 0;
      if (was === "preview" || was === "loading") announceStart();
    } else if (m === "preview" || m === "arrived" || m === "explore") {
      setCam("overview");
      overview(was === "loading" ? 0 : 800);
    }
  });
}

function renderMe(v) {
  const prevKm = motion.km;
  me = v;
  const m = modeFor(v);
  // Route
  const key = v.route ? `${v.route.points.length}:${v.route.points[0]}:${v.route.km}` : "";
  if (key !== routeKey) {
    const first = !routeKey;
    routeKey = key;
    nav.setRoute(v.route?.points || null, v.destination, v.status === "idle" ? v.origin : null);
    steps = v.route?.steps || [];
    spoken.clear();
    motion.km = motion.shownKm = v.km || 0;
    if (!first && m === "nav" && lastStatus && lastStatus !== "idle") {
      // A new route while driving: rerouted around something.
      speak(lang === "en" ? "Rerouting." : t().newRoute);
    }
    if (m === "nav") saveRouteOffline();
    if (m === "preview" || m === "arrived") requestAnimationFrame(() => cam === "overview" && overview());
  } else {
    nav.setRoute(v.route?.points || null, v.destination, v.status === "idle" ? v.origin : null);
  }
  // Movement along the route, for the smooth arrow.
  const now = performance.now();
  if (v.route) {
    const dk = (v.km || 0) - prevKm;
    const dt = (now - motion.at) / 1000;
    if (motion.at && dt > 0.2 && dt < 5 && dk >= 0 && dk < 2) motion.v = motion.v * 0.4 + (dk / dt) * 0.6;
    if (v.status !== "driving") motion.v = 0;
    motion.km = v.km || 0;
    motion.at = now;
  }
  if (v.gps?.source === "gps" && v.gps.speed_kmh != null) motion.speedKmh = v.gps.speed_kmh;
  else motion.speedKmh = v.status === "driving" ? (motion.v * 3600) / Math.max(1, simFactor) : 0;
  setMode(m);
  lastStatus = v.status;
  renderTop(v);
  renderSheet(v);
  renderGps(v.gps);
  if (m === "preview") loadOptions(signsState === "checking" && v.signs_state !== "checking");
  signsState = v.signs_state;
  if (v.route) food.refresh(routeKey);
}
let signsState = null;

// ── top: search bar / trip card ───────────────────────────────────────────
function destName(v) {
  return v?.destination?.name || "…";
}
function renderTop(v) {
  $("searchText").textContent = mode === "arrived" ? t().whereTo : t().search;
  $("fromName").textContent = v.origin?.name && v.origin.name !== "Current location" ? v.origin.name : t().yourLocation;
  $("toName").textContent = destName(v);
}

// ── the next turn ─────────────────────────────────────────────────────────
function nextStepIndex(km) {
  for (let i = 0; i < steps.length; i++) if (steps[i].km > km + 0.005 && steps[i].type !== "depart") return i;
  return steps.length - 1;
}

let lastTurnHtml = "";
function renderTurn() {
  if (mode !== "nav" || !me) return;
  const card = $("turn");
  const km = motion.shownKm;
  card.className = "turn";
  if (me.status === "held") {
    card.classList.add("stop");
    setTurn(`<svg viewBox="0 0 48 48" width="56" height="56"><path d="M16 6h16l10 10v16L32 42H16L6 32V16Z" fill="none" stroke="currentColor" stroke-width="4"/><path d="M16 24h16" stroke="currentColor" stroke-width="5" stroke-linecap="round"/></svg>`, t().held, t().heldSub, null);
    return;
  }
  const first = (me.ahead || [])[0];
  if (first && first.blocks && first.km < 3) {
    card.classList.add("stop");
    setTurn(`<span style="font-size:44px">${HAZARD_ICON[first.kind] || "⛔"}</span>`, fmtDist(first.km, lang), `${hazardTitle(first)} · ${t().cantPass}`, null);
    return;
  }
  if (me.status === "paused") card.classList.add("paused");
  const i = nextStepIndex(km);
  const s = steps[i];
  if (!s) {
    setTurn(arrowSvg({ type: "continue", mod: "straight" }), fmtDist(Math.max(0, (me.remaining_km ?? 0)), lang), me.road || "", null);
    return;
  }
  const d = Math.max(0, s.km - km);
  // A long straight stretch: say which road we are on and how far it goes.
  const road = s.type === "arrive" ? destName(me) : s.road || instruction(s, lang, destName(me));
  const sub = s.type === "arrive" ? instruction(s, lang) : s.road ? instruction({ ...s, road: "" }, lang) : "";
  const after = steps[i + 1];
  const then = after && after.km - s.km < 0.6 && d < 2 ? after : null;
  setTurn(arrowSvg(s, 56), fmtDist(d, lang), road, then, sub);
}

function setTurn(arrow, dist, road, then, sub = "") {
  const html = arrow + "|" + road + "|" + sub;
  if (html !== lastTurnHtml) {
    lastTurnHtml = html;
    $("turnArrow").innerHTML = arrow;
    $("turnRoad").textContent = sub && road !== sub ? `${road}` : road;
    $("turnRoad").title = sub;
  }
  $("turnDist").textContent = dist;
  const th = $("turnThen");
  th.hidden = !then;
  if (then) {
    $("thenLabel").textContent = t().then;
    $("thenArrow").innerHTML = arrowSvg(then, 22);
  }
}

// ── spoken turn prompts ───────────────────────────────────────────────────
const spoken = new Set();
const said = (window.__said = []); // what the turn prompts said, for tests
function speak(text) {
  if (!voiceGuide || !text) return;
  said.push(text);
  if (agent.inCall) return; // the voice call has the speaker; Saathi will not talk over itself
  agent._speakLocal(text, lang);
}
function announceStart() {
  const s0 = steps[0];
  if (!s0) return;
  const i = nextStepIndex(me?.km || 0);
  const first = instruction(s0, lang, destName(me));
  const next = steps[i] && steps[i].type !== "arrive" ? prompt(steps[i], steps[i].km - (me?.km || 0), lang, destName(me)) : "";
  speak(next ? `${first}. ${next}` : first);
  spoken.add(`${i}:far`);
}
function guide() {
  if (mode !== "nav" || me?.status !== "driving") return;
  const km = motion.shownKm;
  const i = nextStepIndex(km);
  const s = steps[i];
  if (!s) return;
  const d = s.km - km;
  const fast = motion.speedKmh > 55;
  const far = fast ? 1.2 : 0.45;
  const near = Math.max(0.06, Math.min(0.25, (motion.speedKmh / 3.6) * 7 / 1000)); // about 7 seconds ahead
  if (d <= far && d > far * 0.55 && !spoken.has(`${i}:far`) && s.type !== "arrive") {
    spoken.add(`${i}:far`);
    speak(prompt(s, d, lang, destName(me)));
  } else if (d <= near && !spoken.has(`${i}:near`)) {
    spoken.add(`${i}:near`);
    spoken.add(`${i}:far`);
    const after = steps[i + 1];
    let text = prompt(s, 0, lang, destName(me));
    if (after && after.km - s.km < 0.3 && after.type !== "arrive") text += `. ${t().then} ${instruction(after, lang).replace(/^./, (c) => (lang === "en" ? c.toLowerCase() : c))}`;
    speak(text);
  }
}

// ── bottom sheet ──────────────────────────────────────────────────────────
function renderSheet(v) {
  const L = t();
  if (mode === "preview") {
    const o = options[selected];
    const min = o ? o.minutes : v.eta_min ?? Math.round((v.route?.hours || 0) * 60);
    const km = o ? o.km : v.route?.km;
    $("pv").classList.toggle("multi", options.length > 1);
    $("pvTime").textContent = fmtDuration(min, lang);
    $("pvKm").textContent = km != null ? `(${fmtDist(km, lang)})` : "";
    const via = (o?.main_roads || v.route?.main_roads || []).slice(0, 2).join(", ");
    $("pvSub").textContent = options.length > 1 ? "" : `${L.fastest}${via ? ` · ${L.via(via)}` : ""}`;
    $("startText").textContent = L.start;
    $("stepsText").textContent = L.steps;
    const z = (v.route && v.route.zones) || [];
    const nSigns = o ? o.unverified || 0 : (v.signs_ahead || []).length;
    $("pvMeta").innerHTML = [
      `🚚 ${escapeHtml(`${v.id} · ${v.height_m} m · ${v.gvw_t} t`)}`,
      ...z.map((x) => `🕙 ${escapeHtml(L.zone(x.km, x.name, x.window))}${x.verified ? "" : ` · ${escapeHtml(L.sample)}`}`),
      v.signs_state === "checking" ? `📷 ${escapeHtml(L.sign.checking)}` : v.signs_state === "paused" ? `📷 ${escapeHtml(L.sign.paused)}` : "",
      nSigns && options.length < 2 ? `<span class="utag">${escapeHtml(L.sign.tag)}</span> ${escapeHtml(L.sign.count(nSigns))}` : "",
      food.metaLine(o ? o.food?.meal : v.food_next),
    ].filter(Boolean).join("<br>");
  } else if (mode === "nav") {
    const eta = v.eta_min ?? 0;
    $("nvMin").textContent = v.status === "paused" ? L.paused : fmtDuration(eta, lang);
    $("nvKm").textContent = fmtDist(v.remaining_km ?? 0, lang);
    $("nvClock").textContent = fmtClock(eta);
    const via = (v.route?.main_roads || []).join(" → ");
    $("nvRoute").textContent = `${v.id} · ${v.height_m} m · ${v.gvw_t} t${via ? ` · ${via}` : ""}`;
    $("aheadTitle").textContent = L.ahead;
    $("nvStepsText").textContent = L.steps;
    $("reportText").textContent = L.report;
    $("endText").textContent = L.end;
    $("foodText").textContent = (FOOD_T[lang] || FOOD_T.en).title;
    $("pauseText").textContent = v.status === "paused" ? L.resume : L.pause;
    $("pauseIcon").innerHTML = v.status === "paused" ? '<path d="M7 4v16l13-8Z" fill="currentColor" stroke="none"/>' : '<path d="M8 5v14M16 5v14"/>';
    const z = (v.route && v.route.zones) || [];
    $("zonenote").innerHTML = z.map((x) => `🕙 ${escapeHtml(L.zone(x.km, x.name, x.window))}${x.verified ? "" : ` · ${escapeHtml(L.sample)}`}`).join("<br>");
    renderAhead(v);
    renderHazCard(v);
  } else if (mode === "arrived") {
    $("arTitle").textContent = L.arrived;
    $("arName").textContent = destName(v);
    $("arDone").textContent = L.done;
  }
  if (mode !== "nav") $("hazcard").hidden = true;
  document.body.classList.toggle("has-haz", !$("hazcard").hidden);
}

function hzSource(a) {
  const by = t().hzBy;
  if (a.from_sign) return t().sign.confirmed;
  return a.source === "driver" ? (a.confirms > 1 ? by.confirmed(a.confirms) : by.driver) : a.source === "osm" ? by.osm : by.sample;
}

// ── unverified street-photo signs ─────────────────────────────────────────
function signTitle(a) {
  const S = t().sign;
  return S.title(S.kinds[a.kind] || a.kind);
}
function signButtons(a) {
  const S = t().sign;
  return `<button class="mini" data-sign="${escapeHtml(a.id)}" data-ok="1">${escapeHtml(S.there)}</button><button class="mini" data-sign="${escapeHtml(a.id)}" data-ok="0">${escapeHtml(S.none)}</button>`;
}
function signItem(a) {
  const S = t().sign;
  const photo = a.photo ? ` · <a href="${escapeHtml(a.photo)}" target="_blank" rel="noopener">📷 ${escapeHtml(S.photo)}</a>` : "";
  const ask = a.km < 4 && !decidedHere.has(a.id) ? `<span class="signrow">${signButtons(a)}</span>` : "";
  return `<div class="item unverified"><span class="ic">${HAZARD_ICON[a.kind] || "⚠️"}<span class="q">?</span></span><span class="nm"><span class="utag">${escapeHtml(S.tag)}</span> ${escapeHtml(signTitle(a))}<small>${escapeHtml(S.from)}${photo}</small></span>${ask}<span class="km">${escapeHtml(fmtDist(a.km, lang))}</span></div>`;
}
const decidedHere = new Set();
document.addEventListener("sign-decided", (e) => {
  decidedHere.add(e.detail.id);
  setTimeout(poll, 300);
});

function renderAhead(v) {
  const list = (v.ahead || []).slice(0, 3);
  const signs = (v.signs_ahead || []).filter((a) => a.km <= 10 && !decidedHere.has(a.id)).slice(0, 2);
  const meal = food.aheadItem(v.food_next);
  if (!list.length) {
    $("ahead").innerHTML = (signs.length ? signs.map(signItem).join("") : `<div class="none">${escapeHtml(t().nothingAhead)}</div>`) + meal;
    return;
  }
  $("ahead").innerHTML = list
    .map((a) => {
      const vote = (a.source === "driver" || a.source === "osm") && a.km < 4 ? `<button class="mini" data-vote="${escapeHtml(a.id)}" data-still="1">${escapeHtml(t().stillThere)}</button><button class="mini" data-vote="${escapeHtml(a.id)}" data-still="0">${escapeHtml(t().gone)}</button>` : "";
      const fit = a.blocks ? ` · ${t().cantPass}` : LIMITS.includes(a.kind) && a.value != null ? ` · ${t().truckFits}` : "";
      return `<div class="item ${a.blocks ? "block" : ""}"><span class="ic">${HAZARD_ICON[a.kind] || "⚠️"}</span><span class="nm">${escapeHtml(hazardTitle(a))}<small>${escapeHtml(hzSource(a) + fit)}</small></span>${vote}<span class="km">${escapeHtml(fmtDist(a.km, lang))}</span></div>`;
    })
    .join("") + signs.map(signItem).join("") + meal;
}

const votedHere = new Set();
function renderHazCard(v) {
  const a = (v.ahead || []).find((x) => x.km <= 2.0);
  const card = $("hazcard");
  const sg = (v.signs_ahead || []).find((x) => x.km <= 1.5 && !decidedHere.has(x.id));
  if (!a && sg && v.status !== "held") {
    // Nothing known close by, but a street photo shows a sign: ask the driver to look for it.
    const S = t().sign;
    const html = `<span class="ic">${HAZARD_ICON[sg.kind] || "⚠️"}<span class="q">?</span></span><div class="t"><b><span class="utag">${escapeHtml(S.tag)}</span> ${escapeHtml(signTitle(sg))} · ${escapeHtml(fmtDist(sg.km, lang))}</b><small>${escapeHtml(S.from)}</small></div><div class="votes">${signButtons(sg)}</div>`;
    if (card.dataset.html !== html) {
      card.dataset.html = html;
      card.innerHTML = html;
    }
    card.className = "hazcard unverified";
    card.hidden = false;
    return;
  }
  if (!a || v.status === "held") {
    card.hidden = true;
    return;
  }
  const fit = a.blocks ? t().cantPass : LIMITS.includes(a.kind) && a.value != null ? t().truckFits : hzSource(a);
  const canVote = (a.source === "driver" || a.source === "osm") && a.km < 1.0 && !votedHere.has(a.id);
  const html = `<span class="ic">${HAZARD_ICON[a.kind] || "⚠️"}</span><div class="t"><b>${escapeHtml(hazardTitle(a))} · ${escapeHtml(fmtDist(a.km, lang))}</b><small>${escapeHtml(fit)}</small></div>${canVote ? `<div class="votes"><button class="mini" data-vote="${escapeHtml(a.id)}" data-still="1">${escapeHtml(t().stillThere)}</button><button class="mini" data-vote="${escapeHtml(a.id)}" data-still="0">${escapeHtml(t().gone)}</button></div>` : ""}`;
  if (card.dataset.html !== html) {
    card.dataset.html = html;
    card.innerHTML = html;
  }
  card.className = `hazcard${a.blocks ? " block" : ""}`;
  card.hidden = false;
}

async function vote(b) {
  b.textContent = t().thanks;
  b.disabled = true;
  votedHere.add(b.dataset.vote);
  try {
    await fetch(`/api/reports/${encodeURIComponent(b.dataset.vote)}/vote`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ truck_id: truckId, still_there: b.dataset.still === "1" }) });
  } catch {}
}
for (const id of ["ahead", "hazcard"]) {
  $(id).addEventListener("click", (e) => {
    const b = e.target.closest("[data-vote]");
    if (b) vote(b);
  });
}

// ── route options (before starting) ───────────────────────────────────────
let optionsBusy = false;
async function loadOptions(force = false) {
  if (optionsBusy || !me?.route) return;
  if (!force && optionsFor === routeKey) return;
  optionsBusy = true;
  const want = routeKey;
  try {
    const r = await (await fetch(`/api/trucks/${truckId}/routes`)).json();
    if (want !== routeKey && !force) return;
    options = r.options || [];
    selected = r.selected || 0;
    optionsFor = routeKey;
    renderOptions();
    if (cam === "overview" && mode === "preview") requestAnimationFrame(() => requestAnimationFrame(() => overview())); // after the sheet has grown
  } catch {
    /* offline: the single route still shows */
  } finally {
    optionsBusy = false;
  }
}

function optionLabel(o, i) {
  const L = t();
  if (i === 0) return L.fastest;
  const fastestRoads = options[0]?.main_roads || [];
  const avoided = fastestRoads.find((r) => !o.main_roads.includes(r));
  return avoided ? L.avoids(avoided) : L.via(o.main_roads.slice(0, 2).join(", "));
}

function renderOptions() {
  const L = t();
  const box = $("options");
  if (options.length < 2) {
    box.innerHTML = "";
    nav.setAlternatives([]);
    renderSheet(me);
    return;
  }
  box.innerHTML = options
    .map((o, i) => {
      const reports = Object.values(o.reports || {}).reduce((a, b) => a + b, 0);
      const tags = [
        `<span class="tag good">✓ ${escapeHtml(L.fits)}</span>`,
        o.toll_km > 0 ? `<span class="tag">${escapeHtml(L.toll(o.toll_km))}</span>` : "",
        reports ? `<span class="tag warn">${escapeHtml(L.reportsOn(reports))}</span>` : "",
        o.unverified ? `<span class="tag unverified">? ${escapeHtml(L.sign.count(o.unverified))}</span>` : "",
        food.optionTags(o, options),
      ].join("");
      const more = o.minutes - options[0].minutes; // from the rounded times shown, so "1 hr 21 min" never says "1 min slower"
      const extra = more > 0 ? L.slower(more) : i ? L.same : "";
      return `<button class="opt ${i === selected ? "sel" : ""}" data-opt="${i}"><span class="ot">${escapeHtml(fmtDuration(o.minutes, lang))}</span><span class="ok">${escapeHtml(fmtDist(o.km, lang))}</span><span class="ov">${escapeHtml(optionLabel(o, i))}${extra ? ` · ${escapeHtml(extra)}` : ""}</span><span class="tags">${tags}</span></button>`;
    })
    .join("");
  nav.setAlternatives(
    options.map((o, i) => ({ index: i, points: o.points, label: fmtDuration(o.minutes, lang) })).filter((a) => a.index !== selected),
    fmtDuration(options[selected].minutes, lang),
  );
  renderSheet(me);
}
$("options").addEventListener("click", (e) => {
  const b = e.target.closest("[data-opt]");
  if (b) chooseOption(+b.dataset.opt);
});

async function chooseOption(i) {
  if (mode !== "preview" || i === selected || !options[i]) return;
  selected = i;
  renderOptions();
  try {
    const r = await fetch(`/api/trucks/${truckId}/route`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ index: i }) });
    if (r.ok) {
      const out = await r.json();
      options = out.options;
      selected = out.selected;
    } else {
      await loadOptions(true);
    }
  } catch {}
  await poll();
  optionsFor = routeKey; // the same set of options, another one chosen
  renderOptions();
}

// ── steps list ────────────────────────────────────────────────────────────
function openSteps() {
  closeAll();
  const km = mode === "nav" ? motion.shownKm : 0;
  const next = nextStepIndex(km);
  $("stepsTitle").textContent = t().steps;
  $("stepList").innerHTML = steps
    .map((s, i) => {
      const len = i + 1 < steps.length ? steps[i + 1].km - s.km : 0;
      const cls = i < next && mode === "nav" && s.type !== "depart" ? "past" : i === next ? "next" : "";
      return `<div class="step ${cls}"><span class="sa">${arrowSvg(s, 32)}</span><span class="st">${escapeHtml(instruction(s, lang, destName(me)))}</span><span class="sd">${len > 0.01 ? escapeHtml(fmtDist(len, lang)) : ""}</span></div>`;
    })
    .join("");
  $("stepsSheet").classList.add("show");
  const cur = $("stepList").querySelector(".next");
  if (cur) cur.scrollIntoView({ block: "center" });
}
$("stepsBtn").onclick = openSteps;
$("nvSteps").onclick = openSteps;

// ── GPS (Android app) ─────────────────────────────────────────────────────
function renderGps(g) {
  const native = window.SaathiNative?.state;
  document.body.classList.toggle("real-gps", !!g && g.source === "gps");
  const card = $("gpsCard");
  const chip = $("netChip");
  const L = t();
  if (native && (native.permission === "denied" || native.permission === "error")) {
    card.hidden = false;
    $("gpsCardTitle").textContent = L.gps.off;
    $("gpsCardBody").textContent = native.permission === "denied" ? L.gpsAsk : L.gpsFailed;
    $("gpsCardBtn").textContent = native.permission === "denied" ? L.allow : L.retry;
  } else card.hidden = true;
  let note = "";
  if (!navigator.onLine) note = L.offline;
  else if (g && g.source === "gps" && ["waiting", "stale", "off_route", "off_network"].includes(g.status)) note = L.gps[g.status] + (native?.queued ? ` · ${native.queued}` : "");
  else if (native && !native.running) note = L.gps.waiting;
  chip.hidden = !note;
  chip.textContent = note;
}
$("gpsCardBtn").onclick = () => window.SaathiNative?.retryGps?.(truckId);
addEventListener("online", () => (renderGps(me?.gps), poll()));
addEventListener("offline", () => renderGps(me?.gps));

// ── banner, caption, log ──────────────────────────────────────────────────
function banner(level, title, body) {
  const b = $("banner");
  b.className = `show ${level}`;
  b.querySelector(".icon").textContent = level === "danger" ? "⛔" : level === "warn" ? "⚠️" : "ℹ️";
  $("bannerTitle").textContent = title;
  $("bannerBody").textContent = body || "";
  clearTimeout(banner.t);
  banner.t = setTimeout(() => (b.className = ""), level === "danger" ? 15000 : 8000);
}

let capTimer;
function caption(text) {
  $("captionText").textContent = text;
  $("caption").classList.add("show");
  clearTimeout(capTimer);
  capTimer = setTimeout(() => $("caption").classList.remove("show"), Math.min(20000, 5000 + text.length * 90));
}

function addMsg(text, who) {
  const d = document.createElement("div");
  d.className = `msg ${who}`;
  d.textContent = text;
  $("log").appendChild(d);
  $("log").scrollTop = $("log").scrollHeight;
}

function renderChips() {
  const c = $("chips");
  c.innerHTML = "";
  const chips = [...CHIPS[lang]];
  chips.splice(4, 0, (FOOD_T[lang] || FOOD_T.en).chip);
  for (const text of chips) {
    const b = document.createElement("button");
    b.className = "chip";
    b.textContent = text;
    b.onclick = () => {
      closeAll();
      agent.send(text);
    };
    c.appendChild(b);
  }
  const g = $("reportGrid");
  g.innerHTML = "";
  for (const [kind, label, say] of REPORTS) {
    const b = document.createElement("button");
    b.innerHTML = `<span>${HAZARD_ICON[kind]}</span>${escapeHtml(label[lang] || label.en)}`;
    b.onclick = () => {
      closeAll();
      agent.send(say[lang]);
    };
    g.appendChild(b);
  }
  const L = t();
  $("reportTitle").textContent = L.reportTitle;
  $("reportHint").textContent = L.reportHint;
  $("recentreText").textContent = L.recentre;
  $("speedUnit").textContent = L.kmh;
  $("destInput").placeholder = L.searchPlace;
  $("endTitle").textContent = L.endTrip;
  $("endYes").textContent = L.endYes;
  $("endNo").textContent = L.endNo;
  $("confirmYes").textContent = L.yes;
  $("confirmNo").textContent = L.no;
  $("confirmSub").textContent = L.confirmSave;
  $("themeLabel").textContent = L.theme;
  $("voiceLabel").textContent = L.sound;
  for (const o of $("theme").options) o.textContent = L.themes[o.value];
  renderSound();
}

function closeAll() {
  for (const id of ["drawer", "reportSheet", "stepsSheet", "endSheet", "musicSheet", "scrim"]) $(id).classList.remove("show");
  if (food.open_) food.close();
  $("search").hidden = true;
}
document.querySelectorAll("[data-close]").forEach((b) => (b.onclick = closeAll));
for (const id of ["reportSheet", "stepsSheet", "endSheet", "foodSheet"]) $(id).addEventListener("click", (e) => e.target === $(id) && closeAll());
$("foodSheet").addEventListener("click", (e) => food.onClick(e));
const openFood = () => (closeAll(), food.open());
$("foodFab").onclick = openFood;
$("foodBtn").onclick = openFood;
$("ahead").addEventListener("click", (e) => e.target.closest("[data-food-open]") && openFood());
$("scrim").onclick = closeAll;
const openMenu = () => {
  closeAll();
  $("drawer").classList.add("show");
  $("scrim").classList.add("show");
};
$("menuBtn").onclick = openMenu;
$("tcMenu").onclick = openMenu;
$("reportBtn").onclick = () => (closeAll(), $("reportSheet").classList.add("show"));
$("reportFab").onclick = () => (closeAll(), $("reportSheet").classList.add("show"));
// Music (static/music.js): opens picks in the driver's own music app.
const musicPanel = new MusicPanel({ truckId, lang: () => lang, isMoving: () => me?.status === "driving", banner });
$("musicFab").onclick = () => (closeAll(), musicPanel.open());

// ── right-hand buttons ────────────────────────────────────────────────────
function renderSound() {
  $("soundIcon").innerHTML = voiceGuide
    ? '<path d="M4 9v6h4l5 4V5L8 9H4Z" fill="currentColor" stroke="none"/><path d="M16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11"/>'
    : '<path d="M4 9v6h4l5 4V5L8 9H4Z" fill="currentColor" stroke="none"/><path d="m16 9 5 6m0-6-5 6"/>';
  $("soundBtn").classList.toggle("off", !voiceGuide);
  $("soundBtn").title = voiceGuide ? t().sound : t().muted;
  $("voiceGuide").checked = voiceGuide;
}
$("soundBtn").onclick = () => {
  voiceGuide = !voiceGuide;
  store.set("saathi-voice-guide", voiceGuide ? "1" : "0");
  renderSound();
  banner("info", voiceGuide ? t().sound : t().muted, "");
  if (!voiceGuide) {
    try {
      speechSynthesis.cancel();
    } catch {}
  }
};
$("voiceGuide").onchange = (e) => {
  voiceGuide = e.target.checked;
  store.set("saathi-voice-guide", voiceGuide ? "1" : "0");
  renderSound();
};
$("tilt").onchange = (e) => {
  tilt = e.target.checked;
  store.set("saathi-tilt", tilt ? "1" : "0");
};
$("theme").onchange = (e) => {
  themePref = e.target.value;
  store.set("saathi-theme", themePref);
  applyTheme();
};
$("themeFab").onclick = () => {
  themePref = themeNow() === "night" ? "day" : "night";
  store.set("saathi-theme", themePref);
  $("theme").value = themePref;
  applyTheme();
  banner("info", `${t().theme}: ${t().themes[themePref]}`, "");
};
$("compassBtn").onclick = () => {
  if (mode === "nav") {
    headingUp = !headingUp;
    store.set("saathi-heading-up", headingUp ? "1" : "0");
    banner("info", headingUp ? t().heading : t().north, "");
    if (cam === "free") setCam("follow");
  } else {
    nav.map.easeTo({ bearing: 0, pitch: 0, duration: 400 });
  }
};
$("recentre").onclick = () => {
  if (mode === "nav") setCam("follow");
  else {
    setCam("overview");
    overview();
  }
};

// ── search ────────────────────────────────────────────────────────────────
let destTimer;
let destSeq = 0;
const PIN = '<svg viewBox="0 0 24 24"><path d="M12 2a7 7 0 0 0-7 7c0 5.2 7 13 7 13s7-7.8 7-13a7 7 0 0 0-7-7Z"/><circle cx="12" cy="9" r="2.5"/></svg>';

async function loadPlaces(q) {
  const seq = ++destSeq;
  const list = $("destList");
  let r;
  try {
    r = await (await fetch(`/api/places?q=${encodeURIComponent(q)}&lang=${lang}&truck=${truckId}`)).json();
  } catch {
    if (seq === destSeq) list.innerHTML = `<div class="empty">${escapeHtml(t().offline)}</div>`;
    return;
  }
  if (seq !== destSeq) return; // a newer search is already showing
  list.innerHTML = "";
  if (!r.places.length) {
    list.innerHTML = `<div class="empty">${escapeHtml(t().noPlace)}</div>`;
    return;
  }
  for (const p of r.places) {
    const b = document.createElement("button");
    const away = me ? hav([me.lat, me.lng], [p.lat, p.lng]) : null;
    b.innerHTML = `<span class="pinic">${PIN}</span><span class="pt"><b>${escapeHtml(p.label)}</b><small>${escapeHtml(p.detail || "")}${p.source === "osm" ? " · OpenStreetMap" : ""}</small></span><span class="dk">${away != null ? escapeHtml(fmtDist(away, lang)) : ""}</span>`;
    b.onclick = () => chooseDestination(p);
    list.appendChild(b);
  }
}

async function chooseDestination(p) {
  $("destNote").textContent = "…";
  let res;
  try {
    res = await fetch(`/api/trucks/${truckId}/destination`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: p.name, lat: p.lat, lng: p.lng, lang }),
    }).then((r) => r.json());
  } catch {
    $("destNote").textContent = t().offline;
    return;
  }
  const out = res.result || {};
  if (out.ok) {
    closeAll();
    banner("info", t().going(p.name), `${fmtDist(out.km, lang)} · ${fmtDuration(out.minutes, lang)}`);
    routeKey = "";
    options = [];
    optionsFor = "";
    setCam("overview");
    await poll();
  } else {
    $("destNote").textContent = out.reason === "off_network" ? t().offNetwork(p.name) : t().noRoute;
  }
}

function openSearch() {
  closeAll();
  $("destInput").value = "";
  $("destNote").textContent = "";
  $("search").hidden = false;
  loadPlaces("");
  setTimeout(() => $("destInput").focus(), 50);
}
$("searchBtn").onclick = openSearch;
$("tcTo").onclick = openSearch;
$("tcFrom").onclick = () => {
  setCam("overview");
  overview();
};
$("destInput").oninput = (e) => {
  clearTimeout(destTimer);
  destTimer = setTimeout(() => loadPlaces(e.target.value.trim()), 300);
};
$("destInput").onkeydown = (e) => {
  if (e.key === "Enter") $("destList").querySelector("button")?.click();
};
$("searchMic").onclick = () => {
  closeAll();
  $("micbtn").click();
};
$("sbMic").onclick = () => $("micbtn").click();

// ── trip controls ─────────────────────────────────────────────────────────
async function post(path, body = {}) {
  try {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return r.ok ? await r.json() : null;
  } catch {
    return null;
  }
}

$("startBtn").onclick = async () => {
  unlockSpeech();
  $("startBtn").disabled = true;
  const view = await post(`/api/trucks/${truckId}/start`);
  $("startBtn").disabled = false;
  if (view) renderMe({ ...view, alerts: [] }); // straight into driving, without waiting for the next poll
  poll();
};
$("pauseBtn").onclick = async () => {
  await post(`/api/trucks/${truckId}/pause`, { paused: me?.status !== "paused" });
  if (me?.status === "paused") speak(t().resumeTrip);
  poll();
};
const askEnd = () => (closeAll(), $("endSheet").classList.add("show"));
$("endBtn").onclick = askEnd;
$("endBtn2").onclick = askEnd;
$("endNo").onclick = closeAll;
$("endYes").onclick = async () => {
  closeAll();
  const out = await post(`/api/trucks/${truckId}/stop`);
  try {
    speechSynthesis.cancel();
  } catch {}
  if (out?.truck) renderMe({ ...out.truck, alerts: [] });
  poll();
};
$("arDone").onclick = openSearch;
const togglePanel = () => {
  $("nvPanel").classList.toggle("open");
  $("sheet").classList.toggle("expanded", $("nvPanel").classList.contains("open"));
  requestAnimationFrame(chrome);
};
$("moreBtn").onclick = togglePanel;
$("nvEta").onclick = togglePanel;

// Browsers only speak after the user has touched the page once.
let speechUnlocked = false;
function unlockSpeech() {
  if (speechUnlocked || !("speechSynthesis" in window)) return;
  speechUnlocked = true;
  try {
    const u = new SpeechSynthesisUtterance(" ");
    u.volume = 0;
    speechSynthesis.speak(u);
  } catch {}
}
addEventListener("pointerdown", unlockSpeech, { once: true });

// ── the co-pilot ──────────────────────────────────────────────────────────
const actions = {
  show_route(p) {
    if (p.rerouted) banner("warn", t().newRoute, t().nowVia(p.roads.join(" → "), p.km));
    poll();
  },
  focus_map(p) {
    setCam("free");
    nav.map.flyTo({ center: [p.lng, p.lat], zoom: p.zoom || 14, duration: 1200 });
  },
  show_food(p) {
    food.show(p);
  },
  show_warning(p) {
    banner(p.level, p.title, p.body);
    if (p.level !== "info") chime(p.level);
  },
  confirm_report(p) {
    const L = t();
    $("confirmTitle").textContent = `${L.report}: ${p.label}?`;
    $("confirmYes").textContent = L.yes;
    $("confirmNo").textContent = L.no;
    $("confirmSub").textContent = L.confirmSave;
    $("confirm").className = "show";
  },
  ask_confirm(p) {
    // "Should I start the trip?": the same card with Yes / No, so a driver in a loud cab can tap.
    const L = t();
    $("confirmTitle").textContent = p.question;
    $("confirmYes").textContent = L.askYes;
    $("confirmNo").textContent = L.askNo;
    $("confirmSub").textContent = "";
    $("confirm").className = "show";
  },
  clear_card() {
    $("confirm").className = "";
  },
  add_hazard_pin(p) {
    nav.hazards.add({ ...p, source: "driver", confirms: 1 });
    banner("info", t().saved, hazardTitle(p));
  },
  set_language(p) {
    if (p.lang && p.lang !== lang && LANGS.includes(p.lang)) {
      lang = p.lang;
      $("lang").value = lang;
      renderChips();
      lastTurnHtml = "";
      if (me) renderMe(me);
      renderOptions();
    }
  },
  trip_state() {
    poll();
  },
  play_music(p) {
    musicPanel.onPlay(p);
  },
  music_control(p) {
    musicPanel.onControl(p.op);
  },
  music_prefs() {
    musicPanel.onPrefs();
  },
};

// "Bluetooth headset · call noise filter on": what the phone app chose for this call.
function audioLine(r) {
  const where = { bluetooth: `Bluetooth ${r.device || "headset"}`, wired: "wired headset", speaker: "phone loudspeaker", default: "phone" }[r.route] || r.route;
  const filters = r.callMode && (r.noiseSuppressor || r.echoCanceller) ? " · call noise filter on" : "";
  return `🎙 ${where}${filters}`;
}

const agent = new Agent({
  role: "driver",
  truckId,
  lang,
  onReply: (text) => {
    addMsg(text, "bot");
    caption(text);
  },
  onUser: (text, sensor) => addMsg(sensor ? `simulated signal: ${text}` : text, sensor ? "sensor" : "user"),
  onAction: (cmd, payload) => (actions[cmd] ? actions[cmd](payload) : console.debug("unknown command", cmd, payload)),
  onStatus: (s, detail) => {
    $("micbtn").classList.toggle("on", s === "live");
    document.body.classList.toggle("in-call", s === "live" || s === "connecting");
    if (s === "health") $("micSub").textContent = detail;
    else if (s === "audio" && detail) $("micSub").textContent = audioLine(detail);
    else if (s === "connecting") $("micSub").textContent = "…";
    else if (s === "error") $("micSub").textContent = `Voice failed: ${detail}. Typing still works (☰).`;
    else if (s === "live") $("micSub").textContent = t().mic.live;
    else if (s === "ended") $("micSub").textContent = t().mic.ready;
  },
});

let voiceOn = false;
Agent.voiceAvailable().then((ok) => {
  voiceOn = ok;
  $("micSub").textContent = ok ? "" : t().mic.off;
});
$("micbtn").onclick = async () => {
  unlockSpeech();
  if (!voiceOn) {
    agent.speakAloud = !agent.speakAloud;
    $("micbtn").classList.toggle("on", agent.speakAloud);
    $("micSub").textContent = agent.speakAloud ? t().mic.loud : t().mic.quiet;
    if (agent.speakAloud) openMenu(); // typing is the way to ask when there is no voice call
    return;
  }
  if (agent.inCall) await agent.stopVoice();
  else await agent.startVoice();
};

$("composer").onsubmit = (e) => {
  e.preventDefault();
  const text = $("input").value.trim();
  $("input").value = "";
  if (text) agent.send(text);
};
$("confirmYes").onclick = () => agent.send({ hi: "हाँ", ta: "ஆம்", kn: "ಹೌದು", en: "yes" }[lang]);
$("confirmNo").onclick = () => agent.send({ hi: "नहीं", ta: "இல்லை", kn: "ಇಲ್ಲ", en: "no" }[lang]);

document.querySelectorAll("[data-drift]").forEach((b) => {
  b.onclick = () => {
    const side = b.dataset.drift;
    $("laneTruck").style.transform = `translateX(${side === "left" ? -16 : 16}px)`;
    setTimeout(() => ($("laneTruck").style.transform = ""), 2500);
    closeAll();
    chime("danger");
    banner("danger", `Lane drift ${side}`, "Simulated lane-departure signal");
    agent.sensor(`lane_drift ${side}`);
  };
});
if (globalThis.SaathiAuth?.isDriver) $("simRow").hidden = true; // the simulation speed is the whole server's
$("sim").onchange = (e) => post("/api/sim", { factor: +e.target.value });

// ── keeping the map ready for no signal ───────────────────────────────────
let savedFor = "";
function saveRouteOffline() {
  if (!me?.route || savedFor === routeKey) return;
  savedFor = routeKey;
  const glyphs = ["Noto Sans Regular", "Noto Sans Bold"].flatMap((f) => ["0-255", "8192-8447"].map((r) => GLYPHS.replace("{fontstack}", encodeURIComponent(f)).replace("{range}", r)));
  prefetchRoute(me.route.points, [TILES], glyphs, (d, n) => {
    $("offlineNote").textContent = t().mapSaved(d, n);
  }).then((r) => {
    if (r.total) $("offlineNote").textContent = t().mapSaved(r.done, r.total);
  });
}

// ── polling the shared state ──────────────────────────────────────────────
let pinsVersion = "";
let polling = false;
async function poll() {
  if (polling) return;
  polling = true;
  let s;
  try {
    const r = await fetch(`/api/state?truck=${truckId}&after=${lastAlert ?? 0}&rv=${pinsVersion}`);
    if (!r.ok) throw new Error(`HTTP ${r.status}`); // signed out, or the server is busy
    s = await r.json();
  } catch {
    polling = false;
    renderGps(me?.gps);
    return;
  }
  polling = false;
  simFactor = s.sim_factor || simFactor;
  $("sim").value = s.sim_factor;
  renderMe(s.me);
  nav.setTrucks(s.trucks, truckId, TRUCK_COLORS);
  if (s.restrictions) {
    // Unverified street-photo signs share the map with the known restrictions, drawn as "?" pins.
    const signs = (s.signs || []).map((x) => ({ ...x, unverified: true }));
    nav.hazards.set([...s.restrictions, ...signs], (r) => !r.unverified && blocksTruck(r, me));
    pinsVersion = s.rv;
  }
  const alerts = s.me.alerts || [];
  if (lastAlert === null) {
    lastAlert = alerts.reduce((m, a) => Math.max(m, a.seq), 0);
    return;
  }
  for (const a of alerts) {
    lastAlert = Math.max(lastAlert, a.seq);
    delivery.push(a, "poll");
  }
}

// Alerts: pushed by the server the moment they are raised; the poll above is the backup.
const delivery = new AlertDelivery({ agent, chime, banner: (...a) => banner(...a) });
window.__alerts = delivery; // for the measuring script and for debugging
openAlertStream(
  truckId,
  () => lastAlert ?? 0,
  (a) => {
    if (lastAlert === null) return; // first state not loaded yet: do not replay history
    lastAlert = Math.max(lastAlert, a.seq);
    delivery.push(a, "sse");
  },
  () => {},
);

// ── the animation loop: arrow, camera, turn card ──────────────────────────
const lerpAngle = (a, b, f) => a + ((((b - a) % 360) + 540) % 360 - 180) * f;
let lastFrame = performance.now();
let lastSlow = 0;
function frame(now) {
  const dt = Math.min(0.25, (now - lastFrame) / 1000);
  lastFrame = now;
  if (me) {
    let pos = null;
    let heading = null;
    const gpsOff = me.gps?.source === "gps" && ["off_route", "off_network"].includes(me.gps.status);
    if (me.route && !gpsOff && mode !== "explore") {
      // Predict where the truck is now from its last update and speed, then ease towards it.
      const since = Math.min(1.6, (now - motion.at) / 1000);
      const pred = Math.min(nav.routeKm || Infinity, motion.km + (me.status === "driving" ? motion.v * since : 0));
      motion.shownKm += (pred - motion.shownKm) * Math.min(1, dt * 5);
      if (Math.abs(pred - motion.shownKm) > 0.5) motion.shownKm = pred; // a jump (reroute, restart): do not glide across town
      const a = nav.along(motion.shownKm);
      if (a) {
        pos = [a.lat, a.lng];
        heading = a.heading;
      }
    } else {
      // Off the route (real GPS): follow the phone's own position and heading.
      const target = [me.lat, me.lng];
      if (motion.lat == null) [motion.lat, motion.lng] = target;
      motion.lat += (target[0] - motion.lat) * Math.min(1, dt * 4);
      motion.lng += (target[1] - motion.lng) * Math.min(1, dt * 4);
      pos = [motion.lat, motion.lng];
      heading = me.gps?.heading ?? (motion.prev ? bearing(motion.prev, target) : null);
      motion.prev = target;
    }
    if (pos) {
      if (heading != null) motion.heading = heading;
      motion.shownHeading = lerpAngle(motion.shownHeading, motion.heading, Math.min(1, dt * 3));
      nav.setPuck(pos[0], pos[1], motion.shownHeading);
      if (mode === "nav") {
        nav.setDone(motion.shownKm);
        if (cam === "follow") {
          const c = chrome();
          const H = innerHeight;
          const desktop = innerWidth >= 800;
          // Zoom in for city turns, out on open highway.
          const nextS = steps[nextStepIndex(motion.shownKm)];
          const toTurn = nextS ? nextS.km - motion.shownKm : 9;
          let z = motion.speedKmh > 70 ? 15.2 : motion.speedKmh > 40 ? 15.8 : 16.4;
          if (toTurn < 0.35) z = Math.max(z, 16.8);
          motion.viewZoom += (z - motion.viewZoom) * Math.min(1, dt * 1.5);
          nav.follow(pos[0], pos[1], {
            bearing: headingUp ? motion.shownHeading : 0,
            pitch: tilt && headingUp ? 50 : 0,
            zoom: motion.viewZoom,
            // Put the truck in the lower part of the screen, so more road ahead shows.
            padding: { top: Math.max(c.top, H * 0.42), bottom: c.bottom + 20, left: desktop ? c.left : 0, right: 0 },
          });
        }
      }
    }
    if (now - lastSlow > 250) {
      lastSlow = now;
      renderTurn();
      guide();
      $("speedVal").textContent = Math.round(motion.speedKmh);
      const b = nav.map.getBearing();
      $("needle").style.transform = `rotate(${-b}deg)`;
      $("compassBtn").classList.toggle("show", mode === "nav" || Math.abs(b) > 1 || nav.map.getPitch() > 1);
    }
  }
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

// A phone in a cab: keep the screen (and so the page's timers) alive, and catch up the
// moment the page comes back to the front.
let wakeLock = null;
async function keepAwake() {
  try {
    if ("wakeLock" in navigator && document.visibilityState === "visible" && !wakeLock) {
      wakeLock = await navigator.wakeLock.request("screen");
      wakeLock.addEventListener("release", () => (wakeLock = null));
    }
  } catch {}
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") {
    keepAwake();
    poll();
  }
});
keepAwake();

// In the Android app: real GPS from the phone, and the screen kept on while driving.
if (window.SaathiNative) {
  SaathiNative.startGps(truckId).catch((e) => console.warn("GPS did not start", e));
  SaathiNative.keepAwake(true);
}

renderChips();
poll().then(() => agent.greet());
setInterval(poll, 1000);
addEventListener("beforeunload", () => agent.inCall && agent.stopVoice());
