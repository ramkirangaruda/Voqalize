// The driver's map: MapLibre GL on free OpenStreetMap vector tiles, so it can turn with the
// truck (heading up), tilt for driving, and switch between a day and a night look.
//
// Draws: the chosen route (blue, the part already driven greyed), alternative routes (grey,
// tap to choose) with their times in callouts, the destination pin, the truck's own arrow,
// other trucks, and hazard pins grouped so a busy corridor stays readable.
/* global maplibregl */
import { escapeHtml, HAZARD_ICON, HAZARD_LABEL, hazardTitle, signPopup } from "./map.js?v=8";
import { buildStyle, rasterStyle } from "./navstyle.js?v=8";
import { installTileCache, stats as tileStats } from "./tilecache.js?v=8";

const ROUTE = { day: ["#1557c0", "#2a7bf0"], night: ["#0d3f8f", "#4b95ff"] };
const ALT = { day: ["#8f98a3", "#bcc4cd"], night: ["#3c4659", "#66728a"] };

export class NavMap {
  constructor(el, { theme = "day", center = [77.2, 28.6], zoom = 10, onAltClick = () => {}, onUserMove = () => {}, onHazardVote = null } = {}) {
    installTileCache(maplibregl);
    this.theme = theme;
    this.raster = false;
    this.onAltClick = onAltClick;
    this.onUserMove = onUserMove;
    this.route = null; // [[lat, lng], ...]
    this.cum = []; // km along the route at each point
    this.alts = []; // [{index, points, minutes, label, selected}]
    this.doneKm = 0;
    this.callouts = [];
    this.trucks = new Map();
    this.map = new maplibregl.Map({
      container: el,
      style: buildStyle(theme),
      center,
      zoom,
      attributionControl: { compact: true },
      maxPitch: 60,
      fadeDuration: 150,
      dragRotate: true,
      pitchWithRotate: true,
      touchPitch: true,
      cooperativeGestures: false,
    });
    this.map.touchZoomRotate.enableRotation();
    this.map.on("style.load", () => this._addLayers());
    for (const ev of ["dragstart", "rotatestart", "pitchstart", "zoomstart"]) {
      this.map.on(ev, (e) => {
        if (e.originalEvent) this.onUserMove(ev);
      });
    }
    this.map.on("click", "alts-hit", (e) => {
      const f = e.features && e.features[0];
      if (f) this.onAltClick(f.properties.index);
    });
    this.map.on("mouseenter", "alts-hit", () => (this.map.getCanvas().style.cursor = "pointer"));
    this.map.on("mouseleave", "alts-hit", () => (this.map.getCanvas().style.cursor = ""));
    this._watchTiles();

    // The truck's own arrow: lies flat on the map and turns with it.
    const puck = document.createElement("div");
    puck.className = "puck";
    puck.innerHTML = `<svg viewBox="0 0 48 48" width="48" height="48" aria-hidden="true"><circle cx="24" cy="24" r="21" fill="rgba(42,123,240,.18)"/><circle cx="24" cy="24" r="15" fill="#fff"/><path d="M24 11l9.5 22.5L24 28.6l-9.5 4.9Z" fill="#2a7bf0" stroke="#1557c0" stroke-width="1.2" stroke-linejoin="round"/></svg>`;
    this.puck = new maplibregl.Marker({ element: puck, rotationAlignment: "map", pitchAlignment: "map" });
    this.puckShown = false;

    const pin = document.createElement("div");
    pin.className = "destpin";
    pin.innerHTML = `<svg viewBox="0 0 32 44" width="32" height="44" aria-hidden="true"><path d="M16 1C7.7 1 1 7.6 1 15.8 1 27 16 43 16 43s15-16 15-27.2C31 7.6 24.3 1 16 1Z" fill="#d93025" stroke="#a50e0e" stroke-width="1.5"/><circle cx="16" cy="16" r="5.5" fill="#7a0b0b"/></svg>`;
    this.destPin = new maplibregl.Marker({ element: pin, anchor: "bottom" });
    const dot = document.createElement("div");
    dot.className = "origindot";
    this.originDot = new maplibregl.Marker({ element: dot });

    this.hazards = new HazardLayer(this, { onVote: onHazardVote });
  }

  // ── style and layers ──────────────────────────────────────────────────
  setTheme(theme) {
    if (theme === this.theme) return;
    this.theme = theme;
    this.map.setStyle(this.raster ? rasterStyle(theme) : buildStyle(theme));
  }

  _watchTiles() {
    // If the vector tile host cannot be reached at all while the phone is online, use plain
    // OpenStreetMap picture tiles instead of showing an empty map.
    let fails = 0;
    this.map.on("error", (e) => {
      if (this.raster || !navigator.onLine) return;
      if (e.sourceId === "omt" || /tile|pbf|fonts/i.test(String(e.error?.message || ""))) fails++;
      if (fails >= 6 && tileStats.net === 0 && tileStats.hit === 0) {
        this.raster = true;
        console.warn("vector tiles unreachable; using raster OpenStreetMap tiles");
        this.map.setStyle(rasterStyle(this.theme));
      }
    });
  }

  _before() {
    return this.map.getLayer("road-label") ? "road-label" : undefined;
  }

  _addLayers() {
    const m = this.map;
    const empty = { type: "FeatureCollection", features: [] };
    m.addSource("alts", { type: "geojson", data: empty });
    m.addSource("route-done", { type: "geojson", data: empty });
    m.addSource("route", { type: "geojson", data: empty, lineMetrics: false });
    const before = this._before();
    const [ac, af] = ALT[this.theme] || ALT.day;
    const [rc, rf] = ROUTE[this.theme] || ROUTE.day;
    const w = (a, b, c) => ["interpolate", ["linear"], ["zoom"], 6, a, 12, b, 17, c];
    m.addLayer({ id: "alts-case", type: "line", source: "alts", layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": ac, "line-width": w(5, 9, 16) } }, before);
    m.addLayer({ id: "alts-fill", type: "line", source: "alts", layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": af, "line-width": w(3, 6, 11) } }, before);
    m.addLayer({ id: "alts-hit", type: "line", source: "alts", paint: { "line-color": "#000", "line-opacity": 0, "line-width": 28 } }, before);
    m.addLayer({ id: "done-fill", type: "line", source: "route-done", layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": this.theme === "night" ? "#55607a" : "#a9b1bb", "line-width": w(4, 7, 13) } }, before);
    m.addLayer({ id: "route-case", type: "line", source: "route", layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": rc, "line-width": w(6, 10, 18) } }, before);
    m.addLayer({ id: "route-fill", type: "line", source: "route", layout: { "line-join": "round", "line-cap": "round" }, paint: { "line-color": rf, "line-width": w(4, 7, 13) } }, before);
    this._pushRoute();
    this._pushAlts();
  }

  _set(id, data) {
    const s = this.map.getSource(id);
    if (s) s.setData(data);
  }

  // ── route ──────────────────────────────────────────────────────────────
  /** The chosen route, as [[lat, lng], ...]. */
  setRoute(points, dest = null, origin = null) {
    const key = points ? `${points.length}:${points[0]}:${points[points.length - 1]}` : "";
    if (key !== this.routeKey) {
      this.routeKey = key;
      this.route = points;
      this.cum = cumulative(points || []);
      this.doneKm = -1;
      this.setDone(0, true);
    }
    if (dest) this.destPin.setLngLat([dest.lng, dest.lat]).addTo(this.map);
    else this.destPin.remove();
    if (origin) this.originDot.setLngLat([origin.lng, origin.lat]).addTo(this.map);
    else this.originDot.remove();
    return key;
  }

  get routeKm() {
    return this.cum.length ? this.cum[this.cum.length - 1] : 0;
  }

  /** Grey out the part of the route already driven. */
  setDone(km, force = false) {
    if (!force && Math.abs(km - this.doneKm) < 0.005) return;
    this.doneKm = km;
    this._pushRoute();
  }

  _pushRoute() {
    if (!this.route || this.route.length < 2) {
      this._set("route", fc([]));
      this._set("route-done", fc([]));
      return;
    }
    const [done, ahead] = split(this.route, this.cum, Math.max(0, this.doneKm));
    this._set("route", fc([line(ahead)]));
    this._set("route-done", fc(done.length > 1 ? [line(done)] : []));
  }

  /** Other routes to choose from. ``alts`` = [{index, points, label}], the selected one excluded. */
  setAlternatives(alts, selectedLabel = null) {
    this.alts = alts || [];
    this.selectedLabel = selectedLabel;
    this._pushAlts();
  }

  _pushAlts() {
    this._set("alts", fc(this.alts.map((a) => line(a.points, { index: a.index }))));
    for (const c of this.callouts) c.remove();
    this.callouts = [];
    const all = [...this.alts];
    if (this.selectedLabel && this.route) all.push({ index: -1, points: this.route, label: this.selectedLabel, selected: true });
    if (all.length < 2) return;
    for (const a of all) {
      const at = uniquePoint(a.points, all.filter((b) => b !== a).map((b) => b.points));
      if (!at) continue;
      const el = document.createElement("button");
      el.className = `callout${a.selected ? " sel" : ""}`;
      el.textContent = a.label;
      if (!a.selected) el.addEventListener("click", (e) => (e.stopPropagation(), this.onAltClick(a.index)));
      this.callouts.push(new maplibregl.Marker({ element: el, anchor: "bottom" }).setLngLat([at[1], at[0]]).addTo(this.map));
    }
  }

  /** Point and heading at ``km`` along the route. */
  along(km) {
    return along(this.route, this.cum, km);
  }

  // ── the truck ─────────────────────────────────────────────────────────
  setPuck(lat, lng, heading) {
    this.puck.setLngLat([lng, lat]).setRotation(heading || 0);
    if (!this.puckShown) {
      this.puck.addTo(this.map);
      this.puckShown = true;
    }
  }

  setTrucks(all, meId, colors) {
    for (const [id, t] of Object.entries(all)) {
      if (id === meId) continue;
      let m = this.trucks.get(id);
      if (!m) {
        const el = document.createElement("div");
        el.className = "truckmk other";
        el.style.background = colors[id] || "#777";
        el.textContent = id;
        el.title = `${t.id} · ${t.driver}`;
        m = new maplibregl.Marker({ element: el }).setLngLat([t.lng, t.lat]).addTo(this.map);
        this.trucks.set(id, m);
      }
      m.setLngLat([t.lng, t.lat]);
    }
  }

  // ── camera ────────────────────────────────────────────────────────────
  fit(points, padding, duration = 800) {
    if (!points || !points.length) return;
    const b = new maplibregl.LngLatBounds();
    for (const p of points) b.extend([p[1], p[0]]);
    this.map.fitBounds(b, { padding, bearing: 0, pitch: 0, duration, maxZoom: 16 });
  }

  follow(lat, lng, { bearing = 0, pitch = 0, zoom = 16, padding }) {
    this.map.jumpTo({ center: [lng, lat], bearing, pitch, zoom, padding });
  }
}

// ── hazard pins ─────────────────────────────────────────────────────────

/** Hazard pins drawn as HTML markers (emoji icons), grouped when they would overlap: the same
 *  rules as the fleet map's HazardPins, for this map. */
class HazardLayer {
  constructor(nav, { radius = 36, labelZoom = 13, onVote = null } = {}) {
    this.nav = nav;
    this.map = nav.map;
    this.radius = radius;
    this.labelZoom = labelZoom;
    this.onVote = onVote;
    this.pins = new Map();
    this.shown = new Map();
    this.fresh = new Set();
    this.blocks = () => false;
    this.lastZoom = null;
    this.map.on("moveend", () => {
      const z = this.map.getZoom();
      if (this.lastZoom === null || Math.abs(z - this.lastZoom) > 0.35) this.draw();
    });
    this.map.on("rotateend", () => this.draw());
  }

  set(list, blocks) {
    if (blocks) this.blocks = blocks;
    if (this.pins.size) for (const r of list) if (r.source === "driver" && !this.pins.has(r.id)) this.fresh.add(r.id);
    this.pins = new Map(list.map((r) => [r.id, r]));
    this.draw();
  }

  add(r) {
    this.pins.set(r.id, r);
    this.fresh.add(r.id);
    this.draw();
  }

  rank(r) {
    return [this.blocks(r) ? 0 : r.unverified ? 2 : 1, r.source === "driver" ? 0 : 1, r.value ?? 99];
  }

  draw() {
    const z = this.map.getZoom();
    this.lastZoom = z;
    const list = [...this.pins.values()].sort((a, b) => {
      const x = this.rank(a), y = this.rank(b);
      return x[0] - y[0] || x[1] - y[1] || x[2] - y[2] || (a.id < b.id ? -1 : 1);
    });
    const groups = [];
    for (const r of list) {
      const p = this.map.project([r.lng, r.lat]);
      const g = groups.find((c) => Math.hypot(c.p.x - p.x, c.p.y - p.y) < this.radius);
      if (g) g.members.push(r);
      else groups.push({ p, lead: r, members: [r] });
    }
    const placed = groups.map((g) => ({ x0: g.p.x - 16, x1: g.p.x + 16, y0: g.p.y - 16, y1: g.p.y + 16 }));
    const next = new Map();
    for (const g of groups) {
      const r = g.lead;
      const blocks = this.blocks(r);
      let label = blocks || r.source === "driver" || z >= this.labelZoom;
      if (label) {
        const w = 12 + 6.5 * hazardTitle(r).length;
        const box = { x0: g.p.x - w / 2, x1: g.p.x + w / 2, y0: g.p.y + 17, y1: g.p.y + 35 };
        if (placed.some((b) => box.x0 < b.x1 && b.x0 < box.x1 && box.y0 < b.y1 && b.y0 < box.y1)) label = false;
        else placed.push(box);
      }
      const sig = [g.members.map((m) => `${m.id}:${m.confirms}:${m.value}`).join(","), blocks, label].join("|");
      let mk = this.shown.get(sig);
      if (!mk) {
        mk = this._marker(g, blocks, label, g.members.some((m) => this.fresh.has(m.id)));
        mk.addTo(this.map);
      }
      next.set(sig, mk);
    }
    for (const [sig, mk] of this.shown) if (!next.has(sig)) mk.remove();
    this.shown = next;
    this.fresh.clear();
  }

  _marker(g, blocks, label, fresh) {
    const r = g.lead;
    const n = g.members.length;
    const cls = ["hz", blocks ? "block" : "info", r.source === "driver" ? "driver" : "", r.source === "osm" ? "osm" : "", r.unverified ? "unverified" : "", fresh ? "new" : ""].join(" ");
    const conf = r.source === "driver" && r.confirms > 1 ? ` · ×${r.confirms}` : "";
    const el = document.createElement("div");
    el.className = "hzwrap";
    const badge = n > 1 ? `<span class="hzcount">${n}</span>` : r.unverified ? '<span class="hzq">?</span>' : "";
    el.innerHTML = `<div class="${cls}">${HAZARD_ICON[r.kind] || "⚠️"}${badge}</div>${label ? `<div class="hzlbl ${blocks ? "block" : ""}${r.unverified ? " unverified" : ""}">${escapeHtml(hazardTitle(r))}${conf}</div>` : ""}`;
    const mk = new maplibregl.Marker({ element: el, anchor: "top", offset: [0, -15] }).setLngLat([r.lng, r.lat]);
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      if (n > 1 && this.map.getZoom() < 16) {
        const b = new maplibregl.LngLatBounds();
        g.members.forEach((m) => b.extend([m.lng, m.lat]));
        this.nav.onUserMove("hazard");
        this.map.fitBounds(b, { padding: 120, maxZoom: 17, duration: 600 });
        return;
      }
      new maplibregl.Popup({ offset: 18, maxWidth: "280px", className: "hzpop" }).setLngLat([r.lng, r.lat]).setHTML(g.members.map(popupHtml).join('<hr class="hzsep">')).addTo(this.map);
    });
    return mk;
  }
}

function popupHtml(r) {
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

// ── geometry helpers ────────────────────────────────────────────────────

const R = 6371.0088;
export function hav(a, b) {
  const la1 = (a[0] * Math.PI) / 180, la2 = (b[0] * Math.PI) / 180;
  const dla = la2 - la1, dlo = ((b[1] - a[1]) * Math.PI) / 180;
  const h = Math.sin(dla / 2) ** 2 + Math.cos(la1) * Math.cos(la2) * Math.sin(dlo / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
}

export function bearing(a, b) {
  const la1 = (a[0] * Math.PI) / 180, la2 = (b[0] * Math.PI) / 180;
  const dl = ((b[1] - a[1]) * Math.PI) / 180;
  const y = Math.sin(dl) * Math.cos(la2);
  const x = Math.cos(la1) * Math.sin(la2) - Math.sin(la1) * Math.cos(la2) * Math.cos(dl);
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
}

function cumulative(pts) {
  const out = [0];
  for (let i = 1; i < pts.length; i++) out.push(out[i - 1] + hav(pts[i - 1], pts[i]));
  return out;
}

function idxAt(cum, km) {
  let lo = 0, hi = cum.length - 1;
  while (lo < hi - 1) {
    const mid = (lo + hi) >> 1;
    if (cum[mid] <= km) lo = mid;
    else hi = mid;
  }
  return lo;
}

function pointAt(pts, cum, km) {
  if (!pts || !pts.length) return null;
  if (km <= 0) return pts[0];
  if (km >= cum[cum.length - 1]) return pts[pts.length - 1];
  const i = idxAt(cum, km);
  const f = (km - cum[i]) / (cum[i + 1] - cum[i] || 1);
  return [pts[i][0] + (pts[i + 1][0] - pts[i][0]) * f, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * f];
}

function along(pts, cum, km) {
  const p = pointAt(pts, cum, km);
  if (!p) return null;
  const total = cum[cum.length - 1] || 0;
  const a = pointAt(pts, cum, Math.max(0, Math.min(km, total - 0.03)));
  const b = pointAt(pts, cum, Math.min(total, Math.max(km, 0) + 0.03));
  return { lat: p[0], lng: p[1], heading: a && b && (a[0] !== b[0] || a[1] !== b[1]) ? bearing(a, b) : null };
}

function split(pts, cum, km) {
  if (km <= 0) return [[], pts];
  const i = idxAt(cum, km);
  const p = pointAt(pts, cum, km);
  return [[...pts.slice(0, i + 1), p], [p, ...pts.slice(i + 1)]];
}

function line(points, props = {}) {
  return { type: "Feature", properties: props, geometry: { type: "LineString", coordinates: points.map((p) => [p[1], p[0]]) } };
}

function fc(features) {
  return { type: "FeatureCollection", features };
}

/** A point on ``pts`` far from all the ``others`` lines: where its time callout goes. */
function uniquePoint(pts, others) {
  if (!pts || pts.length < 2) return null;
  let best = null, bestD = -1;
  const step = Math.max(1, Math.floor(pts.length / 40));
  for (let i = Math.floor(pts.length * 0.15); i < pts.length * 0.85; i += step) {
    let d = Infinity;
    for (const o of others) for (let j = 0; j < o.length; j += Math.max(1, Math.floor(o.length / 80))) d = Math.min(d, hav(pts[i], o[j]));
    if (d > bestD) [best, bestD] = [pts[i], d];
  }
  return best || pts[Math.floor(pts.length / 2)];
}
