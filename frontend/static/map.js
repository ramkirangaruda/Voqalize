// Shared map helpers (Leaflet on CARTO dark tiles, OpenStreetMap data).
/* global L */

export const TRUCK_COLORS = { T1: "#338ced", T2: "#e76624", T3: "#00a888" };

export const HAZARD_ICON = {
  low_clearance: "🌉",
  weight_limit: "⚖️",
  road_closed: "⛔",
  no_entry: "🚫",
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

export async function drawNetwork(map) {
  const g = await (await fetch("/api/graph")).json();
  const layer = L.layerGroup().addTo(map);
  for (const e of g.edges) {
    L.polyline(e.points, { color: "#5b6272", weight: 3, opacity: 0.55 }).bindTooltip(`${e.road} · ${e.km} km`, { sticky: true }).addTo(layer);
  }
  for (const n of g.nodes) {
    const big = n.id === g.start || n.id === g.end;
    L.circleMarker([n.lat, n.lng], { radius: big ? 7 : 3, color: big ? "#f5a623" : "#8a92a3", fillOpacity: 1, weight: 2 })
      .bindTooltip(n.name, { permanent: big, direction: "top", className: "" })
      .addTo(layer);
  }
  return g;
}

export function hazardMarker(r, blocksMe, fresh = false) {
  const cls = ["hz", blocksMe ? "block" : "info", r.source === "driver" ? "driver" : "", fresh ? "new" : ""].join(" ");
  const icon = L.divIcon({ className: "", html: `<div class="${cls}">${HAZARD_ICON[r.kind] || "⚠️"}</div>`, iconSize: [30, 30], iconAnchor: [15, 15] });
  const val = r.value != null ? ` · ${r.value}${r.kind === "low_clearance" ? " m" : " t"}` : "";
  const who = r.source === "driver" ? `Reported by driver ${r.reported_by || ""}` : "Preloaded sample";
  return L.marker([r.lat, r.lng], { icon, zIndexOffset: 500 }).bindPopup(
    `<b>${HAZARD_LABEL[r.kind] || r.kind}${val}</b><br>${escapeHtml(r.note)}<br><span class="muted small">${who}</span>`,
  );
}

export function truckMarker(t, me = false) {
  const icon = L.divIcon({
    className: "",
    html: `<div class="truckmk ${me ? "me" : ""}" style="background:${TRUCKS_COLOR(t.id)}">${t.id}</div>`,
    iconSize: [me ? 40 : 34, me ? 40 : 34],
    iconAnchor: [me ? 20 : 17, me ? 20 : 17],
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
