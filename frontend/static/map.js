// Shared map helpers (Leaflet on CARTO dark tiles, OpenStreetMap data).
/* global L */

export const TRUCK_COLORS = { T1: "#338ced", T2: "#e76624", T3: "#00a888", T4: "#b45fd3" };

export const HAZARD_ICON = {
  low_clearance: "🌉",
  weight_limit: "⚖️",
  road_closed: "⛔",
  no_entry: "🚫",
  axle_limit: "⚖️",
  timed_ban: "🕙",
  police_check: "👮",
  accident: "💥",
  pothole: "🕳️",
  construction: "🚧",
  waterlogging: "🌊",
};

export const HAZARD_LABEL = {
  low_clearance: "Low bridge / underpass",
  weight_limit: "Weight limit",
  road_closed: "Road closed",
  no_entry: "No entry for trucks",
  axle_limit: "Axle load limit",
  timed_ban: "Truck ban at set hours",
  police_check: "Police check",
  accident: "Accident",
  pothole: "Potholes",
  construction: "Construction",
  waterlogging: "Waterlogging",
};

export function makeMap(el) {
  const map = L.map(el, { zoomControl: true, attributionControl: true }).setView([28.62, 77.02], 10);
  // Standard OpenStreetMap tiles: no key needed. Fine for a demo; for real traffic use a hosted tile provider.
  // The CSS filter below darkens them to match the app.
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    className: "osm-tiles",
  }).addTo(map);
  return map;
}

export async function drawNetwork(map, fit = null) {
  const g = await (await fetch("/api/graph")).json();
  // Real road data is far too big to draw whole. The page shows the route and the pins instead.
  if (!g.edges.length) return g;
  const layer = L.layerGroup().addTo(map);
  for (const e of g.edges) {
    L.polyline(e.points, { color: "#9aa3b2", weight: 4, opacity: 0.7 }).bindTooltip(escapeHtml(`${e.road} · ${e.km} km`), { sticky: true }).addTo(layer);
  }
  for (const n of g.nodes) {
    const big = n.id === g.start || n.id === g.end;
    L.circleMarker([n.lat, n.lng], { radius: big ? 7 : 3, color: big ? "#1a73e8" : "#7b8494", fillColor: big ? "#fff" : "#7b8494", fillOpacity: 1, weight: 3 })
      .bindTooltip(escapeHtml(n.name), { permanent: big, direction: "top", className: "" })
      .addTo(layer);
  }
  if (fit) map.fitBounds(L.latLngBounds(g.nodes.map((n) => [n.lat, n.lng])), fit);
  return g;
}

const SHORT = {
  low_clearance: "Low bridge",
  weight_limit: "Weight limit",
  road_closed: "Closed",
  no_entry: "No entry",
  axle_limit: "Axle limit",
  timed_ban: "Hours ban",
  police_check: "Police",
  accident: "Accident",
  pothole: "Potholes",
  construction: "Roadwork",
  waterlogging: "Water",
};

export function hazardTitle(r) {
  if (r.unverified) return `${SHORT[r.kind] || r.kind} sign?`; // a street-photo sign nobody has confirmed
  const v = r.value != null ? ` ${r.value}${r.kind === "low_clearance" ? " m" : " t"}` : r.window ? ` ${r.window}` : "";
  return `${SHORT[r.kind] || r.kind}${v}`;
}

/** A pin with a short label under it, so a hazard reads at a glance: icon, name, limit.
 *  ``label: false`` keeps the label for hover only; ``count`` > 1 marks a group of nearby pins. */
export function hazardMarker(r, blocksMe, fresh = false, { label = true, count = 1 } = {}) {
  const cls = ["hz", blocksMe ? "block" : "info", r.source === "driver" ? "driver" : "", r.source === "osm" ? "osm" : "", r.unverified ? "unverified" : "", fresh ? "new" : ""].join(" ");
  const conf = r.source === "driver" && r.confirms > 1 ? ` · ×${r.confirms}` : "";
  const title = `${escapeHtml(hazardTitle(r))}${conf}`;
  const badge = count > 1 ? `<span class="hzcount">${count}</span>` : r.unverified ? '<span class="hzq">?</span>' : "";
  const icon = L.divIcon({
    className: "",
    html: `<div class="hzwrap"><div class="${cls}">${HAZARD_ICON[r.kind] || "⚠️"}${badge}</div>${label ? `<div class="hzlbl ${blocksMe ? "block" : ""}${r.unverified ? " unverified" : ""}">${title}</div>` : ""}</div>`,
    iconSize: [30, label ? 52 : 30],
    iconAnchor: [15, 15],
  });
  const m = L.marker([r.lat, r.lng], { icon, zIndexOffset: blocksMe ? 600 : r.source === "driver" ? 550 : 500 });
  if (!label) m.bindTooltip(count > 1 ? `${title} and ${count - 1} more here` : title, { direction: "top", offset: [0, -14] });
  if (count === 1) m.bindPopup(hazardPopup(r));
  return m;
}

/** The popup of an unverified street-photo sign (Mapillary): what it is, why it is unverified,
 *  the photo, and the two answers. Used by the fleet map and (in its own copy) the driver map. */
export function signPopup(r) {
  const seen = r.last_seen ? new Date(r.last_seen * 1000).toLocaleDateString("en-IN", { month: "short", year: "numeric" }) : "";
  const photo = r.photo ? `<a class="btn" href="${escapeHtml(r.photo)}" target="_blank" rel="noopener">📷 Photo</a>` : "";
  const value = ["low_clearance", "weight_limit", "axle_limit"].includes(r.kind)
    ? `<input data-sign-value type="number" step="0.1" min="1" max="80" placeholder="${r.kind === "low_clearance" ? "metres" : "tonnes"} on sign" style="width:110px" />`
    : "";
  return `<b>Unverified sign: ${escapeHtml(HAZARD_LABEL[r.kind] || r.kind)}</b>
<div class="muted small" style="margin-top:4px">Found by image recognition in a Mapillary street photo${seen ? ` (last seen ${escapeHtml(seen)})` : ""}. Not in OpenStreetMap or driver reports, so it does not change any route.${value ? " The number on the sign is not known." : ""}</div>
<div class="btnrow signrow" style="margin-top:8px;flex-wrap:wrap">${photo}${value}<button class="btn" data-sign="${escapeHtml(r.id)}" data-ok="1">Sign is there</button><button class="btn" data-sign="${escapeHtml(r.id)}" data-ok="0">No sign</button></div>
<div class="muted small" style="margin-top:6px;font-size:11px">Photo © Mapillary contributors, CC BY-SA 4.0</div>`;
}

function hazardPopup(r) {
  if (r.unverified) return signPopup(r);
  const who =
    r.source === "driver"
      ? `Reported by a driver${r.confirms > 1 ? `, confirmed by ${r.confirms}` : ""}`
      : r.source === "osm"
        ? `From OpenStreetMap (volunteer-mapped, may be out of date)${r.confirms > 1 ? `, confirmed by ${r.confirms - 1} drivers` : ""}${r.disputes ? `, ${r.disputes} say it is gone` : ""}`
        : "Preloaded sample, not verified";
  const quote = r.text ? `<div class="muted small" style="margin-top:4px">“${escapeHtml(r.text.slice(0, 120))}”</div>` : "";
  const votes =
    r.source === "driver" || r.source === "osm"
      ? `<div class="btnrow" style="margin-top:8px"><button class="btn vote-btn" data-id="${escapeHtml(r.id)}" data-still="1">Still there</button><button class="btn vote-btn" data-id="${escapeHtml(r.id)}" data-still="0">Gone</button></div>`
      : "";
  return `<b>${HAZARD_LABEL[r.kind] || escapeHtml(r.kind)}${r.value != null ? " · " + r.value + (r.kind === "low_clearance" ? " m" : " t") : ""}</b>${quote}<div class="muted small" style="margin-top:4px">${who}</div>${votes}`;
}

/**
 * The hazard pins of a map, kept readable at every zoom.
 *
 * Real OpenStreetMap data puts dozens of items along one city corridor, often the same bridge
 * twice (one per carriageway). Pins closer than ``radius`` pixels are drawn as one pin with a
 * count; clicking it zooms in until they separate. Labels are shown for what matters (pins that
 * stop a truck, driver reports) and for everything once zoomed in to street level; the rest
 * show their label on hover. Markers are only replaced when what they show changes, so a popup
 * the user opened stays open while the page polls.
 */
export class HazardPins {
  constructor(map, { blocks = () => false, labelZoom = 13, radius = 36 } = {}) {
    this.map = map;
    this.blocks = blocks;
    this.labelZoom = labelZoom;
    this.radius = radius;
    this.layer = L.layerGroup().addTo(map);
    this.pins = new Map(); // id -> restriction
    this.fresh = new Set();
    this.shown = new Map(); // signature -> marker
    map.on("zoomend", () => this.draw());
  }

  /** Replace the whole set of pins. */
  set(list) {
    // A driver report that arrives while the page is open drops in, so it is noticed.
    if (this.pins.size) for (const r of list) if (r.source === "driver" && !this.pins.has(r.id)) this.fresh.add(r.id);
    this.pins = new Map(list.map((r) => [r.id, r]));
    this.draw();
  }

  /** Add or update one pin (a report just saved), with the drop-in animation. */
  add(r) {
    this.pins.set(r.id, r);
    this.fresh.add(r.id);
    this.draw();
  }

  rank(r) {
    return [this.blocks(r) ? 0 : r.unverified ? 2 : 1, r.source === "driver" ? 0 : 1, r.value ?? 99];
  }

  groups() {
    const z = this.map.getZoom();
    const list = [...this.pins.values()].sort((a, b) => {
      const x = this.rank(a), y = this.rank(b);
      return x[0] - y[0] || x[1] - y[1] || x[2] - y[2] || (a.id < b.id ? -1 : 1);
    });
    const out = [];
    for (const r of list) {
      const p = this.map.project([r.lat, r.lng], z);
      const g = out.find((c) => c.p.distanceTo(p) < this.radius);
      if (g) g.members.push(r);
      else out.push({ p, lead: r, members: [r] });
    }
    return out;
  }

  draw() {
    const z = this.map.getZoom();
    const next = new Map();
    const groups = this.groups();
    // Label boxes already drawn, in pixels, and every pin's own circle: a label that would
    // cover either is left to hover.
    const placed = groups.map((g) => ({ x0: g.p.x - 16, x1: g.p.x + 16, y0: g.p.y - 16, y1: g.p.y + 16 }));
    for (const g of groups) {
      const r = g.lead;
      const blocks = this.blocks(r);
      const n = g.members.length;
      let label = blocks || r.source === "driver" || z >= this.labelZoom;
      if (label) {
        const w = 12 + 6.5 * hazardTitle(r).length;
        const box = { x0: g.p.x - w / 2, x1: g.p.x + w / 2, y0: g.p.y + 17, y1: g.p.y + 35 };
        if (placed.some((b) => box.x0 < b.x1 && b.x0 < box.x1 && box.y0 < b.y1 && b.y0 < box.y1)) label = false;
        else placed.push(box);
      }
      const fresh = g.members.some((m) => this.fresh.has(m.id));
      const sig = [g.members.map((m) => `${m.id}:${m.confirms}:${m.value}`).join(","), blocks, label].join("|");
      let m = this.shown.get(sig);
      if (!m) {
        m = hazardMarker(r, blocks, fresh, { label, count: n });
        if (n > 1) m.on("click", () => this.open(g));
        m.addTo(this.layer);
      }
      next.set(sig, m);
    }
    for (const [sig, m] of this.shown) if (!next.has(sig)) this.layer.removeLayer(m);
    this.shown = next;
    this.fresh.clear();
  }

  /** A group was clicked: zoom in until it splits, or list it when it never will. */
  open(g) {
    const b = L.latLngBounds(g.members.map((m) => [m.lat, m.lng]));
    const z = Math.min(this.map.getBoundsZoom(b.pad(0.5)), 18);
    if (z > this.map.getZoom() + 0.5 && this.map.getZoom() < 17) {
      this.map.flyToBounds(b.pad(0.5), { maxZoom: 18, duration: 0.6 });
      return;
    }
    L.popup()
      .setLatLng([g.lead.lat, g.lead.lng])
      .setContent(g.members.map(hazardPopup).join('<hr class="hzsep">'))
      .openOn(this.map);
  }
}

/**
 * Trucks parked on the same spot (all three Delhi trucks start at Kundli) would hide each other.
 * Markers closer than ``radius`` pixels are fanned out around their middle; ``markers`` is a Map
 * of id -> Leaflet marker whose true position is in ``marker.truePos``.
 */
export function fanOutTrucks(map, markers, radius = 30) {
  const z = map.getZoom();
  const items = [...markers.entries()].filter(([, m]) => m.truePos).map(([id, m]) => ({ id, m, p: map.project(m.truePos, z) }));
  const groups = [];
  for (const it of items) {
    const g = groups.find((x) => x[0].p.distanceTo(it.p) < radius);
    if (g) g.push(it);
    else groups.push([it]);
  }
  for (const g of groups) {
    if (g.length === 1) {
      g[0].m.setLatLng(g[0].m.truePos);
      continue;
    }
    const c = g.reduce((a, it) => a.add(it.p), L.point(0, 0)).divideBy(g.length);
    g.sort((a, b) => (a.id < b.id ? -1 : 1)).forEach((it, i) => {
      const ang = -Math.PI / 2 + (2 * Math.PI * i) / g.length;
      it.m.setLatLng(map.unproject(c.add(L.point(Math.cos(ang) * radius * 0.6, Math.sin(ang) * radius * 0.6)), z));
    });
  }
}

// "Still there" / "Gone" buttons in any hazard popup.
document.addEventListener("click", async (e) => {
  const b = e.target.closest?.(".vote-btn");
  if (!b) return;
  b.disabled = true;
  b.textContent = "Thanks";
  try {
    await fetch(`/api/reports/${encodeURIComponent(b.dataset.id)}/vote`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ truck_id: new URLSearchParams(location.search).get("truck"), still_there: b.dataset.still === "1" }),
    });
  } catch {}
});

// "Sign is there" / "No sign" buttons on an unverified street-photo sign, wherever they are shown.
// The driver page answers for its truck; the fleet page for the fleet desk.
document.addEventListener("click", async (e) => {
  const b = e.target.closest?.("[data-sign]");
  if (!b || b.disabled) return;
  const ok = b.dataset.ok === "1";
  const row = b.closest(".signrow, .btnrow, .votes, .item") || b.parentElement;
  row?.querySelectorAll("[data-sign]").forEach((x) => (x.disabled = true));
  const by = new URLSearchParams(location.search).get("truck") || "fleet";
  const body = { by };
  const input = row?.querySelector("input[data-sign-value]");
  if (ok && input && input.value.trim()) body.value = parseFloat(input.value.replace(",", "."));
  let res = null;
  try {
    const r = await fetch(`/api/signs/${encodeURIComponent(b.dataset.sign)}/${ok ? "confirm" : "dismiss"}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    res = await r.json();
  } catch {}
  if (res && res.ok === false && res.reason === "bad_value") {
    row?.querySelectorAll("[data-sign]").forEach((x) => (x.disabled = false));
    if (input) input.setCustomValidity?.(`Between ${res.range[0]} and ${res.range[1]}`), input.reportValidity?.();
    return;
  }
  b.textContent = ok ? "✓ Confirmed" : "✓ Dismissed";
  document.dispatchEvent(new CustomEvent("sign-decided", { detail: { id: b.dataset.sign, ok, res } }));
});

export function truckMarker(t, me = false) {
  const icon = L.divIcon({
    className: "",
    html: `<div class="truckmk ${me ? "me" : "other"}" style="background:${TRUCKS_COLOR(t.id)}">${t.id}</div>`,
    iconSize: [me ? 40 : 26, me ? 40 : 26],
    iconAnchor: [me ? 20 : 13, me ? 20 : 13],
  });
  return L.marker([t.lat, t.lng], { icon, zIndexOffset: me ? 1000 : 800 });
}

function TRUCKS_COLOR(id) {
  return TRUCK_COLORS[id] || "#999";
}

export function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

// A short local chime for safety alerts: played on the device, so it never waits for the network.
let audioCtx;
export function chime(level = "danger") {
  try {
    audioCtx = audioCtx || new AudioContext();
    const notes = level === "danger" ? [880, 660, 880] : [660, 880];
    notes.forEach((f, i) => {
      const o = audioCtx.createOscillator();
      const g = audioCtx.createGain();
      o.frequency.value = f;
      o.type = "sine";
      const t0 = audioCtx.currentTime + i * 0.18;
      g.gain.setValueAtTime(0.0001, t0);
      g.gain.exponentialRampToValueAtTime(0.25, t0 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.16);
      o.connect(g).connect(audioCtx.destination);
      o.start(t0);
      o.stop(t0 + 0.17);
    });
  } catch {
    /* audio not allowed yet */
  }
}

/** Would this restriction stop the given truck? Mirrors the server's Restriction.blocks. */
export function blocksTruck(r, t) {
  if (!t) return false;
  if (r.kind === "low_clearance" && r.value != null) return r.value < t.height_m + 0.1;
  if (r.kind === "weight_limit" && r.value != null) return r.value < t.gvw_t;
  if (r.kind === "axle_limit" && r.value != null) return r.value < (t.axle_t ?? 8);
  if (r.kind === "timed_ban") return inWindow(r.window);
  return r.kind === "road_closed" || r.kind === "no_entry";
}

function inWindow(win) {
  const m = /^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$/.exec(win || "");
  if (!m) return false;
  const now = new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Kolkata" }));
  const cur = now.getHours() * 60 + now.getMinutes();
  const a = +m[1] * 60 + +m[2];
  const b = +m[3] * 60 + +m[4];
  return a <= b ? cur >= a && cur < b : cur >= a || cur < b;
}
