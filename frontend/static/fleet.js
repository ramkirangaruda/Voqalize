import { Agent } from "./agent.js?v=8";
import { TRUCK_COLORS, blocksTruck, drawNetwork, escapeHtml, fanOutTrucks, HazardPins, makeMap, truckMarker } from "./map.js?v=8";

const $ = (id) => document.getElementById(id);
const qs = new URLSearchParams(location.search);
let lang = ["hi", "en", "ta", "kn"].includes(qs.get("lang")) ? qs.get("lang") : "en";
$("lang").value = lang;
$("lang").onchange = (e) => (location.search = `?lang=${e.target.value}`);

const CHIPS = {
  en: ["Give me the summary", "Which trucks had warnings?", "Fuel cost?", "Where are the trucks?", "What did drivers report?", "Where did the drivers eat?", "How is Ramesh doing?", "Show all"],
  hi: ["सारांश बताओ", "किन ट्रकों को चेतावनी मिली?", "डीज़ल कितना लगा?", "ट्रक कहाँ हैं?", "ड्राइवरों ने क्या रिपोर्ट किया?", "ड्राइवरों ने खाना कहाँ खाया?", "रमेश का हाल बताओ", "सब दिखाओ"],
  ta: ["சுருக்கம் சொல்லு", "எந்த லாரிக்கு எச்சரிக்கை?", "டீசல் செலவு?", "லாரிகள் எங்கே?", "டிரைவர் புகார்கள்?", "டிரைவர்கள் எங்கே சாப்பிட்டார்கள்?", "முருகன் எப்படி?", "எல்லா லாரிகள்"],
  kn: ["ಸಾರಾಂಶ ಹೇಳಿ", "ಯಾವ ಲಾರಿಗಳಿಗೆ ಎಚ್ಚರಿಕೆ ಬಂತು?", "ಡೀಸೆಲ್ ಖರ್ಚು ಎಷ್ಟು?", "ಲಾರಿಗಳು ಎಲ್ಲಿವೆ?", "ಚಾಲಕರು ಏನು ವರದಿ ಮಾಡಿದ್ದಾರೆ?", "ಚಾಲಕರು ಎಲ್ಲಿ ಊಟ ಮಾಡಿದರು?", "ಮಂಜುನಾಥ್ ಹೇಗಿದ್ದಾರೆ?", "ಎಲ್ಲವನ್ನೂ ತೋರಿಸಿ"],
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
const hazards = new HazardPins(map, { blocks: (r) => !r.unverified && Object.values(data?.trucks_live || {}).some((t) => blocksTruck(r, t)) });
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
    case "sign_confirm":
      return `confirmed a street-photo <b>${escapeHtml(SIGN_KIND[d.kind] || d.kind)}</b> sign${d.value != null ? ` (${d.value})` : ""}`;
    case "sign_dismiss":
      return `said a street-photo ${escapeHtml(SIGN_KIND[d.kind] || d.kind)} sign is not there`;
    case "sign_value":
      return `added the number on a confirmed sign: ${escapeHtml(String(d.value))}`;
    case "fuel_gauge":
      return `fuel gauge ${escapeHtml(d.level || "")}${d.photo ? " (photo)" : " (typed, no photo)"}`;
    case "fuel_refuel":
      return `refuelled ${escapeHtml(String(d.litres))} L`;
    case "fuel_alert":
      return `<b>fuel check:</b> ${escapeHtml(d.title || d.code)}`;
    case "id_check":
    case "id_review":
    case "id_consent":
    case "id_enrol":
      return `🪪 ${escapeHtml(d.text || e.kind)}`;
    case "food_stop":
      return `stopped to eat at <b>${escapeHtml(d.name || "")}</b>, ${Math.round(d.minutes || 0)} min`;
    case "food_rating":
      return `rated <b>${escapeHtml(d.name || "")}</b>${d.stars ? ` ${"★".repeat(d.stars)}` : ""}${d.price_inr ? ` · meal ₹${d.price_inr}` : ""}${d.parking === true ? " · truck parking" : d.parking === false ? " · no truck parking" : ""}`;
    case "food_place_added":
      return `added a place to eat: <b>${escapeHtml(d.name || "")}</b>`;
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
      pins = [...live.restrictions, ...(live.signs || []).map((x) => ({ ...x, unverified: true }))];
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
$("detailsBtn").onclick = () => {
  $("signsPanel").classList.remove("show");
  $("foodPanel").classList.remove("show");
  $("details").classList.toggle("show");
};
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

// ── street-photo signs (Mapillary) ─────────────────────────────────────────
const SIGN_KIND = { low_clearance: "Height limit", weight_limit: "Weight limit", axle_limit: "Axle limit", no_entry: "No trucks" };
const UNIT = { low_clearance: "m", weight_limit: "t", axle_limit: "t" };
const STATE = { off: "check off", checking: "checking street photos…", paused: "paused", done: "checked" };
let signs = null;
let renderedSigns = "";
const thumbs = new Set(); // photos already asked for (each costs the server a Mapillary lookup)

function seen(ts) {
  return ts ? new Date(ts * 1000).toLocaleDateString("en-IN", { month: "short", year: "numeric" }) : "unknown";
}

function signCard(x) {
  const unit = UNIT[x.kind];
  const showThumb = x.has_photo && (thumbs.has(x.id) || thumbs.size < 12);
  if (showThumb) thumbs.add(x.id);
  const img = showThumb
    ? `<img loading="lazy" alt="Street photo of the sign" src="/api/signs/${encodeURIComponent(x.id)}/photo" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'nophoto',textContent:'📷'}))" />`
    : `<div class="nophoto">📷</div>`;
  const where = x.on
    .map((o) => `<span class="dot" style="background:${TRUCK_COLORS[o.truck]}"></span>${o.truck} ${o.current ? `${o.km} km ahead` : "(a route choice)"}`)
    .join(" · ");
  return `<div class="sgn signrow" data-lat="${x.lat}" data-lng="${x.lng}">
    ${img}
    <div class="body">
      <div><span class="utag">Unverified</span> <b>${escapeHtml(SIGN_KIND[x.kind] || x.kind)} sign</b>${x.warning_sign ? ' <span class="muted small">(warning sign, the limit is usually a little further on)</span>' : ""}</div>
      <div class="small where">${where}</div>
      <div class="muted small">Photo last seen ${escapeHtml(seen(x.last_seen))} · <code>${escapeHtml(x.sign)}</code></div>
      <div class="acts">
        ${x.photo ? `<a class="btn" href="${escapeHtml(x.photo)}" target="_blank" rel="noopener">Open photo</a>` : ""}
        <button class="btn" data-fly>Show on map</button>
        ${unit ? `<input data-sign-value type="number" step="0.1" min="1" max="80" placeholder="${unit} on sign" />` : ""}
        <button class="btn primary" data-sign="${escapeHtml(x.id)}" data-ok="1">Confirm</button>
        <button class="btn" data-sign="${escapeHtml(x.id)}" data-ok="0">Dismiss</button>
      </div>
    </div>
  </div>`;
}

function renderSigns(force = false) {
  if (!signs) return;
  const st = signs.status;
  const total = signs.signs.length;
  $("signsCount").hidden = !total;
  $("signsCount").textContent = total;
  if (!$("signsPanel").classList.contains("show")) return;
  $("signsStatus").innerHTML = st.enabled
    ? `Mapillary check on · ${st.tiles_cached} map tiles checked · ${st.truck_signs} truck-relevant signs found in them · today ${st.used_today.tiles}/${st.budget.tiles} tiles` +
      (st.paused_for_s ? ` · <b>paused ${Math.ceil(st.paused_for_s / 60)} min</b>${st.last_error ? ` (${escapeHtml(st.last_error)})` : ""}` : "")
    : `<b>The street-photo check is off</b> (${escapeHtml(st.why_off || "")}). Add a free Mapillary token as <code>MAPILLARY_TOKEN</code> on the server.`;
  // Rebuild the list only when it changed, and never under someone typing a number into it.
  const sig = JSON.stringify([signs.signs, signs.trucks, signs.decided]);
  const busy = [...$("signsPanel").querySelectorAll("input")].some((i) => i.value || i === document.activeElement);
  if (!force && (sig === renderedSigns || busy)) return;
  renderedSigns = sig;
  const heads = Object.entries(signs.trucks)
    .map(([tid, t]) => `<span class="sghead"><span class="dot" style="background:${TRUCK_COLORS[tid]}"></span><b>${tid}</b> <span class="muted small">${escapeHtml(STATE[t.state] || t.state)} · ${t.count} unverified${t.explained ? ` · ${t.explained} match what we know` : ""}</span></span>`)
    .join("");
  $("signsList").innerHTML = `<div class="sgheads">${heads}</div>` + (signs.signs.length ? signs.signs.map(signCard).join("") : '<div class="muted small">No unverified signs on the trucks\' routes.</div>');
  $("signsDecided").innerHTML = signs.decided.length
    ? signs.decided
        .map((x) => {
          const who = x.decided_by === "fleet" || !x.decided_by ? "the fleet desk" : x.decided_by;
          const what = x.status === "confirmed" ? `Confirmed by ${escapeHtml(who)}` : `Dismissed by ${escapeHtml(who)}`;
          const undo = x.status === "dismissed" ? ` <button class="btn sm" data-reopen="${escapeHtml(x.id)}">Undo</button>` : "";
          const addValue = x.status === "confirmed" && UNIT[x.kind]
            ? ` <span class="signrow"><input data-sign-value type="number" step="0.1" placeholder="${UNIT[x.kind]}" /><button class="btn sm" data-sign="${escapeHtml(x.id)}" data-ok="1">Set number</button></span>`
            : "";
          return `<div class="small">${escapeHtml(SIGN_KIND[x.kind] || x.kind)} sign · ${what} · ${new Date(x.decided_at * 1000).toLocaleString("en-IN")}${undo}${addValue}</div>`;
        })
        .join("")
    : '<div class="muted small">Nothing confirmed or dismissed yet.</div>';
}

async function loadSigns(force = false) {
  try {
    signs = await (await fetch("/api/signs")).json();
    renderSigns(force);
  } catch {}
}
$("signsBtn").onclick = () => {
  $("details").classList.remove("show");
  $("foodPanel").classList.remove("show");
  $("signsPanel").classList.toggle("show");
  renderSigns(true);
};
$("closeSigns").onclick = () => $("signsPanel").classList.remove("show");
$("signsPanel").addEventListener("click", async (e) => {
  const fly = e.target.closest("[data-fly]");
  if (fly) {
    const c = fly.closest(".sgn");
    map.flyTo([+c.dataset.lat, +c.dataset.lng], 16, { duration: 1.2 });
    return;
  }
  const re = e.target.closest("[data-reopen]");
  if (re) {
    re.disabled = true;
    await fetch(`/api/signs/${encodeURIComponent(re.dataset.reopen)}/reopen`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ by: "fleet" }) }).catch(() => {});
    loadSigns(true);
    load();
  }
});
document.addEventListener("sign-decided", () => {
  loadSigns(true);
  load();
});

// ── food stops (app/food.py) ───────────────────────────────────────────────
const MEAL = { breakfast: "Breakfast", lunch: "Lunch", dinner: "Dinner", break: "Tea break" };
const PARK = { drivers_yes: "truck parking (drivers say)", mapped: "truck parking", near: "truck park next door", fuel: "by a fuel pump", likely: "highway dhaba, usually room", drivers_no: "no truck parking (drivers say)", "": "parking not known" };
const PRICE = { cheap: "cheap (guess)", mid: "price not known", costly: "chain, costs more" };
let foodData = null;
let foodSig = "";
const foodLayer = L.layerGroup().addTo(map);

function foodFacts(v) {
  return [v.price_inr ? `meal ~₹${v.price_inr}` : PRICE[v.price] || "", v.stars ? `★ ${v.stars} (${v.ratings})` : "no ratings yet", PARK[v.parking] ?? "", v.diet === "veg_only" ? "pure veg" : v.diet === "nonveg" ? "non-veg" : ""]
    .filter(Boolean)
    .join(" · ");
}

function renderFood() {
  if (!foodData) return;
  const st = foodData.status;
  const n = foodData.visits.length;
  $("foodCount").hidden = !n;
  $("foodCount").textContent = n;
  if (!$("foodPanel").classList.contains("show")) return;
  const sig = JSON.stringify([foodData.trucks, foodData.visits, foodData.rated]);
  if (sig === foodSig) return;
  foodSig = sig;
  $("foodStatus").innerHTML =
    st.data === "loaded"
      ? `${fmt.format(st.places)} places to eat from OpenStreetMap (${escapeHtml(st.fetched || "")})${st.driver_added ? ` + ${st.driver_added} added by drivers` : ""} · ${st.ratings} driver ratings`
      : `<b>No OpenStreetMap food data on this server</b> (run <code>python tools/build_food.py</code>, or the "Build road data" workflow). Only driver-added places: ${st.driver_added}.`;
  $("foodTrucks").innerHTML = Object.entries(foodData.trucks)
    .map(([tid, t]) => {
      const meal = t.meal
        ? `<div class="fmeal"><b>${escapeHtml(MEAL[t.meal.meal] || "")}:</b> ${escapeHtml(t.meal.name)} · ${t.meal.km} km · ~${escapeHtml(t.meal.eta)} · ${escapeHtml(foodFacts(t.meal))}</div>`
        : `<div class="muted small">No meal stop on this trip${t.good ? "" : " (no good place found on the route)"}.</div>`;
      const list = t.stops
        .filter((v) => v.good)
        .slice(0, 4)
        .map((v) => `<div class="small fstop" data-lat="${v.lat}" data-lng="${v.lng}">🍛 <b>${escapeHtml(v.name)}</b> · ${v.km} km · ${escapeHtml(foodFacts(v))}</div>`)
        .join("");
      return `<div class="ftruck"><div><span class="dot" style="background:${TRUCK_COLORS[tid]}"></span><b>${tid}</b> ${escapeHtml(t.driver)} <span class="muted small">· ${escapeHtml(t.status)} · eats ${escapeHtml(t.diet === "veg" ? "veg" : t.diet === "nonveg" ? "non-veg" : "anything")} · ${t.good} good ${t.good === 1 ? "stop" : "stops"}</span></div>${meal}${list}</div>`;
    })
    .join("");
  $("foodVisits").innerHTML = foodData.visits.length
    ? foodData.visits
        .map((v) => `<div class="small fstop" data-lat="${v.lat}" data-lng="${v.lng}"><span class="dot" style="background:${TRUCK_COLORS[v.truck_id]}"></span><b>${escapeHtml(v.truck_id)}</b> at ${escapeHtml(v.name)} · ${Math.round(v.minutes)} min · ${new Date(v.arrived * 1000).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}${v.rated ? " · rated" : ""}</div>`)
        .join("")
    : '<div class="muted small">No food stops yet. A stop of 10 minutes or more at a place to eat shows here.</div>';
  $("foodRated").innerHTML = foodData.rated.length
    ? foodData.rated.map((v) => `<div class="small fstop" data-lat="${v.lat}" data-lng="${v.lng}">${escapeHtml(v.name)}${v.source === "driver" ? ' <span class="muted">(added by a driver)</span>' : ""} · ${escapeHtml(foodFacts(v))}</div>`).join("")
    : '<div class="muted small">No ratings yet. Drivers rate a place by voice after a stop, or with a tap.</div>';
  foodLayer.clearLayers();
  for (const v of foodData.visits) {
    if (v.lat == null) continue;
    L.circleMarker([v.lat, v.lng], { radius: 6, color: "#e8710a", weight: 2, fillColor: "#fff4e5", fillOpacity: 1 })
      .bindTooltip(`${v.truck_id} ate at ${v.name} (${Math.round(v.minutes)} min)`)
      .addTo(foodLayer);
  }
}

async function loadFood() {
  try {
    foodData = await (await fetch("/api/food")).json();
    renderFood();
  } catch {}
}
$("foodBtn").onclick = () => {
  $("details").classList.remove("show");
  $("signsPanel").classList.remove("show");
  $("foodPanel").classList.toggle("show");
  foodSig = "";
  renderFood();
};
$("closeFood").onclick = () => $("foodPanel").classList.remove("show");
$("foodPanel").addEventListener("click", (e) => {
  const row = e.target.closest(".fstop");
  if (row && row.dataset.lat && row.dataset.lat !== "null") map.flyTo([+row.dataset.lat, +row.dataset.lng], 16, { duration: 1.2 });
});

renderChips();
load().then(() => agent.greet());
loadFood();
setInterval(loadFood, 10000);
loadSigns();
setInterval(loadSigns, 6000);
setInterval(load, 2000);

// One bottom panel at a time: every panel (details, signs, stops, food, chalans, fuel, driver
// checks) is a .card.drawer in the same place, so opening one closes whichever was open.
{
  const open = new Set([...document.querySelectorAll(".card.drawer.show")]);
  new MutationObserver((changes) => {
    for (const c of changes) {
      const el = c.target;
      if (!el.classList.contains("drawer")) continue;
      if (el.classList.contains("show") && !open.has(el)) {
        open.add(el);
        for (const other of [...open]) if (other !== el) { open.delete(other); other.classList.remove("show"); }
      } else if (!el.classList.contains("show")) open.delete(el);
    }
  }).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["class"] });
}

