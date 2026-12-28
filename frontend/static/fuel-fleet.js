// Fuel on the fleet desk: owner alerts when fuel does not add up (with the photos behind them),
// each truck's last gauge level and trip checks, the estimate for the trip it is on, and the
// owner's settings (diesel price, tank sizes, mileage). Self-contained: it adds its own header
// button and panel to the page and only talks to /api/fuel/... .

import { TRUCK_COLORS as COLORS } from "./map.js?v=8";

const $ = (id) => document.getElementById(id);
const fmt = new Intl.NumberFormat("en-IN");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const VERDICT = { ok: "Adds up", watch: "Look at it", flag: "Doesn't add up", unknown: "Can't tell", open: "Waiting" };
const when = (ts) => new Date(ts * 1000).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

const css = document.createElement("link");
css.rel = "stylesheet";
css.href = "/static/fuel.css?v=8";
document.head.appendChild(css);

const btn = document.createElement("button");
btn.className = "btn";
btn.id = "fuelBtn";
btn.title = "Fuel photos, refuels and checks";
btn.innerHTML = `⛽ Fuel <span class="cnt fuelcnt" id="fuelCount" hidden></span>`;
const anchor = $("detailsBtn");
anchor ? anchor.before(btn) : document.querySelector("header.top")?.appendChild(btn);

const panel = document.createElement("section");
panel.className = "card drawer";
panel.id = "fuelPanel";
panel.innerHTML = `<div class="rowhead"><b>Fuel checks</b><button class="round sm" id="closeFuel">✕</button></div>
<p class="muted small">Drivers photograph the fuel gauge before and after each trip and log each refuel with the pump bill.
Saathi compares what was used with what the trip should take and tells you when it doesn't add up.
<b>How sure:</b> a gauge photo is good to about a tenth of the tank, so gauge checks catch big losses only;
full tank to full tank is good to a few litres. Estimates use assumed mileage until a truck has three full-tank fills.</p>
<div class="fp-cols"><div><h3>Alerts</h3><div id="fpAlerts"></div></div><div><h3>Trucks</h3><div id="fpTrucks"></div></div></div>
<h3>Settings</h3><div class="fp-settings" id="fpSettings"></div><div class="small muted" id="fpSetNote"></div>`;
document.body.appendChild(panel);

let data = null;
let lastSeen = Number(localStorage.getItem("saathi-fuel-seen") || 0);

function photos(ids) {
  return ids && ids.length ? `<div class="fp-photos">${ids.slice(0, 4).map((p) => `<img loading="lazy" data-zoom src="/api/fuel/photos/${encodeURIComponent(p)}" alt="Fuel photo" />`).join("")}</div>` : "";
}

function alertCard(a) {
  const d = a.detail || {};
  const lines = (d.flags || []).map((f) => `<div>• ${esc(f.text)}</div>`).join("");
  const done = a.status !== "open";
  return `<div class="fp-alert ${a.severity}${done ? " done" : ""}">
    <div class="body">
      <div><span class="fp-sev ${a.severity}">${a.severity === "flag" ? "Check" : "Look"}</span><b>${esc(a.title)}</b>${a.sample ? '<span class="fp-sample">sample</span>' : ""}</div>
      <div class="muted small">${esc(a.driver || "")} · ${when(a.ts)}${done ? ` · marked ${esc(a.status)}${a.note ? `: ${esc(a.note)}` : ""}` : ""}</div>
      ${d.explain ? `<div>${esc(d.explain)}</div>` : ""}${lines}
      ${d.expected_l != null ? `<div class="fp-why">Expected ${fmt.format(Math.round(d.expected_l))} L · used ${fmt.format(Math.round(d.actual_l))} L · allowance ±${Math.round(d.allowed_l)} L</div>` : ""}
      ${photos(d.photos)}
      ${done ? `<div class="acts"><button class="btn sm" data-alert="${a.id}" data-st="open">Reopen</button></div>`
        : `<div class="acts"><input data-note placeholder="Note (optional)" /><button class="btn sm" data-alert="${a.id}" data-st="explained">Explained</button><button class="btn sm" data-alert="${a.id}" data-st="ok">Looks fine</button></div>`}
    </div></div>`;
}

function truckCard(t) {
  const e = t.estimate;
  const last = t.last;
  const trips = t.trips.slice(0, 4).map((tr) => {
    const d = tr.detail || {};
    const what = tr.method === "fill_to_fill" ? "full → full" : "trip";
    const nums = tr.actual_l != null ? ` ${fmt.format(Math.round(d.expected_l ?? 0))} L expected, ${fmt.format(Math.round(tr.actual_l))} L used` : (d.missing || []).length ? ` ${esc(d.missing.join(", "))}` : "";
    return `<div><span class="fp-sev ${tr.verdict}">${VERDICT[tr.verdict] || tr.verdict}</span><span>${when(tr.started)} ${what}${tr.driven_km ? `, ${Math.round(tr.driven_km)} km` : ""}:${nums}</span>${tr.sample ? '<span class="fp-sample">sample</span>' : ""}</div>`;
  }).join("");
  const lr = t.learned || {};
  return `<div class="fp-truck">
    <div class="hd"><span class="dot" style="background:${COLORS[t.id] || "#888"}"></span><b>${t.id} · ${esc(t.driver)}</b><span class="muted small">${esc(t.plate)} · ${t.tank_l} L tank</span></div>
    <div>${last ? `Last gauge <b>${esc(last.label)}</b> (~${fmt.format(Math.round(last.level_l))} L) at ${when(last.ts)}${last.sample ? '<span class="fp-sample">sample</span>' : ""}` : '<span class="muted">No fuel photo yet</span>'}</div>
    ${last ? photos(last.photos) : ""}
    ${e ? `<div>${t.status === "idle" || t.status === "arrived" ? "Next trip" : "Rest of this trip"}: about <b>${fmt.format(Math.round(e.litres))} L</b> (${Math.round(e.low)}–${Math.round(e.high)}) · ₹${fmt.format(e.fuel_inr)} diesel${e.toll_inr ? ` + ₹${fmt.format(e.toll_inr)} tolls` : ""}${e.climb_m ? ` · climbs ${e.climb_m} m` : ""}</div>
      <div class="fp-why" title="${esc((e.why || []).join("\n"))}">${esc((e.why || []).slice(0, 2).join(" · "))}</div>` : ""}
    <div class="fp-why">Mileage: rated ${t.rated_kmpl} km/l${lr.fills >= 3 ? `, learned ${(t.rated_kmpl / lr.factor).toFixed(2)} km/l from ${lr.fills} full tanks` : `, ${lr.fills || 0} of 3 full-tank fills logged to learn its own`}${t.without_photo ? ` · ${t.without_photo} trip${t.without_photo > 1 ? "s" : ""} started without a fuel photo` : ""}</div>
    <div class="fp-trips">${trips || '<span class="muted small">No trip fuel checks yet</span>'}</div>
    ${t.logs.length ? `<div class="fp-why">Last 14 days: ${t.logs.filter((l) => l.kind === "gauge").length} gauge checks (${t.logs.filter((l) => l.kind === "gauge" && !l.photos.length).length} without a photo), ${t.logs.filter((l) => l.kind === "refuel").length} refuels, ${fmt.format(Math.round(t.logs.reduce((s, l) => s + (l.litres || 0), 0)))} L bought</div>` : ""}
  </div>`;
}

function settingsForm(s) {
  const p = s.price;
  const rows = Object.entries(s.trucks).map(([id, t]) => `<label>${id} tank L<input data-truck="${id}" data-k="tank_l" type="number" value="${t.tank_l}" /></label><label>${id} km/l<input data-truck="${id}" data-k="rated_kmpl" type="number" step="0.1" value="${t.rated_kmpl}" /></label>`).join("");
  $("fpSettings").innerHTML = `<label>Diesel ₹/L<input id="fpPrice" type="number" step="0.01" value="${p.inr_l}" /></label>${rows}<button class="btn primary" id="fpSave">Save</button>`;
  $("fpSetNote").innerHTML = `${p.source === "owner" ? `Price set ${when(p.set_at)}.` : "Price is the default; set today's price from your pump."}
    ${p.last_paid ? ` Last bill: ₹${p.last_paid.inr_l}/L${p.last_paid.station ? ` at ${esc(p.last_paid.station)}` : ""}.` : ""}
    There is no free official live diesel price feed, so the price is yours to set.
    Gauge reading by photo: ${s.photo_reader ? "on (free vision model)" : "off (no free model key set): drivers set the level by hand, photos are still kept"}.
    Climb from free elevation tiles: ${s.elevation ? "on" : "off"}.`;
  $("fpSave").onclick = async () => {
    const trucks = {};
    $("fpSettings").querySelectorAll("[data-truck]").forEach((i) => ((trucks[i.dataset.truck] ||= {})[i.dataset.k] = parseFloat(i.value)));
    const r = await fetch("/api/fuel/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ price_inr_l: parseFloat($("fpPrice").value), trucks }) });
    $("fpSetNote").textContent = r.ok ? "Saved." : `Not saved: ${(await r.json().catch(() => ({}))).detail || r.status}`;
    if (r.ok) load();
  };
}

function render() {
  if (!data) return;
  const open = data.alerts.filter((a) => a.status === "open");
  $("fuelCount").hidden = !open.length;
  $("fuelCount").textContent = open.length;
  if (!panel.classList.contains("show")) return;
  if (panel.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return; // don't wipe what is being typed
  const sorted = [...open, ...data.alerts.filter((a) => a.status !== "open")];
  $("fpAlerts").innerHTML = sorted.length ? sorted.map(alertCard).join("") : '<div class="muted small">Nothing to check. Fuel adds up on every logged trip.</div>';
  $("fpTrucks").innerHTML = Object.values(data.trucks).map(truckCard).join("");
  settingsForm(data.settings);
}

function toast(a) {
  const d = document.createElement("div");
  d.className = "fp-toast";
  d.textContent = `⛽ ${a.title}`;
  d.onclick = () => (d.remove(), openPanel());
  document.body.appendChild(d);
  setTimeout(() => d.remove(), 9000);
  if (globalThis.Notification?.permission === "granted") {
    try {
      new Notification("Highway Saathi · fuel", { body: a.title, icon: "/static/favicon.svg", tag: `fuel-${a.id}` });
    } catch {}
  }
}

async function load() {
  try {
    data = await (await fetch("/api/fuel/fleet")).json();
  } catch {
    return;
  }
  const fresh = data.alerts.filter((a) => a.status === "open" && a.id > lastSeen && !a.sample);
  if (lastSeen) fresh.slice(0, 2).forEach(toast);
  const top = Math.max(lastSeen, ...data.alerts.map((a) => a.id));
  if (top !== lastSeen) localStorage.setItem("saathi-fuel-seen", String((lastSeen = top)));
  render();
}

function openPanel() {
  document.querySelectorAll(".card.drawer.show").forEach((p) => p !== panel && p.classList.remove("show"));
  panel.classList.add("show");
  if (globalThis.Notification?.permission === "default") Notification.requestPermission().catch(() => {});
  render();
}
btn.onclick = () => (panel.classList.contains("show") ? panel.classList.remove("show") : openPanel());
$("closeFuel").onclick = () => panel.classList.remove("show");
panel.addEventListener("click", async (e) => {
  const z = e.target.closest("[data-zoom]");
  if (z) {
    const o = document.createElement("div");
    o.className = "fp-zoom";
    o.innerHTML = `<img src="${z.src}" alt="Fuel photo" />`;
    o.onclick = () => o.remove();
    document.body.appendChild(o);
    return;
  }
  const b = e.target.closest("[data-alert]");
  if (!b) return;
  const note = b.closest(".acts")?.querySelector("[data-note]")?.value || "";
  await fetch(`/api/fuel/alerts/${b.dataset.alert}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: b.dataset.st, note }) }).catch(() => {});
  document.activeElement?.blur();
  load();
});
// Other panels close this one when they open.
for (const id of ["detailsBtn", "signsBtn"]) $(id)?.addEventListener("click", () => panel.classList.remove("show"));
if (new URLSearchParams(location.search).get("panel") === "fuel") openPanel();
load();
setInterval(load, 15000);
