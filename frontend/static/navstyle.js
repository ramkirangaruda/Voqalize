// The driver map's look, day and night: a clean navigation-style map drawn from OpenStreetMap
// vector tiles (OpenMapTiles schema, served free and without a key by OpenFreeMap).
//
// Our own style, written for this app: light land, white streets, yellow highways, blue water;
// a dark navy version for night driving. Labels use English/Latin names because the map
// renderer cannot shape Devanagari or Kannada text (the app's own words are in the driver's
// language; only street names on the map are Latin).
//
// Tiles and fonts are fetched through the "saathi" protocol (see tilecache.js), which keeps a
// copy on the phone so the map still shows along a route when the signal drops.

export const TILES = "saathi://tiles.openfreemap.org/planet/latest/{z}/{x}/{y}.pbf";
export const GLYPHS = "saathi://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf";
export const ATTRIBUTION =
  '<a href="https://openfreemap.org" target="_blank" rel="noopener">OpenFreeMap</a> · ' +
  '<a href="https://www.openmaptiles.org/" target="_blank" rel="noopener">© OpenMapTiles</a> · ' +
  'Data <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">© OpenStreetMap contributors</a>';

const PALETTE = {
  day: {
    land: "#f3f3ef",
    residential: "#ecebe6",
    industrial: "#ebe7f0",
    park: "#cdeac0",
    wood: "#c2e3b2",
    water: "#a3cdf5",
    waterLine: "#8fc0ee",
    building: "#e3e1dc",
    buildingLine: "#d5d2cc",
    minor: "#ffffff",
    minorCase: "#d9dbdf",
    street: "#ffffff",
    streetCase: "#cfd3d8",
    primary: "#fff4c2",
    primaryCase: "#e9c96b",
    motorway: "#fcd56b",
    motorwayCase: "#d9a637",
    rail: "#c2c4c8",
    boundary: "#a6a3b8",
    label: "#5b6068",
    labelStrong: "#2f3338",
    halo: "#ffffff",
    roadLabel: "#4d5259",
    waterLabel: "#3b78b8",
    poi: "#7a7f87",
  },
  night: {
    land: "#1b2433",
    residential: "#1e2838",
    industrial: "#20283a",
    park: "#1c3329",
    wood: "#1b3127",
    water: "#0d1a2c",
    waterLine: "#0f2036",
    building: "#253043",
    buildingLine: "#2c384d",
    minor: "#2c3649",
    minorCase: "#1b2433",
    street: "#36425a",
    streetCase: "#1b2433",
    primary: "#4a556c",
    primaryCase: "#1b2433",
    motorway: "#8a7440",
    motorwayCase: "#3a3220",
    rail: "#3b4558",
    boundary: "#56607a",
    label: "#9aa6b8",
    labelStrong: "#d4dae4",
    halo: "#1b2433",
    roadLabel: "#aab4c4",
    waterLabel: "#5d86b8",
    poi: "#8792a3",
  },
};

const NAME = ["coalesce", ["get", "name:en"], ["get", "name_en"], ["get", "name:latin"], ["get", "name"]];
const REGULAR = ["Noto Sans Regular"];
const BOLD = ["Noto Sans Bold"];

// Road widths in pixels by zoom, per road group.
const W = {
  minor: ["interpolate", ["exponential", 1.5], ["zoom"], 12, 0.5, 14, 2, 16, 6, 18, 16, 20, 40],
  street: ["interpolate", ["exponential", 1.5], ["zoom"], 10, 0.6, 12, 1.4, 14, 3, 16, 8, 18, 20, 20, 48],
  primary: ["interpolate", ["exponential", 1.5], ["zoom"], 7, 0.6, 10, 1.6, 12, 2.6, 14, 5, 16, 10, 18, 24, 20, 56],
  motorway: ["interpolate", ["exponential", 1.5], ["zoom"], 5, 0.6, 8, 1.4, 10, 2.4, 12, 3.4, 14, 6, 16, 12, 18, 28, 20, 64],
};
// The casing (outline) of a road: the same stops, ``extra`` pixels wider once the road is wide enough to show it.
const casing = (w, extra) => ["interpolate", ["exponential", 1.5], ["zoom"], ...w.slice(3).map((v, i) => (i % 2 === 0 ? v : v + (v > 1 ? extra : extra / 2)))];

const GROUPS = [
  { id: "minor", classes: ["minor", "service", "track"], min: 12, case: "minorCase", fill: "minor", w: W.minor },
  { id: "street", classes: ["tertiary", "secondary"], min: 9, case: "streetCase", fill: "street", w: W.street },
  { id: "primary", classes: ["primary", "trunk"], min: 6, case: "primaryCase", fill: "primary", w: W.primary },
  { id: "motorway", classes: ["motorway"], min: 4, case: "motorwayCase", fill: "motorway", w: W.motorway },
];

export function buildStyle(theme = "day") {
  const c = PALETTE[theme] || PALETTE.day;
  const layers = [
    { id: "land", type: "background", paint: { "background-color": c.land } },
    { id: "residential", type: "fill", source: "omt", "source-layer": "landuse", filter: ["in", ["get", "class"], ["literal", ["residential", "suburb", "neighbourhood"]]], paint: { "fill-color": c.residential } },
    { id: "industrial", type: "fill", source: "omt", "source-layer": "landuse", filter: ["in", ["get", "class"], ["literal", ["industrial", "commercial", "retail"]]], paint: { "fill-color": c.industrial } },
    { id: "wood", type: "fill", source: "omt", "source-layer": "landcover", filter: ["in", ["get", "class"], ["literal", ["wood", "forest"]]], paint: { "fill-color": c.wood } },
    { id: "grass", type: "fill", source: "omt", "source-layer": "landcover", filter: ["in", ["get", "class"], ["literal", ["grass", "farmland", "scrub"]]], paint: { "fill-color": c.park, "fill-opacity": 0.6 } },
    { id: "park", type: "fill", source: "omt", "source-layer": "park", paint: { "fill-color": c.park } },
    { id: "water", type: "fill", source: "omt", "source-layer": "water", paint: { "fill-color": c.water } },
    { id: "waterway", type: "line", source: "omt", "source-layer": "waterway", paint: { "line-color": c.waterLine, "line-width": ["interpolate", ["linear"], ["zoom"], 8, 0.5, 14, 2, 18, 6] } },
    { id: "building", type: "fill", source: "omt", "source-layer": "building", minzoom: 14.5, paint: { "fill-color": c.building, "fill-outline-color": c.buildingLine } },
    {
      id: "rail",
      type: "line",
      source: "omt",
      "source-layer": "transportation",
      minzoom: 11,
      filter: ["in", ["get", "class"], ["literal", ["rail", "transit"]]],
      paint: { "line-color": c.rail, "line-width": ["interpolate", ["linear"], ["zoom"], 11, 0.6, 16, 2], "line-dasharray": [3, 2] },
    },
  ];
  // Casings first, then fills, lowest class first, so junctions join cleanly.
  for (const g of GROUPS) {
    layers.push({
      id: `${g.id}-case`,
      type: "line",
      source: "omt",
      "source-layer": "transportation",
      minzoom: g.min,
      filter: ["all", ["in", ["get", "class"], ["literal", g.classes]], ["!=", ["get", "brunnel"], "tunnel"]],
      layout: { "line-join": "round", "line-cap": "round" },
      paint: { "line-color": c[g.case], "line-width": casing(g.w, 2) },
    });
  }
  for (const g of GROUPS) {
    layers.push({
      id: `${g.id}-fill`,
      type: "line",
      source: "omt",
      "source-layer": "transportation",
      minzoom: g.min,
      filter: ["in", ["get", "class"], ["literal", g.classes]],
      layout: { "line-join": "round", "line-cap": "round" },
      paint: { "line-color": c[g.fill], "line-width": g.w },
    });
  }
  layers.push(
    { id: "boundary", type: "line", source: "omt", "source-layer": "boundary", filter: ["<=", ["get", "admin_level"], 4], paint: { "line-color": c.boundary, "line-width": 1, "line-dasharray": [4, 2] } },
    {
      id: "water-label",
      type: "symbol",
      source: "omt",
      "source-layer": "water_name",
      layout: { "text-field": NAME, "text-font": REGULAR, "text-size": 12 },
      paint: { "text-color": c.waterLabel, "text-halo-color": c.halo, "text-halo-width": 1.2 },
    },
    {
      id: "road-label",
      type: "symbol",
      source: "omt",
      "source-layer": "transportation_name",
      minzoom: 13,
      layout: {
        "symbol-placement": "line",
        "text-field": NAME,
        "text-font": REGULAR,
        "text-size": ["interpolate", ["linear"], ["zoom"], 13, 10, 18, 14],
        "text-max-angle": 30,
        "symbol-spacing": 300,
      },
      paint: { "text-color": c.roadLabel, "text-halo-color": c.halo, "text-halo-width": 1.6 },
    },
    {
      // Highway numbers (NH44, SH17) in a small box-like halo on the big roads.
      id: "road-ref",
      type: "symbol",
      source: "omt",
      "source-layer": "transportation_name",
      minzoom: 8,
      filter: ["all", ["has", "ref"], ["in", ["get", "class"], ["literal", ["motorway", "trunk", "primary"]]]],
      layout: {
        "symbol-placement": "line",
        "text-field": ["get", "ref"],
        "text-font": BOLD,
        "text-size": 11,
        "text-rotation-alignment": "viewport",
        "symbol-spacing": 500,
      },
      paint: { "text-color": theme === "night" ? "#1b2433" : "#ffffff", "text-halo-color": theme === "night" ? "#c9a85a" : "#2f7d5b", "text-halo-width": 4 },
    },
    {
      id: "poi-fuel",
      type: "symbol",
      source: "omt",
      "source-layer": "poi",
      minzoom: 14,
      filter: ["in", ["get", "class"], ["literal", ["fuel"]]],
      layout: { "text-field": ["concat", "Fuel · ", NAME], "text-font": REGULAR, "text-size": 11, "text-optional": true },
      paint: { "text-color": c.poi, "text-halo-color": c.halo, "text-halo-width": 1.2 },
    },
    {
      id: "place-small",
      type: "symbol",
      source: "omt",
      "source-layer": "place",
      minzoom: 11,
      filter: ["in", ["get", "class"], ["literal", ["suburb", "neighbourhood", "village", "hamlet", "quarter"]]],
      layout: { "text-field": NAME, "text-font": REGULAR, "text-size": ["interpolate", ["linear"], ["zoom"], 11, 10, 16, 13], "text-max-width": 8 },
      paint: { "text-color": c.label, "text-halo-color": c.halo, "text-halo-width": 1.4 },
    },
    {
      id: "place-town",
      type: "symbol",
      source: "omt",
      "source-layer": "place",
      filter: ["in", ["get", "class"], ["literal", ["town", "city"]]],
      layout: { "text-field": NAME, "text-font": BOLD, "text-size": ["interpolate", ["linear"], ["zoom"], 5, 11, 10, 14, 14, 18], "text-max-width": 8 },
      paint: { "text-color": c.labelStrong, "text-halo-color": c.halo, "text-halo-width": 1.6 },
    },
  );
  return {
    version: 8,
    name: `saathi-${theme}`,
    glyphs: GLYPHS,
    sources: {
      omt: { type: "vector", tiles: [TILES], minzoom: 0, maxzoom: 14, attribution: ATTRIBUTION },
    },
    layers,
  };
}

// When the vector tiles cannot be reached at all (the tile host is down or blocked), plain
// OpenStreetMap picture tiles are the fallback. They do not rotate as nicely (labels turn with
// the map) but the driver still sees roads.
export function rasterStyle(theme = "day") {
  return {
    version: 8,
    name: `saathi-raster-${theme}`,
    glyphs: GLYPHS,
    sources: {
      osm: {
        type: "raster",
        tiles: ["saathi://tile.openstreetmap.org/{z}/{x}/{y}.png"],
        tileSize: 256,
        maxzoom: 19,
        attribution: 'Map © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap contributors</a>',
      },
    },
    layers: [
      { id: "land", type: "background", paint: { "background-color": theme === "night" ? "#1b2433" : "#f3f3ef" } },
      { id: "osm", type: "raster", source: "osm", paint: theme === "night" ? { "raster-brightness-max": 0.55, "raster-saturation": -0.6, "raster-contrast": 0.1 } : {} },
    ],
  };
}
