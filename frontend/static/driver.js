import { Agent } from "./agent.js";
import { TRUCK_COLORS, chime, drawNetwork, escapeHtml, hazardMarker, makeMap, truckMarker } from "./map.js";

const qs = new URLSearchParams(location.search);
const truckId = ["T1", "T2", "T3"].includes(qs.get("truck")) ? qs.get("truck") : "T2";
const DEFAULT_LANG = { T1: "hi", T2: "hi", T3: "ta" };
let lang = ["hi", "en", "ta"].includes(qs.get("lang")) ? qs.get("lang") : DEFAULT_LANG[truckId];

const $ = (id) => document.getElementById(id);
$("truck").value = truckId;
$("lang").value = lang;
$("truck").onchange = (e) => (location.search = `?truck=${e.target.value}`);
$("lang").onchange = (e) => (location.search = `?truck=${truckId}&lang=${e.target.value}`);

const CHIPS = {
  en: ["Start trip", "What's ahead?", "How far?", "Low bridge 3.5 metres here", "Police check here", "Find another route", "Help"],
  hi: ["सफ़र शुरू करो", "आगे क्या है?", "कितना दूर है?", "यहाँ साढ़े तीन मीटर का पुल है", "यहाँ पुलिस चेकिंग है", "दूसरा रास्ता बताओ", "मदद"],
  ta: ["பயணம் தொடங்கு", "முன்னால் என்ன?", "எவ்வளவு தூரம்?", "இங்கே மூன்றரை மீட்டர் பாலம்", "இங்கே போலீஸ் சோதனை", "வேறு வழி", "உதவி"],
};

// ── map ────────────────────────────────────────────────────
const map = makeMap("map");
drawNetwork(map);
const routeLayer = L.layerGroup().addTo(map);
const oldRouteLayer = L.layerGroup().addTo(map);
const hazardLayer = L.layerGroup().addTo(map);
const truckLayer = L.layerGroup().addTo(map);
const hazards = new Map();
const trucks = new Map();
let routeKey = "";
let me = null;
let lastAlert = null;
let firstFit = true;

function drawRoute(route) {
  const key = route ? `${route.points.length}:${route.points[0]}:${route.km}` : "";
  if (key === routeKey) return;
  if (routeKey && route) {
    // Show the abandoned route briefly so the reroute is visible.
    oldRouteLayer.clearLayers();
    const prev = routeLayer.getLayers()[1];
    if (prev) {
      L.polyline(prev.getLatLngs(), { color: "#eb4b4b", weight: 5, opacity: 0.7, dashArray: "6 10" }).addTo(oldRouteLayer);
      setTimeout(() => oldRouteLayer.clearLayers(), 15000);
    }
  }
  routeKey = key;
  routeLayer.clearLayers();
  if (!route) return;
  L.polyline(route.points, { color: "#000", weight: 10, opacity: 0.5 }).addTo(routeLayer);
  L.polyline(route.points, { color: "#f5a623", weight: 6, opacity: 0.95 }).addTo(routeLayer);
  if (firstFit) {
    map.fitBounds(L.latLngBounds(route.points).pad(0.15));
    firstFit = false;
  }
}

function blocksMe(r) {
  if (!me) return false;
  if (r.kind === "low_clearance" && r.value != null) return r.value < me.height_m + 0.1;
  if (r.kind === "weight_limit" && r.value != null) return r.value < me.gvw_t;
  return r.kind === "road_closed" || r.kind === "no_entry";
}

function drawHazards(list, fresh = new Set()) {
  for (const r of list) {
    const key = `${r.id}:${blocksMe(r)}`;
    const cur = hazards.get(r.id);
    if (cur && cur.key === key) continue;
    if (cur) hazardLayer.removeLayer(cur.marker);
    const m = hazardMarker(r, blocksMe(r), fresh.has(r.id) || (!!cur === false && hazards.size > 0 && r.source === "driver"));
    m.addTo(hazardLayer);
    hazards.set(r.id, { key, marker: m });
  }
}

function drawTrucks(all) {
  for (const [id, t] of Object.entries(all)) {
    let m = trucks.get(id);
    if (!m) {
      m = truckMarker(t, id === truckId).addTo(truckLayer);
      m.bindTooltip(`${t.id} · ${t.driver}`, { direction: "top" });
      trucks.set(id, m);
    }
    m.setLatLng([t.lat, t.lng]);
  }
}

// ── side panel ─────────────────────────────────────────────
function setStatus(s) {
  const el = $("status");
  el.textContent = { idle: "not started", driving: "driving", paused: "paused", held: "stopped: restriction", arrived: "arrived" }[s] || s;
  el.className = "pill " + (s === "driving" ? "live" : "");
  $("pauseBtn").textContent = s === "paused" ? "Resume" : "Pause";
}

function renderMe(v) {
  me = v;
  $("plate").textContent = `${v.id} · ${v.plate}`;
  $("specs").textContent = `${v.driver} · height ${v.height_m} m · ${v.gvw_t} t`;
  setStatus(v.status);
  if (v.route) {
    const frac = v.route.km ? v.remaining_km / v.route.km : 0;
    $("remKm").textContent = v.remaining_km.toFixed(0);
    $("remMin").textContent = Math.round(v.route.hours * 60 * frac);
    $("roads").textContent = "Via " + v.route.roads.join(" → ");
  }
  drawRoute(v.route);
}

function banner(level, title, body) {
  const b = $("banner");
  b.className = `show ${level}`;
  b.querySelector(".icon").textContent = level === "danger" ? "⛔" : level === "warn" ? "⚠️" : "ℹ️";
  $("bannerTitle").textContent = title;
  $("bannerBody").textContent = body || "";
  clearTimeout(banner.t);
  banner.t = setTimeout(() => (b.className = ""), level === "danger" ? 15000 : 9000);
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
  for (const t of CHIPS[lang]) {
    const b = document.createElement("button");
    b.className = "chip";
    b.textContent = t;
    b.onclick = () => agent.send(t);
    c.appendChild(b);
  }
}

// ── the co-pilot ───────────────────────────────────────────
const actions = {
  show_route(p) {
    if (p.rerouted) banner("warn", "Rerouted", `Now via ${p.roads.join(" → ")} · ${p.km} km`);
    poll();
  },
  focus_map(p) {
    map.flyTo([p.lat, p.lng], p.zoom || 13, { duration: 1.2 });
  },
  show_warning(p) {
    banner(p.level, p.title, p.body);
    if (p.level !== "info") chime(p.level);
  },
  confirm_report(p) {
    $("confirmTitle").textContent = `Report: ${p.label}?`;
    $("confirm").className = "show";
  },
  clear_card() {
    $("confirm").className = "";
  },
  add_hazard_pin(p) {
    drawHazards([{ ...p, source: "driver" }], new Set([p.id]));
    banner("info", "Saved for all drivers", p.note);
  },
  set_language(p) {
    if (p.lang && p.lang !== lang) {
      lang = p.lang;
      $("lang").value = lang;
      renderChips();
    }
  },
  trip_state(p) {
    setStatus(p.status);
  },
};

const agent = new Agent({
  role: "driver",
  truckId,
  lang,
  onReply: (text) => addMsg(text, "bot"),
  onUser: (text, sensor) => addMsg(sensor ? `simulated signal: ${text}` : text, sensor ? "sensor" : "user"),
  onAction: (cmd, payload) => (actions[cmd] ? actions[cmd](payload) : console.debug("unknown command", cmd, payload)),
  onStatus: (s, detail) => {
    $("micbtn").classList.toggle("on", s === "live");
    $("micTitle").textContent = s === "live" ? "Listening · tap to end" : s === "connecting" ? "Connecting…" : "Talk to Saathi";
    if (s === "health") $("micSub").textContent = detail;
    if (s === "error") {
      $("micSub").textContent = `Voice failed: ${detail}. Text mode still works.`;
    } else if (s === "live") {
      $("micSub").textContent = "Voqalize voice call · Hindi, Tamil, English";
    } else if (s === "ended") {
      $("micSub").textContent = "Call ended · text mode";
    }
  },
});

let voiceOn = false;
Agent.voiceAvailable().then((ok) => {
  voiceOn = ok;
  $("micSub").textContent = ok
    ? "Tap to start a voice call (Voqalize)"
    : "Voice is off on this server, so replies are text. Tap to have the browser read them aloud.";
});
$("micbtn").onclick = async () => {
  if (!voiceOn) {
    agent.speakAloud = !agent.speakAloud;
    $("micbtn").classList.toggle("on", agent.speakAloud);
    $("micTitle").textContent = agent.speakAloud ? "Reading replies aloud" : "Talk to Saathi";
    return;
  }
  if (agent.inCall) await agent.stopVoice();
  else await agent.startVoice();
};

$("composer").onsubmit = (e) => {
  e.preventDefault();
  const t = $("input").value.trim();
  $("input").value = "";
  if (t) agent.send(t);
};
$("confirmYes").onclick = () => agent.send({ hi: "हाँ", ta: "ஆம்", en: "yes" }[lang]);
$("confirmNo").onclick = () => agent.send({ hi: "नहीं", ta: "இல்லை", en: "no" }[lang]);
$("startBtn").onclick = () => agent.send(CHIPS[lang][0]);
$("pauseBtn").onclick = async () => {
  await fetch(`/api/trucks/${truckId}/pause`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ paused: me?.status !== "paused" }),
  });
  poll();
};
document.querySelectorAll("[data-drift]").forEach((b) => {
  b.onclick = () => {
    const side = b.dataset.drift;
    $("laneTruck").style.transform = `translateX(${side === "left" ? -16 : 16}px)`;
    setTimeout(() => ($("laneTruck").style.transform = ""), 2500);
    chime("danger");
    banner("danger", `Lane drift ${side}`, "Simulated lane-departure signal");
    agent.sensor(`lane_drift ${side}`);
  };
});
$("sim").onchange = (e) =>
  fetch("/api/sim", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ factor: +e.target.value }) });

// ── polling the shared state ───────────────────────────────
async function poll() {
  let s;
  try {
    s = await (await fetch(`/api/state?truck=${truckId}&after=${lastAlert ?? 0}`)).json();
  } catch {
    return;
  }
  $("sim").value = s.sim_factor;
  renderMe(s.me);
  drawTrucks(s.trucks);
  drawHazards(s.restrictions);
  const alerts = s.me.alerts || [];
  if (lastAlert === null) {
    // Don't replay alerts from before this page loaded.
    lastAlert = alerts.reduce((m, a) => Math.max(m, a.seq), 0);
    return;
  }
  for (const a of alerts) {
    lastAlert = Math.max(lastAlert, a.seq);
    if (a.type === "blocked") {
      chime("danger");
      banner("danger", "Restriction ahead", a.text);
    } else if (a.type === "approach") {
      chime("info");
    }
    // Hand the event to the co-pilot so it can speak up.
    agent.sensor(`alert ${a.seq}`);
  }
}

renderChips();
poll().then(() => agent.greet());
setInterval(poll, 1000);
window.addEventListener("beforeunload", () => agent.inCall && agent.stopVoice());
export { TRUCK_COLORS, escapeHtml };
