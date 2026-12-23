import { Agent } from "./agent.js?v=6";
import { TRUCK_COLORS, blocksTruck, drawNetwork, escapeHtml, fanOutTrucks, HazardPins, makeMap, truckMarker } from "./map.js?v=6";

const $ = (id) => document.getElementById(id);
const qs = new URLSearchParams(location.search);
let lang = ["hi", "en", "ta", "kn"].includes(qs.get("lang")) ? qs.get("lang") : "en";
$("lang").value = lang;
$("lang").onchange = (e) => (location.search = `?lang=${e.target.value}`);

const CHIPS = {
  en: ["Give me the summary", "Which trucks had warnings?", "Fuel cost?", "Where are the trucks?", "What did drivers report?", "How is Ramesh doing?", "Show all"],
  hi: ["सारांश बताओ", "किन ट्रकों को चेतावनी मिली?", "डीज़ल कितना लगा?", "ट्रक कहाँ हैं?", "ड्राइवरों ने क्या रिपोर्ट किया?", "रमेश का हाल बताओ", "सब दिखाओ"],
  ta: ["சுருக்கம் சொல்லு", "எந்த லாரிக்கு எச்சரிக்கை?", "டீசல் செலவு?", "லாரிகள் எங்கே?", "டிரைவர் புகார்கள்?", "முருகன் எப்படி?", "எல்லா லாரிகள்"],
  kn: ["ಸಾರಾಂಶ ಹೇಳಿ", "ಯಾವ ಲಾರಿಗಳಿಗೆ ಎಚ್ಚರಿಕೆ ಬಂತು?", "ಡೀಸೆಲ್ ಖರ್ಚು ಎಷ್ಟು?", "ಲಾರಿಗಳು ಎಲ್ಲಿವೆ?", "ಚಾಲಕರು ಏನು ವರದಿ ಮಾಡಿದ್ದಾರೆ?", "ಮಂಜುನಾಥ್ ಹೇಗಿದ್ದಾರೆ?", "ಎಲ್ಲವನ್ನೂ ತೋರಿಸಿ"],
};

// City areas the fleet map can jump to: [lat, lng, zoom, label, truck ids based there].
const REGIONS = {
  NCR: [28.62, 77.08, 10, "Delhi NCR", ["T1", "T2", "T3"]],
  BLR: [12.98, 77.62, 10, "Bengaluru", ["T4"]],
};
const health = await fetch("/healthz").then((r) => r.json()).catch(() => ({ trucks: ["T1", "T2", "T3"] }));
const regionKeys = Object.keys(REGIONS).filter((k) => REGIONS[k][4].some((t) => health.trucks.includes(t)));
if (regionKeys.length) {
  $("region").innerHTML = regionKeys.map((k) => `<option value="${k}">${REGIONS[k][3]}</option>`).join("");
  if (regionKeys.length > 1) $("regionWrap").style.display = "";
}

const fmt = new Intl.NumberFormat("en-IN");
const map = makeMap("fleetmap");
if (regionKeys.length) map.setView(REGIONS[regionKeys[0]].slice(0, 2), REGIONS[regionKeys[0]][2]);
drawNetwork(map, { paddingTopLeft: [400, 70], paddingBottomRight: [420, 20] });
// A pin is red on the fleet map when it stops at least one of the fleet's trucks.
const hazards = new HazardPins(map, { blocks: (r) => Object.values(data?.trucks_live || {}).some((t) => blocksTruck(r, t)) });
const routeLayer = L.layerGroup().addTo(map);
const truckLayer = L.layerGroup().addTo(map);
const trucks = new Map();
map.on("zoomend", () => fanOutTrucks(map, trucks));
let filter = { ids: null, metric: "km", title: "All trucks · last 7 days" };
let focus = null;
let data = null;

function dest(id) {
  const d = data?.trucks_live?.[id]?.destination;
  return d ? ` · to ${escapeHtml(d.name)}` : "";
}

$("region").onchange = (e) => {
  const r = REGIONS[e.target.value];
  map.flyTo([r[0], r[1]], r[2], { duration: 1.2 });
};

function render() {
  if (!data) return;
  const t = data.total;
  $("kTrips").textContent = fmt.format(t.trips);
  $("kKm").textContent = fmt.format(Math.round(t.km));
  $("kFuel").textContent = fmt.format(Math.round(t.fuel_l));
  $("costline").textContent = `About ₹${fmt.format(t.fuel_inr)} of diesel · ${t.reports} driver hazard reports`;
  $("kWarn").textContent = fmt.format(t.warnings);
  document.querySelectorAll(".kpi").forEach((k) => k.classList.toggle("hl", k.dataset.metric === filter.metric));
  $("filterPill").textContent = filter.title;
  $("assump").textContent = `Estimates: diesel from each truck's assumed mileage (km/l) at ₹${data.diesel_inr_per_l}/l. Trips before today are generated sample history.`;

  const rows = Object.values(data.trucks);
  const STATUS = { idle: "Not started", driving: "Driving", paused: "Paused", held: "Stopped", arrived: "Arrived" };
  $("rows").innerHTML = rows
    .map((p) => {
      const dim = filter.ids && !filter.ids.includes(p.id);
      const cls = ["tcard", dim ? "dim" : "", focus === p.id ? "focus" : ""].join(" ");
      return `<div class="${cls}" data-id="${p.id}">
        <div class="row"><span class="dot" style="background:${TRUCK_COLORS[p.id]}"></span><span class="nm">${p.id} · ${escapeHtml(p.driver)}</span><span class="status ${p.status}">${STATUS[p.status] || p.status}</span></div>
        <div class="sub">${escapeHtml(p.plate)} · ${p.height_m} m · ${p.gvw_t} t${dest(p.id)}</div>
        <div class="nums"><span><b>${p.trips}</b> trips</span><span><b>${fmt.format(Math.round(p.km))}</b> km</span><span><b>${fmt.format(Math.round(p.fuel_l))}</b> L</span><span><b>${p.warnings}</b> warnings</span><span><b>${p.reports}</b> reports</span></div>
      </div>`;
    })
    .join("");

  const max = Math.max(1, ...data.daily.map((d) => d.km));
  $("chart").innerHTML = data.daily
    .map((d) => {
      const day = new Date(d.day_start * 1000 + 86400000).toLocaleDateString("en-IN", { weekday: "short" });
      const h = Math.round((d.km / max) * 100);
      return `<div class="bar" data-tip="${day}: ${fmt.format(Math.round(d.km))} km, ${d.warnings} warnings"><div class="fill" style="height:${h}%"></div><div class="lbl">${day}</div></div>`;
    })
    .join("");

  for (const [id, tv] of Object.entries(data.trucks_live)) {
    let m = trucks.get(id);
    if (!m) {
      m = truckMarker(tv).addTo(truckLayer).bindTooltip(`${id} · ${tv.driver}`, { direction: "top" });
      trucks.set(id, m);
    }
    m.truePos = [tv.lat, tv.lng];
    m.setOpacity(filter.ids && !filter.ids.includes(id) ? 0.3 : 1);
  }
  fanOutTrucks(map, trucks);
  routeLayer.clearLayers();
  for (const [id, tv] of Object.entries(data.trucks_live)) {
    if (!tv.route || tv.status === "idle") continue;
    if (filter.ids && !filter.ids.includes(id)) continue;
    L.polyline(tv.route.points, { color: TRUCK_COLORS[id], weight: focus === id ? 8 : 5, opacity: 0.9 }).addTo(routeLayer);
  }
  if (pinsChanged) hazards.set(data.restrictions);
  pinsChanged = false;

  $("events").innerHTML = data.events.length
    ? data.events
        .map((e) => `<div><span class="t">${new Date(e.ts * 1000).toLocaleTimeString("en-IN")}</span><b>${e.truck_id || ""}</b> ${describe(e)}</div>`)
        .join("")
    : '<div class="muted">No live activity yet. Open a driver page and start a trip.</div>';
}

function describe(e) {
  const d = e.detail || {};
  switch (e.kind) {
    case "trip_start":
      return `started a trip via ${escapeHtml((d.roads || []).slice(0, 4).join(" → "))}`;
    case "trip_end":
      return `arrived, ${d.km} km`;
    case "hazard_report":
      return `reported <b>${escapeHtml(d.kind)}</b>${d.value != null ? " " + d.value : ""} by voice`;
    case "reroute":
      return `rerouted around ${escapeHtml((d.blockers || []).join(", "))} → ${escapeHtml((d.main_roads || d.new_roads || []).slice(0, 4).join(" → "))}`;
    case "lane_drift":
      return `lane drift ${escapeHtml(d.side)} (simulated)`;
    case "restriction_alert":
      return `warned: restriction ${escapeHtml(d.restriction)} ahead`;
    default:
      return escapeHtml(e.kind);
  }
}

// Hover tooltip for the bars.
const tip = $("tip");
$("chart").addEventListener("mousemove", (e) => {
  const bar = e.target.closest(".bar");
  if (!bar) return (tip.style.display = "none");
  tip.textContent = bar.dataset.tip;
  tip.style.display = "block";
  tip.style.left = e.clientX + 12 + "px";
  tip.style.top = e.clientY - 30 + "px";
});
$("chart").addEventListener("mouseleave", () => (tip.style.display = "none"));

// Stats (7 days) and the live snapshot come from two endpoints.
let pins = [];
let pinsVersion = "";
let pinsChanged = false;
async function load() {
  try {
    const [stats, live] = await Promise.all([fetch("/api/fleet").then((r) => r.json()), fetch(`/api/state?rv=${pinsVersion}`).then((r) => r.json())]);
    // Pins come only when they changed since the version this page holds.
    if (live.restrictions) {
      pins = live.restrictions;
      pinsVersion = live.rv;
      pinsChanged = true;
    }
    data = { ...stats, trucks_live: live.trucks, restrictions: pins };
    render();
  } catch (e) {
    console.warn(e);
  }
}

// ── manager voice mode ─────────────────────────────────────
function addMsg(text, who) {
  const d = document.createElement("div");
  d.className = `msg ${who}`;
  d.textContent = text;
  $("log").appendChild(d);
  $("log").scrollTop = $("log").scrollHeight;
}

const actions = {
  fleet_filter(p) {
    const all = Object.keys(data?.trucks_live || {});
    filter = { ids: all.length && all.every((id) => p.truck_ids.includes(id)) ? null : p.truck_ids, metric: p.metric, title: p.title };
    focus = null;
    render();
  },
  fleet_focus(p) {
    focus = p.truck_id;
    filter = { ids: [p.truck_id], metric: "km", title: `Truck ${p.truck_id}` };
    render();
  },
  focus_map(p) {
    map.flyTo([p.lat, p.lng], p.zoom || 11, { duration: 1.2 });
  },
  set_language(p) {
    if (p.lang) lang = p.lang;
    renderChips();
  },
};

const agent = new Agent({
  role: "manager",
  truckId: health.trucks[0] || "T1",
  lang,
  onReply: (t) => addMsg(t, "bot"),
  onUser: (t) => addMsg(t, "user"),
  onAction: (c, p) => (actions[c] ? actions[c](p) : console.debug("unknown command", c, p)),
  onStatus: (s, detail) => {
    $("micbtn").classList.toggle("on", s === "live");
    if (s === "health") $("micSub").textContent = detail;
    if (s === "connecting") $("micSub").textContent = "Connecting…";
    if (s === "error") $("micSub").textContent = `Voice failed: ${detail}. Typing still works.`;
    if (s === "live") $("micSub").textContent = "Listening. Tap the mic to end.";
  },
});

function renderChips() {
  $("chips").innerHTML = "";
  for (const t of CHIPS[lang] || CHIPS.en) {
    const b = document.createElement("button");
    b.className = "chip";
    b.textContent = t;
    b.onclick = () => agent.send(t);
    $("chips").appendChild(b);
  }
}

let voiceOn = false;
Agent.voiceAvailable().then((ok) => {
  voiceOn = ok;
  $("micSub").textContent = ok ? "Tap to ask by voice (Voqalize)" : "Voice is off on this server, so replies are text. Tap to have the browser read them aloud.";
});
$("micbtn").onclick = async () => {
  if (!voiceOn) {
    agent.speakAloud = !agent.speakAloud;
    $("micbtn").classList.toggle("on", agent.speakAloud);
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
$("rows").addEventListener("click", (e) => {
  const tr = e.target.closest(".tcard");
  if (tr) actions.fleet_focus({ truck_id: tr.dataset.id });
});
$("detailsBtn").onclick = () => $("details").classList.toggle("show");
$("closeDetails").onclick = () => $("details").classList.remove("show");
$("collapse").onclick = () => {
  const m = $("assistant").classList.toggle("min");
  $("collapse").textContent = m ? "+" : "–";
};
$("reset").onclick = async () => {
  if (!confirmReset()) return;
  await fetch("/api/reset", { method: "POST" });
  load();
};
function confirmReset() {
  // Avoid a blocking dialog: a second click within 3 s confirms.
  const b = $("reset");
  if (b.dataset.armed) {
    delete b.dataset.armed;
    b.textContent = "Reset demo";
    return true;
  }
  b.dataset.armed = "1";
  b.textContent = "Click again to reset";
  setTimeout(() => {
    delete b.dataset.armed;
    b.textContent = "Reset demo";
  }, 3000);
  return false;
}

renderChips();
load().then(() => agent.greet());
setInterval(load, 2000);
