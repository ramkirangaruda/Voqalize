import { Agent } from "./agent.js?v=3";
import { chime, drawNetwork, escapeHtml, hazardMarker, hazardTitle, HAZARD_ICON, makeMap, truckMarker } from "./map.js?v=3";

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
  en: ["Start trip", "What's ahead?", "How far?", "What has been reported on my route?", "Find another route", "Help"],
  hi: ["सफ़र शुरू करो", "आगे क्या है?", "कितना दूर है?", "मेरे रास्ते पर क्या रिपोर्ट हुआ है?", "दूसरा रास्ता बताओ", "मदद"],
  ta: ["பயணம் தொடங்கு", "முன்னால் என்ன?", "எவ்வளவு தூரம்?", "என் வழியில் என்ன புகார்கள்?", "வேறு வழி", "உதவி"],
};

// Quick-report buttons: each says the same thing a driver would say out loud.
const REPORTS = [
  ["low_clearance", "Low bridge", { en: "low bridge here", hi: "यहाँ पुल है", ta: "இங்கே பாலம்" }],
  ["weight_limit", "Weight limit", { en: "weight limit here", hi: "यहाँ वज़न सीमा है", ta: "இங்கே எடை வரம்பு" }],
  ["police_check", "Police", { en: "police check here", hi: "यहाँ पुलिस चेकिंग है", ta: "இங்கே போலீஸ் சோதனை" }],
  ["accident", "Accident", { en: "accident here", hi: "यहाँ एक्सीडेंट है", ta: "இங்கே விபத்து" }],
  ["pothole", "Potholes", { en: "potholes here", hi: "यहाँ गड्ढे हैं", ta: "இங்கே பள்ளம்" }],
  ["road_closed", "Road closed", { en: "road closed here", hi: "यहाँ रास्ता बंद है", ta: "இங்கே சாலை மூடல்" }],
  ["construction", "Roadwork", { en: "construction here", hi: "यहाँ निर्माण कार्य है", ta: "இங்கே கட்டுமான பணி" }],
  ["waterlogging", "Water", { en: "waterlogging here", hi: "यहाँ जलभराव है", ta: "இங்கே தண்ணீர் தேக்கம்" }],
];

// ── map ────────────────────────────────────────────────────
const map = makeMap("map");
map.zoomControl?.remove();
const desktop = () => window.innerWidth >= 800;
// Keep what we fit clear of the cards: the left column on a desktop, the bottom sheet on a phone.
const fitPad = () => ({
  paddingTopLeft: [desktop() ? 470 : 30, 90],
  paddingBottomRight: [30, desktop() ? 30 : Math.round($("sheet").getBoundingClientRect().height) + 20],
});
drawNetwork(map, fitPad());
const oldRouteLayer = L.layerGroup().addTo(map);
const routeLayer = L.layerGroup().addTo(map);
const hazardLayer = L.layerGroup().addTo(map);
const truckLayer = L.layerGroup().addTo(map);
const hazards = new Map();
const trucks = new Map();
let routeKey = "";
let me = null;
let lastAlert = null;
let firstFit = true;

function sheetPadding() {
  const h = $("sheet").getBoundingClientRect().height;
  document.documentElement.style.setProperty("--sheet-h", `${Math.round(h)}px`);
  return h;
}
new ResizeObserver(sheetPadding).observe($("sheet"));

function drawRoute(route) {
  const key = route ? `${route.points.length}:${route.points[0]}:${route.km}` : "";
  if (key === routeKey) return;
  const prev = routeLayer.getLayers()[1];
  if (routeKey && route && prev) {
    oldRouteLayer.clearLayers();
    L.polyline(prev.getLatLngs(), { color: "#d93025", weight: 6, opacity: 0.8, dashArray: "4 12" }).addTo(oldRouteLayer);
    setTimeout(() => oldRouteLayer.clearLayers(), 20000);
  }
  routeKey = key;
  routeLayer.clearLayers();
  if (!route) return;
  L.polyline(route.points, { color: "#fff", weight: 11, opacity: 1 }).addTo(routeLayer);
  L.polyline(route.points, { color: "#1a73e8", weight: 7, opacity: 1 }).addTo(routeLayer);
  if (firstFit) {
    map.fitBounds(L.latLngBounds(route.points).pad(0.1), fitPad());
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
  const live = new Set(list.map((r) => r.id));
  for (const [id, h] of hazards) if (!live.has(id) && list.length) {
    hazardLayer.removeLayer(h.marker);
    hazards.delete(id);
  }
  for (const r of list) {
    const key = `${r.id}:${blocksMe(r)}:${r.confirms}:${r.value}`;
    const cur = hazards.get(r.id);
    if (cur && cur.key === key) continue;
    if (cur) hazardLayer.removeLayer(cur.marker);
    const m = hazardMarker(r, blocksMe(r), fresh.has(r.id) || (!cur && hazards.size > 0 && r.source === "driver"));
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
  if (follow && me && me.status !== "idle") map.panTo([me.lat, me.lng], { animate: true, duration: 0.8 });
}
let follow = false;
map.on("dragstart", () => (follow = false));

// ── the bottom card ────────────────────────────────────────
const STATUS = { idle: "Not started", driving: "Driving", paused: "Paused", held: "Stopped", arrived: "Arrived" };

function setStatus(s) {
  const el = $("status");
  el.textContent = STATUS[s] || s;
  el.className = "pill " + (s === "driving" ? "live" : "");
  $("pauseBtn").textContent = s === "paused" ? "Resume" : "Pause";
  const b = $("startBtn");
  if (s === "driving" || s === "paused" || s === "held") {
    b.innerHTML = s === "paused" ? "<span>▶</span>Resume" : "<span>⏸</span>Pause";
    b.classList.add("go");
  } else {
    b.innerHTML = "<span>▶</span>" + (s === "arrived" ? "Again" : "Start");
    b.classList.remove("go");
  }
}

function fmtClock(min) {
  const d = new Date(Date.now() + min * 60000);
  return d.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
}

function renderSheet(v) {
  const roadName = (r) => r || "the highway";
  const first = v.ahead && v.ahead[0];
  let main, sub, arrow = "⬆", arrowCls = "";
  if (v.status === "idle") {
    main = "Ready to go";
    sub = v.route ? `Fastest legal route for your truck: ${v.route.roads.join(" → ")}` : "";
  } else if (v.status === "arrived") {
    main = "You have arrived";
    sub = "Manesar";
    arrow = "✔";
  } else if (v.status === "held") {
    main = "Stopped before a restriction";
    sub = "Saathi is finding another way";
    arrow = "✋";
    arrowCls = "stop";
  } else if (first && first.blocks && first.km < 5) {
    main = `${hazardTitle(first)} ahead`;
    sub = `Your truck can't pass. ${first.km} km`;
    arrow = "⛔";
    arrowCls = "stop";
  } else {
    main = `Continue on ${roadName(v.road)}`;
    sub = v.then ? `Then ${v.then.road} in ${v.then.km} km` : `${v.remaining_km.toFixed(0)} km to Manesar`;
  }
  $("instrMain").textContent = main;
  $("instrSub").textContent = sub;
  const ar = $("arrow");
  ar.textContent = arrow;
  ar.className = "arrow " + arrowCls;
  const idle = v.status === "idle";
  const eta = v.eta_min;
  $("etaMin").textContent = v.route ? eta : "–";
  $("etaKm").textContent = v.route ? (idle ? v.route.km.toFixed(0) : v.remaining_km.toFixed(0)) : "–";
  $("etaClock").textContent = v.route ? fmtClock(eta) : "–";
  $("truckchip").textContent = `${v.id} · ${v.height_m} m · ${v.gvw_t} t`;

  const list = (v.ahead || []).slice(0, 2);
  $("ahead").innerHTML = list
    .map((a) => {
      const src = a.source === "driver" ? (a.confirms > 1 ? `Confirmed by ${a.confirms} drivers` : "Reported by a driver") : "Sample data";
      const vote = a.source === "driver" && a.km < 4 ? `<button class="mini" data-vote="${a.id}" data-still="1">Still there</button><button class="mini" data-vote="${a.id}" data-still="0">Gone</button>` : "";
      return `<div class="item ${a.blocks ? "block" : ""}"><span class="ic">${HAZARD_ICON[a.kind] || "⚠️"}</span><span class="nm">${escapeHtml(hazardTitle(a))}<small>${src}${a.blocks ? " · your truck can't pass" : ""}</small></span>${vote}<span class="km">${a.km} km</span></div>`;
    })
    .join("");
}
$("ahead").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-vote]");
  if (!b) return;
  b.textContent = "Thanks";
  b.disabled = true;
  await fetch(`/api/reports/${b.dataset.vote}/vote`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ truck_id: truckId, still_there: b.dataset.still === "1" }) });
});

function renderMe(v) {
  me = v;
  setStatus(v.status);
  renderSheet(v);
  drawRoute(v.route);
}

// ── banner, caption, log ───────────────────────────────────
function banner(level, title, body) {
  const b = $("banner");
  b.className = `show ${level}`;
  b.querySelector(".icon").textContent = level === "danger" ? "⛔" : level === "warn" ? "⚠️" : "ℹ️";
  $("bannerTitle").textContent = title;
  $("bannerBody").textContent = body || "";
  clearTimeout(banner.t);
  banner.t = setTimeout(() => (b.className = ""), level === "danger" ? 15000 : 9000);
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
  for (const t of CHIPS[lang]) {
    const b = document.createElement("button");
    b.className = "chip";
    b.textContent = t;
    b.onclick = () => {
      closeAll();
      agent.send(t);
    };
    c.appendChild(b);
  }
  const g = $("reportGrid");
  g.innerHTML = "";
  for (const [kind, label, say] of REPORTS) {
    const b = document.createElement("button");
    b.innerHTML = `<span>${HAZARD_ICON[kind]}</span>${label}`;
    b.onclick = () => {
      closeAll();
      agent.send(say[lang]);
    };
    g.appendChild(b);
  }
}

function closeAll() {
  $("drawer").classList.remove("show");
  $("reportSheet").classList.remove("show");
}
document.querySelectorAll("[data-close]").forEach((b) => (b.onclick = closeAll));
$("reportSheet").addEventListener("click", (e) => e.target === $("reportSheet") && closeAll());
$("menuBtn").onclick = () => $("drawer").classList.add("show");
$("reportBtn").onclick = () => $("reportSheet").classList.add("show");

// ── the co-pilot ───────────────────────────────────────────
const actions = {
  show_route(p) {
    if (p.rerouted) banner("warn", "New route", `Now via ${p.roads.join(" → ")} · ${p.km} km`);
    follow = true;
    poll();
  },
  focus_map(p) {
    follow = false;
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
    drawHazards([{ ...p, source: "driver", confirms: 1 }], new Set([p.id]));
    banner("info", "Saved for all drivers", hazardTitle(p));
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
  onReply: (text) => {
    addMsg(text, "bot");
    caption(text);
  },
  onUser: (text, sensor) => addMsg(sensor ? `simulated signal: ${text}` : text, sensor ? "sensor" : "user"),
  onAction: (cmd, payload) => (actions[cmd] ? actions[cmd](payload) : console.debug("unknown command", cmd, payload)),
  onStatus: (s, detail) => {
    $("micbtn").classList.toggle("on", s === "live");
    if (s === "health") $("micSub").textContent = detail;
    else if (s === "connecting") $("micSub").textContent = "Connecting…";
    else if (s === "error") $("micSub").textContent = `Voice failed: ${detail}. Typing still works (☰).`;
    else if (s === "live") $("micSub").textContent = "Listening. Tap the mic to end the call.";
    else if (s === "ended") $("micSub").textContent = "Call ended. Tap the mic to talk again.";
  },
});

let voiceOn = false;
Agent.voiceAvailable().then((ok) => {
  voiceOn = ok;
  $("micSub").textContent = ok ? "Tap the mic and talk" : "Voice is off on this server. Replies are text; tap the mic to hear them read aloud.";
});
$("micbtn").onclick = async () => {
  if (!voiceOn) {
    agent.speakAloud = !agent.speakAloud;
    $("micbtn").classList.toggle("on", agent.speakAloud);
    $("micSub").textContent = agent.speakAloud ? "Reading replies aloud. Type in ☰ to ask." : "Tap the mic to hear replies";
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

async function togglePause() {
  await fetch(`/api/trucks/${truckId}/pause`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ paused: me?.status !== "paused" }),
  });
  poll();
}
$("startBtn").onclick = () => {
  const s = me?.status;
  if (s === "driving" || s === "paused") return togglePause();
  follow = true;
  agent.send(CHIPS[lang][0]);
};
$("pauseBtn").onclick = togglePause;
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
    agent.sensor(`alert ${a.seq}`);
  }
}

renderChips();
poll().then(() => agent.greet());
setInterval(poll, 1000);
window.addEventListener("beforeunload", () => agent.inCall && agent.stopVoice());
