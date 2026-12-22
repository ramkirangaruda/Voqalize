// Which server do the pages talk to?
//
// In a browser the pages are served by the server itself, so every "/api/..." call goes to the
// same place and nothing needs doing. Inside the Android app the pages are carried in the APK
// and the server is somewhere else (its address is kept by the app's start screen). This small
// script, loaded before everything else, sends those same calls to that address.
(function () {
  var base = "";
  try {
    base = (localStorage.getItem("saathi-base") || "").replace(/\/+$/, "");
  } catch (e) {}
  globalThis.SAATHI_BASE = base;
  if (!base) return;
  var mine = function (u) {
    return typeof u === "string" && u.charAt(0) === "/" && u.charAt(1) !== "/" && u.indexOf("/static/") !== 0;
  };
  var realFetch = globalThis.fetch.bind(globalThis);
  globalThis.fetch = function (input, init) {
    return realFetch(mine(input) ? base + input : input, init);
  };
  if (globalThis.EventSource) {
    var RealES = globalThis.EventSource;
    globalThis.EventSource = function (url, opts) {
      return new RealES(mine(url) ? base + url : url, opts);
    };
    globalThis.EventSource.prototype = RealES.prototype;
  }
})();
