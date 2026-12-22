import { Agent } from "./agent.js?v=5";
import { AlertDelivery, openAlertStream } from "./alerts.js?v=5";
import { blocksTruck, chime, drawNetwork, escapeHtml, hazardMarker, hazardTitle, HAZARD_ICON, makeMap, truckMarker } from "./map.js?v=5";

const qs = new URLSearchParams(location.search);
// Which trucks exist depends on the road data loaded: Delhi NCR trucks T1-T3, Bengaluru truck T4.
const health = await fetch("/healthz").then((r) => r.json()).catch(() => ({ trucks: ["T1", "T2", "T3"] }));
const TRUCK_INFO = {
  T1: "T1 · Gurpreet (4.2 m, 31 t)",
  T2: "T2 · Ramesh (3.4 m, 16 t)",
  T3: "T3 · Murugan (3.6 m, 19 t)",
  T4: "T4 · Manjunath, Bengaluru (3.8 m, 21 t)",
};
const truckId = health.trucks.includes(qs.get("truck")) ? qs.get("truck") : health.trucks.includes("T2") ? "T2" : health.trucks[0];
const DEFAULT_LANG = { T1: "hi", T2: "hi", T3: "ta", T4: "kn" };
const LANGS = ["hi", "en", "ta", "kn"];
let lang = LANGS.includes(qs.get("lang")) ? qs.get("lang") : DEFAULT_LANG[truckId];

const $ = (id) => document.getElementById(id);
$("truck").innerHTML = health.trucks.map((t) => `<option value="${t}">${TRUCK_INFO[t] || t}</option>`).join("");
$("truck").value = truckId;
$("lang").value = lang;
$("truck").onchange = (e) => (location.search = `?truck=${e.target.value}`);
$("lang").onchange = (e) => (location.search = `?truck=${truckId}&lang=${e.target.value}`);

const CHIPS = {
  en: ["Start trip", "What's ahead?", "How far?", "What has been reported on my route?", "Find another route", "Help"],
  hi: ["सफ़र शुरू करो", "आगे क्या है?", "कितना दूर है?", "मेरे रास्ते पर क्या रिपोर्ट हुआ है?", "दूसरा रास्ता बताओ", "मदद"],
  ta: ["பயணம் தொடங்கு", "முன்னால் என்ன?", "எவ்வளவு தூரம்?", "என் வழியில் என்ன புகார்கள்?", "வேறு வழி", "உதவி"],
  kn: ["ಪ್ರಯಾಣ ಪ್ರಾರಂಭಿಸು", "ಮುಂದೆ ಏನಿದೆ?", "ಎಷ್ಟು ದೂರ?", "ನನ್ನ ದಾರಿಯಲ್ಲಿ ಏನು ವರದಿಯಾಗಿದೆ?", "ಬೇರೆ ದಾರಿ ತೋರಿಸು", "ಸಹಾಯ"],
};

// Quick-report buttons: each says the same thing a driver would say out loud.
const REPORTS = [
  ["low_clearance", "Low bridge", { en: "low bridge here", hi: "यहाँ पुल है", ta: "இங்கே பாலம்", kn: "ಇಲ್ಲಿ ಸೇತುವೆ ಇದೆ" }],
  ["weight_limit", "Weight limit", { en: "weight limit here", hi: "यहाँ वज़न सीमा है", ta: "இங்கே எடை வரம்பு", kn: "ಇಲ್ಲಿ ತೂಕ ಮಿತಿ ಇದೆ" }],
  ["police_check", "Police", { en: "police check here", hi: "यहाँ पुलिस चेकिंग है", ta: "இங்கே போலீஸ் சோதனை", kn: "ಇಲ್ಲಿ ಪೊಲೀಸ್ ತಪಾಸಣೆ ಇದೆ" }],
  ["accident", "Accident", { en: "accident here", hi: "यहाँ एक्सीडेंट है", ta: "இங்கே விபத்து", kn: "ಇಲ್ಲಿ ಅಪಘಾತ ಆಗಿದೆ" }],
  ["pothole", "Potholes", { en: "potholes here", hi: "यहाँ गड्ढे हैं", ta: "இங்கே பள்ளம்", kn: "ಇಲ್ಲಿ ಗುಂಡಿಗಳಿವೆ" }],
  ["road_closed", "Road closed", { en: "road closed here", hi: "यहाँ रास्ता बंद है", ta: "இங்கே சாலை மூடல்", kn: "ಇಲ್ಲಿ ರಸ್ತೆ ಮುಚ್ಚಿದೆ" }],
  ["construction", "Roadwork", { en: "construction here", hi: "यहाँ निर्माण कार्य है", ta: "இங்கே கட்டுமான பணி", kn: "ಇಲ್ಲಿ ನಿರ್ಮಾಣ ಕಾರ್ಯ ನಡೆಯುತ್ತಿದೆ" }],
  ["waterlogging", "Water", { en: "waterlogging here", hi: "यहाँ जलभराव है", ta: "இங்கே தண்ணீர் தேக்கம்", kn: "ಇಲ್ಲಿ ನೀರು ನಿಂತಿದೆ" }],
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
  return blocksTruck(r, me);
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
    sub = destName(v);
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
    sub = v.then ? `Then ${v.then.road} in ${v.then.km} km` : `${v.remaining_km.toFixed(0)} km to ${destName(v)}`;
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

  const z = (v.route && v.route.zones) || [];
  $("zonenote").innerHTML = z.length
    ? `🕙 ${z.map((x) => `${escapeHtml(x.km)} km of this route is inside <b>${escapeHtml(x.name)}</b> (${escapeHtml(x.window)})${x.verified ? "" : " · sample rule, not official"}`).join("<br>")}`
    : "";
  const list = (v.ahead || []).slice(0, 2);
  $("ahead").innerHTML = list
    .map((a) => {
      const src = a.source === "driver" ? (a.confirms > 1 ? `Confirmed by ${a.confirms} drivers` : "Reported by a driver") : a.source === "osm" ? "OpenStreetMap" : "Sample data";
      const vote = (a.source === "driver" || a.source === "osm") && a.km < 4 ? `<button class="mini" data-vote="${a.id}" data-still="1">Still there</button><button class="mini" data-vote="${a.id}" data-still="0">Gone</button>` : "";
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

function destName(v) {
  return v?.destination?.name || "your destination";
}

// The phone's signal, said plainly. Hidden when the truck is simulated.
function renderGps(g) {
  const el = $("gpsChip");
  const native = window.SaathiNative?.state;
  document.body.classList.toggle("real-gps", !!g && g.source === "gps");
  if (!g || g.source !== "gps") {
    el.hidden = !native;
    if (native) {
      el.className = "pill gps warn";
      el.textContent = native.running ? "Waiting for GPS" : "GPS off";
    }
    return;
  }
  el.hidden = false;
  const queued = native?.queued ? ` · ${native.queued} saved` : "";
  if (g.status === "waiting") [el.className, el.textContent] = ["pill gps warn", "Waiting for GPS"];
  else if (g.status === "stale") [el.className, el.textContent] = ["pill gps bad", "No GPS signal" + queued];
  else if (g.status === "off_route") [el.className, el.textContent] = ["pill gps warn", "Off route" + queued];
  else if (g.status === "off_network") [el.className, el.textContent] = ["pill gps warn", "Off mapped roads" + queued];
  else [el.className, el.textContent] = ["pill gps", `GPS ±${g.acc_m ?? "?"} m` + queued];
}

function renderMe(v) {
  me = v;
  $("destName").textContent = destName(v);
  $("destLabel").textContent = v.status === "idle" ? "Going to" : v.status === "arrived" ? "Arrived at" : "Driving to";
  setStatus(v.status);
  renderGps(v.gps);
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
  $("destSheet").classList.remove("show");
}
document.querySelectorAll("[data-close]").forEach((b) => (b.onclick = closeAll));
$("reportSheet").addEventListener("click", (e) => e.target === $("reportSheet") && closeAll());
$("destSheet").addEventListener("click", (e) => e.target === $("destSheet") && closeAll());
$("menuBtn").onclick = () => $("drawer").classList.add("show");
$("reportBtn").onclick = () => $("reportSheet").classList.add("show");


// ── choosing a destination ─────────────────────────────────
const DEST_TEXT = {
  en: ["Where to?", "Search a town, area or place", "No place found. Try another spelling."],
  hi: ["कहाँ जाना है?", "शहर, इलाका या जगह खोजिए", "कोई जगह नहीं मिली। दूसरी वर्तनी आज़माइए।"],
  ta: ["எங்கே போக வேண்டும்?", "ஊர், பகுதி அல்லது இடத்தைத் தேடுங்கள்", "இடம் கிடைக்கவில்லை. வேறு எழுத்துப்பிழையில் முயலுங்கள்."],
  kn: ["ಎಲ್ಲಿಗೆ ಹೋಗಬೇಕು?", "ಊರು, ಪ್ರದೇಶ ಅಥವಾ ಸ್ಥಳ ಹುಡುಕಿ", "ಸ್ಥಳ ಸಿಗಲಿಲ್ಲ. ಬೇರೆ ಕಾಗುಣಿತ ಪ್ರಯತ್ನಿಸಿ."],
};
let destTimer;
let destSeq = 0;

async function loadPlaces(q) {
  const seq = ++destSeq;
  const list = $("destList");
  let r;
  try {
    r = await (await fetch(`/api/places?q=${encodeURIComponent(q)}&lang=${lang}&truck=${truckId}`)).json();
  } catch {
    return;
  }
  if (seq !== destSeq) return; // a newer search is already showing
  list.innerHTML = "";
  if (!r.places.length) {
    list.innerHTML = `<div class="empty">${DEST_TEXT[lang][2]}</div>`;
    return;
  }
  for (const p of r.places) {
    const b = document.createElement("button");
    b.innerHTML = `<span>${escapeHtml(p.label)}</span><small>${escapeHtml(p.detail || "")}${p.source === "osm" ? " · OpenStreetMap" : ""}</small>`;
    b.onclick = () => chooseDestination(p);
    list.appendChild(b);
  }
}

async function chooseDestination(p) {
  $("destNote").textContent = "…";
  const res = await fetch(`/api/trucks/${truckId}/destination`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: p.name, lat: p.lat, lng: p.lng, lang }),
  }).then((r) => r.json());
  const out = res.result || {};
  if (out.ok) {
    closeAll();
    banner("info", `Going to ${p.name}`, `${out.km} km · about ${out.minutes} min via ${(out.main_roads || out.new_roads || []).join(" → ")}`);
    firstFit = true; // show the whole new route
    routeKey = "";
    follow = false;
    poll();
  } else {
    $("destNote").textContent =
      out.reason === "off_network"
        ? `No roads for ${p.name} in the loaded map yet. Saathi knows Delhi NCR and Bengaluru and the highways around them.`
        : `No legal route to ${p.name} for this truck.`;
  }
}

function openDestSheet() {
  closeAll();
  $("destTitle").textContent = DEST_TEXT[lang][0];
  $("destInput").placeholder = DEST_TEXT[lang][1];
  $("destInput").value = "";
  $("destNote").textContent = "";
  $("destSheet").classList.add("show");
  loadPlaces("");
  setTimeout(() => $("destInput").focus(), 50);
}
$("destBtn").onclick = openDestSheet;
$("destInput").oninput = (e) => {
  clearTimeout(destTimer);
  destTimer = setTimeout(() => loadPlaces(e.target.value.trim()), 350);
};

// ── the co-pilot ───────────────────────────────────────────
const actions = {
  show_route(p) {
    if (p.destination) $("destName").textContent = p.destination;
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
$("confirmYes").onclick = () => agent.send({ hi: "हाँ", ta: "ஆம்", kn: "ಹೌದು", en: "yes" }[lang]);
$("confirmNo").onclick = () => agent.send({ hi: "नहीं", ta: "இல்லை", kn: "ಇಲ್ಲ", en: "no" }[lang]);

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
let pins = [];
let pinsVersion = "";
async function poll() {
  let s;
  try {
    s = await (await fetch(`/api/state?truck=${truckId}&after=${lastAlert ?? 0}&rv=${pinsVersion}`)).json();
  } catch {
    return;
  }
  $("sim").value = s.sim_factor;
  renderMe(s.me);
  drawTrucks(s.trucks);
  if (s.restrictions) { pins = s.restrictions; pinsVersion = s.rv; }
  drawHazards(pins);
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
const delivery = new AlertDelivery({
  agent,
  chime,
  banner: (...a) => banner(...a),
});
window.__alerts = delivery; // for the measuring script and for debugging
let streamUp = false;
openAlertStream(
  truckId,
  () => lastAlert ?? 0,
  (a) => {
    if (lastAlert === null) return; // first state not loaded yet: do not replay history
    lastAlert = Math.max(lastAlert, a.seq);
    delivery.push(a, "sse");
  },
  (st) => {
    streamUp = st === "open";
  },
);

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
window.addEventListener("beforeunload", () => agent.inCall && agent.stopVoice());
