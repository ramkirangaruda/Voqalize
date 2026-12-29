// Which server do the pages talk to, and as whom? Loaded before every other script.
//
// 1. The address. In a browser the pages come from the server itself, so "/api/..." goes to the
//    same place. Inside the Android app the pages are in the APK and the server is elsewhere (the
//    start screen keeps its address), so the same calls are sent there.
// 2. The sign-in (backend/app/auth.py). The page says which it needs, <html data-signin="owner">
//    or "driver". Calls to /api wait until there is one, then carry it as "Authorization: Bearer".
//    It is kept per server address, so typing another server's address never sends it there.
//    Never in a URL, so it does not end up in logs or browser history.
//
// Pictures that need the sign-in are written <img data-auth-src="/api/..."> and filled in here.
(function () {
  "use strict";
  var base = "";
  try {
    base = (localStorage.getItem("saathi-base") || "").replace(/\/+$/, "");
  } catch (e) {}
  var need = document.documentElement.dataset.signin || "driver";
  globalThis.SAATHI_BASE = base;
  try {
    localStorage.removeItem("saathi-fleet-key"); // older versions kept the fleet key itself here
  } catch (e) {}

  // ── the saved sign-in ───────────────────────────────────────────────────
  var STORE = "saathi-signin";
  var here = function () {
    return globalThis.SAATHI_BASE || location.origin;
  };
  var readAll = function () {
    try {
      return JSON.parse(localStorage.getItem(STORE) || "{}") || {};
    } catch (e) {
      return {};
    }
  };
  function save(role, value) {
    var all = readAll();
    var mine = (all[here()] = all[here()] || {});
    if (value) mine[role] = value;
    else delete mine[role];
    try {
      localStorage.setItem(STORE, JSON.stringify(all));
    } catch (e) {}
  }
  var qs = new URLSearchParams(location.search);
  function pick() {
    var mine = readAll()[here()] || {};
    if (need === "owner") return mine.owner ? { role: "owner", token: mine.owner.token } : null;
    var d = mine.driver;
    // The owner may open any truck's driver screen; a driver's phone has one truck.
    if (d && !(mine.owner && qs.get("truck") && qs.get("truck") !== d.truck)) return { role: "driver", token: d.token, truck: d.truck };
    return mine.owner ? { role: "owner", token: mine.owner.token } : null;
  }

  var session = pick();
  var open; // resolves when calls to /api may go out
  var ready = new Promise(function (r) {
    open = r;
  });

  // ── calls to our own server ─────────────────────────────────────────────
  var realFetch = globalThis.fetch.bind(globalThis);
  // "/api/..." or the same with the server's address in front; null for everyone else's.
  function ours(u) {
    if (typeof u !== "string") return null;
    var b = globalThis.SAATHI_BASE;
    if (b && u.indexOf(b + "/") === 0) return u.slice(b.length);
    return u.charAt(0) === "/" && u.charAt(1) !== "/" ? u : null;
  }
  function call(path, init) {
    var headers = new Headers((init && init.headers) || {});
    if (session) headers.set("Authorization", "Bearer " + session.token);
    return realFetch(globalThis.SAATHI_BASE + path, Object.assign({}, init, { headers: headers }));
  }
  globalThis.fetch = function (input, init) {
    var path = ours(input);
    if (path === null) return realFetch(input, init);
    if (path.indexOf("/static/") === 0) return realFetch(path, init); // carried in the APK
    if (path.indexOf("/api/") !== 0) return realFetch(globalThis.SAATHI_BASE + path, init);
    return ready.then(function () {
      var used = session && session.token;
      return call(path, init).then(function (r) {
        // Signed out elsewhere, expired, or disconnected by the owner.
        if (r.status === 401 && used && session && session.token === used) {
          save(session.role, null);
          session = null;
          begin();
        }
        return r;
      });
    });
  };

  // ── server-sent events ──────────────────────────────────────────────────
  // The browser's EventSource cannot send a header, so ours reads the stream with fetch.
  function Stream(url) {
    this.url = url;
    this.readyState = 0;
    this.onopen = this.onerror = this.onmessage = null;
    this._on = {};
    this._retry = 2000;
    this._fails = 0;
    this._run();
  }
  Stream.prototype.addEventListener = function (type, fn) {
    (this._on[type] = this._on[type] || []).push(fn);
  };
  Stream.prototype.removeEventListener = function (type, fn) {
    this._on[type] = (this._on[type] || []).filter(function (f) {
      return f !== fn;
    });
  };
  Stream.prototype.close = function () {
    this.readyState = 2;
    if (this._abort) this._abort.abort();
  };
  Stream.prototype._emit = function (type, data) {
    var e = new MessageEvent(type, { data: data });
    if (type === "message" && this.onmessage) this.onmessage(e);
    (this._on[type] || []).forEach(function (f) {
      try {
        f(e);
      } catch (err) {
        console.error(err);
      }
    });
  };
  Stream.prototype._block = function (text) {
    var type = "message";
    var data = [];
    text.split("\n").forEach(function (line) {
      var i = line.indexOf(":");
      if (i === 0 || !line) return;
      var k = i < 0 ? line : line.slice(0, i);
      var v = i < 0 ? "" : line.slice(i + 1).replace(/^ /, "");
      if (k === "event") type = v;
      else if (k === "data") data.push(v);
      else if (k === "retry" && /^\d+$/.test(v)) this._retry = +v;
    }, this);
    if (data.length) this._emit(type, data.join("\n"));
  };
  Stream.prototype._run = async function () {
    while (this.readyState !== 2) {
      try {
        this._abort = new AbortController();
        var r = await globalThis.fetch(this.url, { headers: { Accept: "text/event-stream" }, signal: this._abort.signal, cache: "no-store" });
        if (!r.ok || !r.body) throw new Error("HTTP " + r.status);
        this.readyState = 1;
        this._fails = 0;
        if (this.onopen) this.onopen(new Event("open"));
        var reader = r.body.getReader();
        var dec = new TextDecoder();
        var buf = "";
        for (;;) {
          var part = await reader.read();
          if (part.done) break;
          buf = (buf + dec.decode(part.value, { stream: true })).replace(/\r\n/g, "\n");
          var end;
          while ((end = buf.indexOf("\n\n")) >= 0) {
            this._block(buf.slice(0, end));
            buf = buf.slice(end + 2);
          }
        }
      } catch (e) {}
      if (this.readyState === 2) return;
      this.readyState = 0;
      if (this.onerror) this.onerror(new Event("error"));
      this._fails++;
      var wait = Math.min(15000, this._retry * Math.pow(1.6, Math.min(this._fails - 1, 6)));
      await new Promise(function (ok) {
        setTimeout(ok, wait);
      });
    }
  };
  globalThis.EventSource = Stream;

  // ── pictures ────────────────────────────────────────────────────────────
  var pictures = new Map(); // address -> promise of something an <img> can show
  function picture(path) {
    if (!pictures.has(path)) {
      if (pictures.size > 150) {
        var oldest = pictures.keys().next().value;
        pictures.get(oldest).then(function (u) {
          if (u.indexOf("blob:") === 0) URL.revokeObjectURL(u);
        }, function () {});
        pictures.delete(oldest);
      }
      var p = globalThis.fetch(path).then(async function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        if ((r.headers.get("content-type") || "").indexOf("json") >= 0) {
          var u = (await r.json()).url; // a picture held elsewhere (Mapillary)
          if (!/^https:\/\//.test(u)) throw new Error("bad address");
          return u;
        }
        return URL.createObjectURL(await r.blob());
      });
      p.catch(function () {
        pictures.delete(path);
      });
      pictures.set(path, p);
    }
    return pictures.get(path);
  }
  function fill(img) {
    var path = img.getAttribute("data-auth-src");
    img.removeAttribute("data-auth-src");
    if (!path || path.indexOf("/api/") !== 0) return;
    var gone = function () {
      var d = document.createElement("div");
      d.className = "nophoto";
      d.textContent = "📷";
      img.replaceWith(d);
    };
    picture(path).then(function (u) {
      img.onerror = gone;
      img.src = u;
      var a = img.closest("a[data-auth-link]");
      if (a) a.href = u;
    }, gone);
  }
  new MutationObserver(function (list) {
    list.forEach(function (c) {
      c.addedNodes.forEach(function (n) {
        if (n.nodeType !== 1) return;
        if (n.matches("img[data-auth-src]")) fill(n);
        n.querySelectorAll("img[data-auth-src]").forEach(fill);
      });
    });
  }).observe(document.documentElement, { childList: true, subtree: true });

  // ── signing in ──────────────────────────────────────────────────────────
  var WORDS = {
    en: { driver: "Connect this phone", askDriver: "Type the code your fleet owner gave you.", go: "Connect", wrong: "That code is wrong or has expired. Ask for a new one.", many: "Too many tries. Wait ten minutes.", net: "Could not reach the server. Check the internet and try again." },
    hi: { driver: "यह फ़ोन जोड़ें", askDriver: "ट्रक मालिक का दिया हुआ कोड लिखिए।", go: "जोड़ें", wrong: "कोड ग़लत है या पुराना हो गया है। नया कोड माँगिए।", many: "बहुत बार कोशिश हुई। दस मिनट रुकिए।", net: "सर्वर तक नहीं पहुँच पाए। इंटरनेट देखकर फिर कोशिश कीजिए।" },
    ta: { driver: "இந்த போனை இணைக்கவும்", askDriver: "லாரி உரிமையாளர் கொடுத்த குறியீட்டை எழுதுங்கள்.", go: "இணை", wrong: "குறியீடு தவறு அல்லது காலாவதியானது. புதியது கேளுங்கள்.", many: "பல முறை முயன்றுவிட்டீர்கள். பத்து நிமிடம் காத்திருங்கள்.", net: "சர்வரை அடைய முடியவில்லை. இணையத்தைச் சரிபார்த்து மீண்டும் முயலுங்கள்." },
    kn: { driver: "ಈ ಫೋನ್ ಜೋಡಿಸಿ", askDriver: "ಲಾರಿ ಮಾಲೀಕರು ಕೊಟ್ಟ ಕೋಡ್ ಬರೆಯಿರಿ.", go: "ಜೋಡಿಸಿ", wrong: "ಕೋಡ್ ತಪ್ಪಾಗಿದೆ ಅಥವಾ ಅವಧಿ ಮುಗಿದಿದೆ. ಹೊಸದನ್ನು ಕೇಳಿ.", many: "ತುಂಬಾ ಸಲ ಪ್ರಯತ್ನಿಸಿದ್ದೀರಿ. ಹತ್ತು ನಿಮಿಷ ಕಾಯಿರಿ.", net: "ಸರ್ವರ್ ಸಿಗುತ್ತಿಲ್ಲ. ಇಂಟರ್ನೆಟ್ ನೋಡಿ ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ." },
  };
  function el(tag, css, text) {
    var e = document.createElement(tag);
    if (css) e.style.cssText = css;
    if (text) e.textContent = text;
    return e;
  }

  function post(path, body) {
    return realFetch(globalThis.SAATHI_BASE + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  }
  // Signed in: start the page again, so every script begins with the right truck and role.
  function restart(truck) {
    var u = new URL(location.href);
    u.hash = "";
    if (truck) u.searchParams.set("truck", truck);
    if (u.href === location.href) location.reload();
    else location.replace(u.href);
  }
  // -> "" when signed in, else what went wrong
  async function signIn(role, secret) {
    var phone = /Android [\d.]+; ([^;)]+)/.exec(navigator.userAgent);
    var r;
    try {
      r = role === "owner" ? await post("/api/auth/login", { key: secret }) : await post("/api/auth/pair", { code: secret, label: (phone ? phone[1] : "Browser").slice(0, 60) });
    } catch (e) {
      return "net";
    }
    if (r.status === 503) return "setup";
    if (r.status === 429) return "many";
    if (!r.ok) return r.status >= 500 ? "net" : "wrong";
    var s = await r.json();
    save(role, { token: s.token, truck: s.truck });
    restart(role === "driver" ? s.truck : null);
    return "";
  }

  var shown = null;
  function form(setup) {
    if (shown) return;
    if (!document.body) return void document.addEventListener("DOMContentLoaded", function () { form(setup); }, { once: true });
    var W = WORDS[qs.get("lang")] || WORDS.en;
    var owner = need === "owner";
    var own = { title: "Fleet desk sign-in", ask: "Type the fleet key (FLEET_KEY on the server).", go: "Sign in", wrong: "That is not the fleet key.", many: W.many, net: W.net };
    var T = owner ? own : { title: W.driver, ask: W.askDriver, go: W.go, wrong: W.wrong, many: W.many, net: W.net };
    shown = el("div", "position:fixed;inset:0;z-index:100000;display:grid;place-items:center;background:rgba(15,17,21,.72);padding:16px;font:16px/1.45 system-ui,sans-serif");
    shown.id = "signin";
    var f = el("form", "background:#fff;color:#16181d;border-radius:18px;padding:22px;width:min(380px,100%);box-sizing:border-box;box-shadow:0 12px 40px rgba(0,0,0,.35)");
    f.append(el("h2", "margin:0 0 6px;font-size:21px;color:#16181d", T.title), el("p", "margin:0 0 14px;color:#4b5261", setup ? "" : T.ask));
    var msg = el("p", "margin:12px 0 0;color:#b3261e;min-height:1.4em");
    msg.setAttribute("role", "alert");
    if (setup) {
      f.querySelector("p").textContent = "This server is locked until its owner sets FLEET_KEY: a password of at least 12 characters, in the server's environment. Then reload this page.";
    } else {
      var input = el("input", "font:inherit;font-size:20px;width:100%;box-sizing:border-box;padding:12px;border:1.5px solid #9aa3b2;border-radius:10px;background:#fff;color:#16181d" + (owner ? "" : ";letter-spacing:.12em;text-transform:uppercase"));
      input.type = owner ? "password" : "text";
      input.autocomplete = owner ? "current-password" : "off";
      input.setAttribute("aria-label", T.ask);
      input.setAttribute("autocapitalize", owner ? "off" : "characters");
      if (!owner) input.placeholder = "ABCD-2345";
      var b = el("button", "font:inherit;font-weight:700;width:100%;margin-top:12px;padding:13px;border:0;border-radius:12px;background:#0a7d4f;color:#fff", T.go);
      f.append(input, b);
      f.onsubmit = async function (e) {
        e.preventDefault();
        if (!input.value.trim() || b.disabled) return;
        b.disabled = true;
        msg.textContent = "";
        var bad = await signIn(need, input.value.trim());
        b.disabled = false;
        if (bad) msg.textContent = T[bad] || T.net;
      };
      setTimeout(function () { input.focus(); }, 50);
    }
    f.append(msg);
    shown.append(f);
    document.body.append(shown);
  }

  async function begin() {
    if (session) return open();
    // No sign-in saved. On the owner's own computer, with no key set, none is needed.
    for (;;) {
      try {
        var r = await realFetch(globalThis.SAATHI_BASE + "/api/auth/me", { cache: "no-store" });
        if (r.ok) {
          var me = await r.json();
          if (me.role) return open();
          return form(me.setup);
        }
        if (r.status === 429) return form(false);
      } catch (e) {}
      await new Promise(function (ok) { setTimeout(ok, 3000); });
    }
  }

  globalThis.SaathiAuth = {
    // For native.js, which sends GPS with the phone's own HTTP client.
    headers: function () {
      return session ? { Authorization: "Bearer " + session.token } : {};
    },
    get truck() {
      return session && session.role === "driver" ? session.truck : null;
    },
    get isDriver() {
      return !!session && session.role === "driver";
    },
    signOut: async function () {
      var was = session;
      if (!was) return;
      await call("/api/auth/logout", { method: "POST" }).catch(function () {});
      save(was.role, null);
      restart(null);
    },
  };

  // A link from the owner: /driver#pair=CODE. The part after # is never sent to a server.
  var invite = /^#pair=([\w-]{6,20})$/.exec(location.hash);
  if (invite && need === "driver") {
    history.replaceState(null, "", location.pathname + location.search);
    signIn("driver", invite[1]).then(function (bad) {
      if (!bad) return;
      if (session) begin();
      else form(bad === "setup");
    });
  } else if (session && session.truck && qs.get("truck") !== session.truck && document.documentElement.dataset.truckInUrl !== undefined) {
    restart(session.truck);
  } else begin();
})();
