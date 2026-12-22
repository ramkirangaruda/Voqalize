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
    L.polyline(e.points, { color: "#9aa3b2", weight: 4, opacity: 0.7 }).bindTooltip(`${e.road} · ${e.km} km`, { sticky: true }).addTo(layer);
  }
  for (const n of g.nodes) {
    const big = n.id === g.start || n.id === g.end;
    L.circleMarker([n.lat, n.lng], { radius: big ? 7 : 3, color: big ? "#1a73e8" : "#7b8494", fillColor: big ? "#fff" : "#7b8494", fillOpacity: 1, weight: 3 })
      .bindTooltip(n.name, { permanent: big, direction: "top", className: "" })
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
  const v = r.value != null ? ` ${r.value}${r.kind === "low_clearance" ? " m" : " t"}` : r.window ? ` ${r.window}` : "";
  return `${SHORT[r.kind] || r.kind}${v}`;
}

/** A pin with a short label under it, so a hazard reads at a glance: icon, name, limit. */
export function hazardMarker(r, blocksMe, fresh = false) {
  const cls = ["hz", blocksMe ? "block" : "info", r.source === "driver" ? "driver" : "", r.source === "osm" ? "osm" : "", fresh ? "new" : ""].join(" ");
  const conf = r.source === "driver" && r.confirms > 1 ? ` · ×${r.confirms}` : "";
  const icon = L.divIcon({
    className: "",
    html: `<div class="hzwrap"><div class="${cls}">${HAZARD_ICON[r.kind] || "⚠️"}</div><div class="hzlbl ${blocksMe ? "block" : ""}">${escapeHtml(hazardTitle(r))}${conf}</div></div>`,
    iconSize: [30, 52],
    iconAnchor: [15, 15],
  });
  const who =
    r.source === "driver"
      ? `Reported by a driver${r.confirms > 1 ? `, confirmed by ${r.confirms}` : ""}`
      : r.source === "osm"
        ? `From OpenStreetMap (volunteer-mapped, may be out of date)${r.confirms > 1 ? `, confirmed by ${r.confirms - 1} drivers` : ""}${r.disputes ? `, ${r.disputes} say it is gone` : ""}`
        : "Preloaded sample, not verified";
  const quote = r.text ? `<div class="muted small" style="margin-top:4px">“${escapeHtml(r.text.slice(0, 120))}”</div>` : "";
  const votes =
    r.source === "driver" || r.source === "osm"
      ? `<div class="btnrow" style="margin-top:8px"><button class="btn vote-btn" data-id="${r.id}" data-still="1">Still there</button><button class="btn vote-btn" data-id="${r.id}" data-still="0">Gone</button></div>`
      : "";
  return L.marker([r.lat, r.lng], { icon, zIndexOffset: 500 }).bindPopup(
    `<b>${HAZARD_LABEL[r.kind] || r.kind}${r.value != null ? " · " + r.value + (r.kind === "low_clearance" ? " m" : " t") : ""}</b>${quote}<div class="muted small" style="margin-top:4px">${who}</div>${votes}`,
  );
}

// "Still there" / "Gone" buttons in any hazard popup.
document.addEventListener("click", async (e) => {
  const b = e.target.closest?.(".vote-btn");
  if (!b) return;
  b.disabled = true;
  b.textContent = "Thanks";
  try {
    await fetch(`/api/reports/${b.dataset.id}/vote`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ truck_id: new URLSearchParams(location.search).get("truck"), still_there: b.dataset.still === "1" }),
    });
  } catch {}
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
