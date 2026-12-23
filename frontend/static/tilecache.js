// Map tiles and fonts kept on the phone, so the map keeps showing when the signal drops.
//
// The driver map asks for "saathi://host/path" instead of "https://host/path". This module
// answers those requests: from the phone's own cache when it has the file, otherwise from the
// network (and keeps a copy). When a trip starts, the tiles along the route are fetched ahead,
// a few at a time, within OpenFreeMap's rules for offline downloads (at most 3,000 tiles and
// 4 requests at once per download).
//
// Uses the browser's Cache Storage. It exists on https pages, on localhost, and inside the
// Android app; on a plain-http page (a laptop on the LAN) it is missing and every request
// simply goes to the network.

const CACHE = "saathi-map-v1";
const MAX_ENTRIES = 6000; // about 150-250 MB of vector tiles at most; oldest go first
const FRESH_DAYS = 21; // after this a cached tile is refreshed when the network is there
const PREFETCH_MAX = 2500;
const PARALLEL = 4;

export const stats = { hit: 0, miss: 0, net: 0, failed: 0, offlineServed: 0, saved: 0, prefetch: { done: 0, total: 0 } };
let cachePromise = null;
const cache = () => (cachePromise ??= ("caches" in globalThis ? caches.open(CACHE).catch(() => null) : Promise.resolve(null)));
let puts = 0;

function realUrl(u) {
  return "https://" + u.replace(/^saathi:\/\//, "");
}

async function fetchWithTimeout(url, signal, ms) {
  const ac = new AbortController();
  const t = setTimeout(() => ac.abort(), ms);
  const stop = () => ac.abort();
  signal?.addEventListener?.("abort", stop);
  try {
    return await fetch(url, { signal: ac.signal, mode: "cors", credentials: "omit" });
  } finally {
    clearTimeout(t);
    signal?.removeEventListener?.("abort", stop);
  }
}

async function keep(c, url, buf, type) {
  if (!c) return;
  try {
    await c.put(url, new Response(buf.slice(0), { headers: { "content-type": type || "application/octet-stream", "x-saved": String(Date.now()) } }));
    stats.saved++;
    if (++puts % 200 === 0) trim(c);
  } catch {
    /* storage full or refused: the map still works from the network */
  }
}

async function trim(c) {
  try {
    const keys = await c.keys();
    const extra = keys.length - MAX_ENTRIES;
    for (let i = 0; i < extra; i++) await c.delete(keys[i]); // oldest first (insertion order)
  } catch {}
}

/** Bytes for a URL: cache first, network second; an old cached copy is used when offline. */
export async function getBytes(url, signal) {
  const c = await cache();
  let hit = null;
  if (c) {
    try {
      hit = await c.match(url);
    } catch {}
  }
  if (hit) {
    const age = Date.now() - Number(hit.headers.get("x-saved") || 0);
    if (age < FRESH_DAYS * 864e5 || !navigator.onLine) {
      stats.hit++;
      return hit.arrayBuffer();
    }
  }
  stats.miss++;
  try {
    const r = await fetchWithTimeout(url, signal, hit ? 4000 : 12000);
    if (r.status === 204 || r.status === 404) return new ArrayBuffer(0); // no data there (sea, outside the map)
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const buf = await r.arrayBuffer();
    stats.net++;
    keep(c, url, buf, r.headers.get("content-type"));
    return buf;
  } catch (e) {
    if (hit) {
      stats.offlineServed++;
      return hit.arrayBuffer();
    }
    stats.failed++;
    throw e;
  }
}

let installed = false;
/** Teach the map library the "saathi://" addresses. */
export function installTileCache(maplibregl) {
  if (installed) return;
  installed = true;
  maplibregl.addProtocol("saathi", async (params, abortController) => {
    const data = await getBytes(realUrl(params.url), abortController?.signal);
    return { data };
  });
}

// ── fetching the route's tiles ahead of time ─────────────────────────────

function tileOf(lat, lng, z) {
  const n = 2 ** z;
  const x = Math.floor(((lng + 180) / 360) * n);
  const r = (lat * Math.PI) / 180;
  const y = Math.floor(((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * n);
  return [Math.min(n - 1, Math.max(0, x)), Math.min(n - 1, Math.max(0, y))];
}

/** Tile addresses that cover a line of [lat, lng] points at a few zooms, with a margin. */
export function corridorTiles(points, template, zooms = [[8, 0], [10, 0], [12, 1], [14, 1]]) {
  const out = new Set();
  for (const [z, pad] of zooms) {
    // Walk the line in short steps so no tile it crosses is skipped.
    for (let i = 0; i < points.length; i++) {
      const a = points[i];
      const b = points[i + 1] || a;
      const steps = Math.max(1, Math.ceil(Math.max(Math.abs(b[0] - a[0]), Math.abs(b[1] - a[1])) / (180 / 2 ** z / 4)));
      for (let s = 0; s <= steps; s++) {
        const f = s / steps;
        const [x, y] = tileOf(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, z);
        for (let dx = -pad; dx <= pad; dx++) for (let dy = -pad; dy <= pad; dy++) out.add(template.replace("{z}", z).replace("{x}", x + dx).replace("{y}", y + dy));
      }
    }
  }
  return [...out];
}

let prefetchRun = 0;
/** Fetch (and keep) every tile along the route, 4 at a time. Calls onProgress(done, total). */
export async function prefetchRoute(points, templates, extra = [], onProgress = () => {}) {
  const c = await cache();
  if (!c || !points?.length) return { done: 0, total: 0, skipped: !c };
  const run = ++prefetchRun;
  let urls = [...extra.map(realUrl)];
  for (const t of templates) urls.push(...corridorTiles(points, realUrl(t)));
  urls = [...new Set(urls)].slice(0, PREFETCH_MAX);
  let done = 0;
  stats.prefetch = { done, total: urls.length };
  let next = 0;
  const worker = async () => {
    while (next < urls.length && run === prefetchRun) {
      const url = urls[next++];
      try {
        if (!(await c.match(url))) await getBytes(url);
      } catch {}
      done++;
      stats.prefetch = { done, total: urls.length };
      if (done % 10 === 0 || done === urls.length) onProgress(done, urls.length);
    }
  };
  await Promise.all(Array.from({ length: PARALLEL }, worker));
  return { done, total: urls.length };
}
