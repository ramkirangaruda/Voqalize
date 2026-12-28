// Fleet desk: "Stops & advice" panel and the owner's live alerts.
//
// Self-contained: it adds nothing to fleet.js. It needs only these elements in fleet.html:
// #stopsBtn, #stopsCount, #stopsPanel (with #closeStops, #stopsBody) and #ownerToasts.
//
// Alerts arrive the moment they are raised over /api/owner/stream (server-sent events), with
// a 20 s poll of /api/owner/notices as a backup; duplicates are dropped by number. A new alert
// shows a card, chimes (high ones), and, if the owner allowed it, a desktop notification.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const SEEN_KEY = "saathi-owner-seen";

const RULE_LABEL = {
  min_stop_min: ["Standing still this long is a stop", "min"],
  stop_radius_m: ["Wobble allowed within one stop", "m"],
  alcohol_radius_m: ["A bar or liquor shop this close counts as near", "m"],
  notify_alcohol: ["Alert me when a truck stops near a bar or liquor shop"],
  notify_alcohol_end: ["…and again when it moves on"],
  long_stop_min: ["An unplanned stop this long is reported", "min"],
  notify_long_stop: ["Alert me about long unplanned stops"],
  notify_ignored_rest: ["Alert me when a driver skips a break Saathi asked for"],
  notify_ignored_speed: ["Alert me when a driver keeps speeding after being told"],
  notify_ignored_avoid: ["Alert me when a truck drives past a restriction Saathi routed around"],
  notify_ignored_route: ["Alert me when a driver leaves the suggested route"],
  rest_after_h: ["Ask for a break after this much driving", "h"],
  rest_counts_min: ["A stop this long counts as a break", "min"],
  rest_grace_min: ["Time the driver has to find a place", "min"],
  rest_repeat_min: ["Ask again after", "min"],
  speed_highway_kmh: ["Truck limit on highways and expressways", "km/h"],
  speed_other_kmh: ["Truck limit on other roads", "km/h"],
  speed_tolerance_kmh: ["Allowance over the limit", "km/h"],
  speed_after_s: ["Over the limit this long before Saathi speaks", "s"],
  speed_grace_s: ["Time to slow down before it counts as ignored", "s"],
  push_phone: ["Also push alerts to my phone (needs OWNER_PUSH_URL on the server)"],
};
const RULE_GROUPS = [
  ["Stops", ["min_stop_min", "stop_radius_m", "alcohol_radius_m", "notify_alcohol", "notify_alcohol_end", "long_stop_min", "notify_long_stop"]],
  ["Advice not followed", ["notify_ignored_rest", "notify_ignored_speed", "notify_ignored_avoid", "notify_ignored_route"]],
  ["Breaks", ["rest_after_h", "rest_counts_min", "rest_grace_min", "rest_repeat_min"]],
  ["Speed", ["speed_highway_kmh", "speed_other_kmh", "speed_tolerance_kmh", "speed_after_s", "speed_grace_s"]],
  ["Where alerts go", ["push_phone"]],
];
const CAT = { alcohol: "Bar / liquor shop", fuel: "Fuel station", food: "Dhaba / restaurant", rest: "Rest area / parking", repair: "Repair shop", toll: "Toll plaza", unknown: "Unknown place" };
const ADVICE = { rest: "Take a break", speed: "Slow down", avoid: "Keep off a restricted road", route: "Suggested route" };
const STATUS = { open: "waiting", followed: "followed", ignored: "not followed", expired: "could not be checked" };

let seen = new Set();
let lastSeq = Number(localStorage.getItem(SEEN_KEY) || 0);
let unread = 0;
let rulesOpen = false;
let timer = null;

function mins(s) {
  const m = Math.max(0, Math.round((s || 0) / 60));
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min`;
}
function when(ts) {
  return ts ? new Date(ts * 1000).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
}
function mapLink(lat, lng) {
  return `<a href="https://www.openstreetmap.org/?mlat=${lat}&mlon=${lng}#map=18/${lat}/${lng}" target="_blank" rel="noopener">map</a>`;
}

// ─── live alerts ─────────────────────────────────────────────────────────────

function chime() {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    [880, 660].forEach((f, i) => {
      const o = ctx.createOscillator();
      const g = ctx.createGain();
      o.frequency.value = f;
      g.gain.setValueAtTime(0.12, ctx.currentTime + i * 0.18);
      g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + i * 0.18 + 0.16);
      o.connect(g).connect(ctx.destination);
      o.start(ctx.currentTime + i * 0.18);
      o.stop(ctx.currentTime + i * 0.18 + 0.17);
    });
  } catch {}
}

function toast(n) {
  const box = $("ownerToasts");
  const el = document.createElement("div");
  el.className = `otoast ${n.severity}`;
  el.innerHTML = `<b>${esc(n.title)}</b><div>${esc(n.body)}</div>`;
  el.onclick = () => {
    el.remove();
    openPanel();
  };
  box.prepend(el);
  while (box.children.length > 3) box.lastChild.remove();
  setTimeout(() => el.remove(), n.severity === "high" ? 30000 : 12000);
}

function onNotice(n, live) {
  if (seen.has(n.seq)) return;
  seen.add(n.seq);
  if (n.seq <= lastSeq) return; // already seen in an earlier visit
  lastSeq = n.seq;
  localStorage.setItem(SEEN_KEY, String(lastSeq));
  if (!live) return;
  unread += 1;
  badge();
  toast(n);
  if (n.severity === "high") chime();
  if (document.hidden && "Notification" in window && Notification.permission === "granted") {
    try {
      new Notification(n.title, { body: n.body, tag: `saathi-${n.seq}` });
    } catch {}
  }
  if ($("stopsPanel").classList.contains("show")) refresh();
}

function badge() {
  $("stopsCount").textContent = unread;
  $("stopsCount").hidden = !unread;
}

function openStream() {
  if (!("EventSource" in window)) return;
  const es = new EventSource(`/api/owner/stream?after=${lastSeq}`);
  es.addEventListener("notice", (e) => {
    try {
      onNotice(JSON.parse(e.data), true);
    } catch {}
  });
}

async function poll() {
  try {
    const { notices } = await fetch(`/api/owner/notices?after=${lastSeq}&limit=20`).then((r) => r.json());
    notices.reverse().forEach((n) => onNotice(n, true));
  } catch {}
}

// ─── the panel ───────────────────────────────────────────────────────────────

function openPanel() {
  $("details")?.classList.remove("show");
  $("signsPanel")?.classList.remove("show");
  $("stopsPanel").classList.add("show");
  unread = 0;
  badge();
  refresh();
  clearInterval(timer);
  timer = setInterval(() => $("stopsPanel").classList.contains("show") && !rulesOpen && refresh(), 15000);
}

function noticeRow(n) {
  return `<div class="orow ${esc(n.severity)}"><div class="ohead"><b>${esc(n.title)}</b><span class="muted small">${when(n.ts)}</span></div>
    <div class="small">${esc(n.body)}</div>${n.detail?.lat ? `<div class="small">${mapLink(n.detail.lat, n.detail.lng)}</div>` : ""}</div>`;
}

function stopRow(s) {
  const tags = [];
  if (s.alcohol && !s.crawl) tags.push(`<span class="otag alc">${esc(s.alcohol.kind)} ${s.alcohol.dist_m} m</span>`);
  if (s.planned) tags.push(`<span class="otag ok">${esc(s.planned_reason)}</span>`);
  else if (s.crawl) tags.push(`<span class="otag">slow traffic</span>`);
  else tags.push(`<span class="otag warn">unplanned</span>`);
  if (s.status === "open") tags.push(`<span class="otag live">stopped now</span>`);
  if (!s.places_known) tags.push(`<span class="otag">place lookup pending</span>`);
  const where = s.category === "unknown" ? CAT.unknown : `${esc(s.place_name || s.place_kind)} <span class="muted">(${esc(s.place_kind)}, ${s.place_dist_m} m)</span>`;
  const near = (s.nearby || []).map((p) => `${esc(p.name || p.kind)} <span class="muted">${esc(p.kind)}, ${p.dist_m} m${p.source === "sample" ? ", sample" : ""}</span>`).join(" · ");
  const rev = s.review
    ? `<span class="otag ok">${esc({ ok: "OK", explained: "Explained", follow_up: "Follow up" }[s.review] || s.review)}</span> ${esc(s.review_note)}`
    : `<span class="orev"><input data-note placeholder="Note (optional)" maxlength="300" /><button class="btn sm" data-stop="${esc(s.id)}" data-v="ok">OK</button><button class="btn sm" data-stop="${esc(s.id)}" data-v="explained">Explained</button><button class="btn sm" data-stop="${esc(s.id)}" data-v="follow_up">Follow up</button></span>`;
  return `<div class="orow"><div class="ohead"><b>${esc(s.truck_id)} · ${esc(s.driver)}</b><span class="muted small">${when(s.started_at)} · ${mins(s.duration_s)}</span></div>
    <div class="small">${where} ${tags.join(" ")} ${mapLink(s.lat, s.lng)}</div>
    ${near ? `<div class="small muted">Nearby: ${near}</div>` : ""}
    <div class="small">${rev}</div></div>`;
}

function adviceRow(a) {
  return `<div class="orow"><div class="ohead"><b>${esc(a.truck_id)} · ${esc(ADVICE[a.kind] || a.kind)}</b><span class="ostat ${esc(a.status)}">${esc(STATUS[a.status] || a.status)}</span></div>
    <div class="small">${esc(a.text)}</div>${a.outcome ? `<div class="small muted">${esc(a.outcome)}</div>` : ""}
    <div class="small muted">${when(a.issued_at)}</div></div>`;
}

function summaryRow(sum) {
  const t = Object.entries(sum.trucks || {});
  if (!t.length) return `<p class="muted small">No stops or advice in the last ${sum.days} days.</p>`;
  return `<table class="osum"><tr><th></th><th>Stops</th><th>Near a bar or liquor shop</th><th>Unplanned</th><th>Advice followed</th><th>Not followed</th></tr>${t
    .map(([id, p]) => `<tr><td><b>${esc(id)}</b></td><td>${p.stops} (${mins(p.stopped_min * 60)})</td><td>${p.near_alcohol}</td><td>${p.unplanned}</td><td>${p.followed}</td><td>${p.ignored}</td></tr>`)
    .join("")}</table>`;
}

async function refresh() {
  const [n, s, a, sum, st] = await Promise.all(
    ["/api/owner/notices?limit=30", "/api/owner/stops?limit=40", "/api/owner/advice?limit=40", "/api/owner/summary", "/api/owner/status"].map((u) =>
      fetch(u).then((r) => r.json()).catch(() => ({})),
    ),
  );
  if (rulesOpen) return;
  const places = st.places || {};
  const notifyBtn = "Notification" in window && Notification.permission === "default" ? `<button class="btn sm" id="allowNotify">Allow desktop alerts</button>` : "";
  $("stopsBody").innerHTML = `
    <div class="small muted obar">${summaryRow(sum)}</div>
    <div class="ocols">
      <div><h3>Alerts</h3>${(n.notices || []).map(noticeRow).join("") || '<p class="muted small">None yet.</p>'}</div>
      <div><h3>Stops during trips</h3>${(s.stops || []).map(stopRow).join("") || '<p class="muted small">No stops yet.</p>'}</div>
      <div><h3>Advice to drivers</h3>${(a.advice || []).map(adviceRow).join("") || '<p class="muted small">No advice given yet.</p>'}</div>
    </div>
    <p class="muted small">Places from OpenStreetMap (© OpenStreetMap contributors, ODbL): ${places.places ?? 0} places in ${places.squares ?? 0} map squares${places.online ? "" : ", lookups off"}${places.waiting ? `, ${places.waiting} squares waiting` : ""}.
    Many bars, liquor shops and dhabas are not on the map, and some that are have closed. <b>A stop near a place is not proof of going in</b>: talk to the driver before acting.
    Phone push: ${st.push_phone ? "on" : "off (set OWNER_PUSH_URL)"}. ${notifyBtn}</p>`;
  $("allowNotify")?.addEventListener("click", () => Notification.requestPermission().then(refresh));
}

async function showRules() {
  rulesOpen = true;
  const { rules, spec } = await fetch("/api/owner/rules").then((r) => r.json());
  const row = (k) => {
    const [label, unit] = RULE_LABEL[k] || [k];
    if (spec[k].type === "bool") return `<label class="orule"><input type="checkbox" name="${k}" ${rules[k] ? "checked" : ""}/> ${esc(label)}</label>`;
    return `<label class="orule">${esc(label)} <input type="number" name="${k}" value="${rules[k]}" min="${spec[k].min}" max="${spec[k].max}" step="any" /> ${unit || ""}</label>`;
  };
  const used = new Set(RULE_GROUPS.flatMap(([, keys]) => keys));
  const groups = [...RULE_GROUPS, ["Other", Object.keys(spec).filter((k) => !used.has(k))]].filter(([, keys]) => keys.some((k) => k in spec));
  const html = groups.map(([title, keys]) => `<fieldset><legend>${esc(title)}</legend>${keys.filter((k) => k in spec).map(row).join("")}</fieldset>`);
  $("stopsBody").innerHTML = `<form id="rulesForm"><div class="orules">${html.join("")}</div>
    <p class="muted small">Defaults follow the Motor Transport Workers Act, 1961 (a half-hour rest within five hours of work) and the April 2018 MoRTH speed notification for goods vehicles (80 km/h on expressways and four-lane highways, 60 elsewhere). Your state may set lower limits.</p>
    <button class="btn primary">Save rules</button> <button class="btn" type="button" id="rulesCancel">Cancel</button></form>`;
  $("rulesCancel").onclick = () => {
    rulesOpen = false;
    refresh();
  };
  $("rulesForm").onsubmit = async (e) => {
    e.preventDefault();
    const body = {};
    for (const el of e.target.querySelectorAll("input")) body[el.name] = el.type === "checkbox" ? el.checked : Number(el.value);
    await fetch("/api/owner/rules", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    rulesOpen = false;
    refresh();
  };
}

$("stopsBtn").onclick = () => ($("stopsPanel").classList.contains("show") ? $("stopsPanel").classList.remove("show") : openPanel());
$("closeStops").onclick = () => $("stopsPanel").classList.remove("show");
$("rulesBtn").onclick = () => (rulesOpen ? ((rulesOpen = false), refresh()) : showRules());
// The other drawers close this one (fleet.js does not know about it).
for (const id of ["detailsBtn", "signsBtn"]) $(id)?.addEventListener("click", () => $("stopsPanel").classList.remove("show"));
$("stopsBody").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-stop]");
  if (!b) return;
  const note = b.parentElement.querySelector("[data-note]")?.value || "";
  b.disabled = true;
  await fetch(`/api/owner/stops/${encodeURIComponent(b.dataset.stop)}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ verdict: b.dataset.v, note }),
  }).catch(() => {});
  refresh();
});

// Alerts raised while the page was closed count as unread once.
fetch(`/api/owner/notices?after=${lastSeq}&limit=50`)
  .then((r) => r.json())
  .then(({ notices }) => {
    unread = notices.length;
    notices.forEach((n) => seen.add(n.seq));
    if (notices.length) {
      lastSeq = Math.max(lastSeq, ...notices.map((n) => n.seq));
      localStorage.setItem(SEEN_KEY, String(lastSeq));
    }
    badge();
  })
  .catch(() => {})
  .finally(() => {
    openStream();
    setInterval(poll, 20000);
  });
