// If a page script fails to load (for example a stale cached file), say so instead of showing a blank map.
(function () {
  function sayBroken(msg) {
    if (document.getElementById("broken")) return;
    var d = document.createElement("div");
    d.id = "broken";
    d.style.cssText = "position:fixed;z-index:9999;left:50%;top:12px;transform:translateX(-50%);background:#b3261e;color:#fff;padding:10px 16px;border-radius:12px;font:14px system-ui;max-width:90%";
    d.textContent = "This page didn't load properly (" + msg + "). Press Ctrl+Shift+R to reload it fresh.";
    document.body.appendChild(d);
  }
  window.addEventListener("error", function (e) { if (e.message) sayBroken(e.message); });
  window.addEventListener("unhandledrejection", function (e) { sayBroken(String(e.reason)); });
  if (document.body.classList.contains("drv") && !window.maplibregl) sayBroken("map library missing");
})();
