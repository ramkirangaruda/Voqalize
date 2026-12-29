// Show only the trucks and the honesty note that match the road data the server loaded.
fetch("/healthz").then(function (r) { return r.json(); }).then(function (h) {
  if (h.trucks.indexOf("T4") >= 0) document.getElementById("t4card").style.display = "";
  var el = document.getElementById("roadnote");
  if (!el) return;
  if (h.roads === "osm") {
    el.textContent = "The roads are real OpenStreetMap data (downloaded " + ((h.roads_meta && h.roads_meta.fetched) || "earlier") + "), cached on the server. Truck rules come from OpenStreetMap tags plus driver reports. OpenStreetMap has few height and weight tags in India, so many restrictions only appear once a driver reports them.";
  }
}).catch(function () {});
