// Music for the road (server: backend/app/music.py).
//
// Saathi does not play music itself. It picks something that suits the driver and the trip and
// opens it in the music app the driver already has:
//   - in the Android app, Android's "play from search": the music app starts playing the search
//     straight away (SaathiMusicPlugin.java), and pause / next song are sent as media keys;
//   - in a browser, an ordinary search link (YouTube Music, Spotify, JioSaavn or YouTube).
//
// While the truck is moving the panel shows one pick with one big button and nothing to read
// or set; choosing between picks and changing what the driver likes is for when it is stopped.
// By voice it works at any time: "गाने लगाओ", "பாட்டு போடு", "next song", "gaana band karo".
import { escapeHtml } from "./map.js?v=8";

const L10N = {
  en: {
    title: "Music", play: "Play", on: (app) => `on ${app}`, other: "Other apps", like: "Like", dislike: "Not this",
    moving: "Driving: one pick only. Say “next song” or “something else”. Change your music when stopped.",
    youLike: "What you like", langs: "Language", kinds: "Kind", eras: "Era", app: "Your music app",
    sayHint: "Or just tell Saathi: “I like old Tamil songs, no devotional”", save: "Save", saved: "Saved", nothing: "Nothing yet. Pick a few below or say it.",
    openIn: (app) => `Open in ${app}`, nowPlaying: "Music", pausedBrowser: "Pause it in your music app.",
    stoppedOnly: "You can change this when the truck is stopped.", refresh: "More picks",
  },
  hi: {
    title: "गाने", play: "चलाइए", on: (app) => `${app} पर`, other: "दूसरे ऐप", like: "पसंद", dislike: "यह नहीं",
    moving: "गाड़ी चल रही है: एक ही गाना-सूची। बोलिए “अगला गाना” या “कुछ और”। पसंद रुककर बदलिए।",
    youLike: "आपकी पसंद", langs: "भाषा", kinds: "किस्म", eras: "दौर", app: "आपका म्यूज़िक ऐप",
    sayHint: "या साथी को बोलिए: “मुझे पुराने गाने पसंद हैं, भजन नहीं”", save: "सेव", saved: "सेव हो गया", nothing: "अभी कुछ नहीं। नीचे चुनिए या बोलिए।",
    openIn: (app) => `${app} में खोलें`, nowPlaying: "गाने", pausedBrowser: "म्यूज़िक ऐप में रोकिए।",
    stoppedOnly: "यह गाड़ी रुकने पर बदल सकते हैं।", refresh: "और विकल्प",
  },
  ta: {
    title: "பாட்டு", play: "போடு", on: (app) => `${app}ல`, other: "மற்ற ஆப்கள்", like: "பிடிச்சது", dislike: "இது வேண்டாம்",
    moving: "வண்டி ஓடுது: ஒரே தேர்வு. “அடுத்த பாட்டு” அல்லது “வேற ஏதாவது” சொல்லுங்க. விருப்பத்தை நிறுத்தியதும் மாற்றுங்க.",
    youLike: "உங்க விருப்பம்", langs: "மொழி", kinds: "வகை", eras: "காலம்", app: "உங்க மியூசிக் ஆப்",
    sayHint: "அல்லது சாத்தியிடம் சொல்லுங்க: “எனக்கு பழைய தமிழ் பாட்டு பிடிக்கும்”", save: "சேமி", saved: "சேமித்தேன்", nothing: "இன்னும் இல்லை. கீழே தேர்வு செய்யுங்க அல்லது சொல்லுங்க.",
    openIn: (app) => `${app}ல திற`, nowPlaying: "பாட்டு", pausedBrowser: "மியூசிக் ஆப்பில் நிறுத்துங்க.",
    stoppedOnly: "வண்டி நின்றதும் மாற்றலாம்.", refresh: "மேலும்",
  },
  kn: {
    title: "ಹಾಡು", play: "ಹಾಕು", on: (app) => `${app}ನಲ್ಲಿ`, other: "ಬೇರೆ ಆಪ್‌ಗಳು", like: "ಇಷ್ಟ", dislike: "ಇದು ಬೇಡ",
    moving: "ಲಾರಿ ಚಲಿಸುತ್ತಿದೆ: ಒಂದೇ ಆಯ್ಕೆ. “ಮುಂದಿನ ಹಾಡು” ಅಥವಾ “ಬೇರೆ ಏನಾದರೂ” ಎಂದು ಹೇಳಿ. ನಿಂತಾಗ ಇಷ್ಟ ಬದಲಿಸಿ.",
    youLike: "ನಿಮ್ಮ ಇಷ್ಟ", langs: "ಭಾಷೆ", kinds: "ಬಗೆ", eras: "ಕಾಲ", app: "ನಿಮ್ಮ ಮ್ಯೂಸಿಕ್ ಆಪ್",
    sayHint: "ಅಥವಾ ಸಾಥಿಗೆ ಹೇಳಿ: “ನನಗೆ ಹಳೆಯ ಕನ್ನಡ ಹಾಡುಗಳು ಇಷ್ಟ, ಭಕ್ತಿ ಬೇಡ”", save: "ಉಳಿಸು", saved: "ಉಳಿಸಿದೆ", nothing: "ಇನ್ನೂ ಏನೂ ಇಲ್ಲ. ಕೆಳಗೆ ಆರಿಸಿ ಅಥವಾ ಹೇಳಿ.",
    openIn: (app) => `${app}ನಲ್ಲಿ ತೆರೆ`, nowPlaying: "ಹಾಡು", pausedBrowser: "ಮ್ಯೂಸಿಕ್ ಆಪ್‌ನಲ್ಲಿ ನಿಲ್ಲಿಸಿ.",
    stoppedOnly: "ಲಾರಿ ನಿಂತಾಗ ಬದಲಿಸಬಹುದು.", refresh: "ಇನ್ನಷ್ಟು",
  },
};
const LANG_NAMES = { hi: "हिंदी", ta: "தமிழ்", kn: "ಕನ್ನಡ", te: "తెలుగు", pa: "ਪੰਜਾਬੀ", bho: "भोजपुरी", ml: "മലയാളം", mr: "मराठी", en: "English" };
const KIND_NAMES = {
  en: { film: "Film", devotional: "Devotional", folk: "Folk", ghazal: "Ghazal", sufi: "Sufi", classical: "Classical", dance: "Dance", pop: "Pop" },
  hi: { film: "फ़िल्मी", devotional: "भजन", folk: "लोक गीत", ghazal: "ग़ज़ल", sufi: "सूफ़ी", classical: "शास्त्रीय", dance: "डांस", pop: "पॉप" },
  ta: { film: "சினிமா", devotional: "பக்தி", folk: "நாட்டுப்புற", ghazal: "கஜல்", sufi: "சூஃபி", classical: "கர்நாடக", dance: "குத்து", pop: "பாப்" },
  kn: { film: "ಸಿನಿಮಾ", devotional: "ಭಕ್ತಿ", folk: "ಜಾನಪದ", ghazal: "ಗಜಲ್", sufi: "ಸೂಫಿ", classical: "ಶಾಸ್ತ್ರೀಯ", dance: "ಡ್ಯಾನ್ಸ್", pop: "ಪಾಪ್" },
};
const ERA_NAMES = {
  en: { retro: "Old", "90s": "90s", "2000s": "2000s", new: "New" },
  hi: { retro: "पुराने", "90s": "90 के दशक", "2000s": "2000 के दशक", new: "नए" },
  ta: { retro: "பழைய", "90s": "90கள்", "2000s": "2000கள்", new: "புதிய" },
  kn: { retro: "ಹಳೆಯ", "90s": "90ರ ದಶಕ", "2000s": "2000ರ ದಶಕ", new: "ಹೊಸ" },
};

export class MusicPanel {
  /**
   * @param {object} o
   * @param {string} o.truckId
   * @param {() => string} o.lang       the page language (en, hi, ta, kn)
   * @param {() => boolean} o.isMoving  true while the truck is driving
   * @param {(level: string, title: string, body: string) => void} o.banner
   */
  constructor({ truckId, lang, isMoving, banner }) {
    this.truckId = truckId;
    this.lang = lang;
    this.isMoving = isMoving;
    this.banner = banner;
    this.data = null;
    this.current = null; // the pick last started
    this.native = globalThis.SaathiNative?.music || null;
    this.installed = null; // which music apps the phone has (app only)
    this.sheet = document.getElementById("musicSheet");
    this.body = document.getElementById("musicBody");
    this.sheet.addEventListener("click", (e) => e.target === this.sheet && this.close());
    this.sheet.querySelector("[data-close]")?.addEventListener("click", () => this.close());
    this.native?.apps?.().then((r) => (this.installed = r?.apps || null)).catch(() => {});
  }

  get t() {
    return L10N[this.lang()] || L10N.en;
  }

  async open() {
    this.sheet.classList.add("show");
    await this.load();
  }

  close() {
    this.sheet.classList.remove("show");
  }

  async load() {
    const hour = new Date().getHours();
    try {
      const r = await fetch(`/api/music/${this.truckId}?lang=${this.lang()}&hour=${hour}`);
      this.data = r.ok ? await r.json() : null;
    } catch {
      this.data = null;
    }
    this.render();
  }

  render() {
    const T = this.t;
    document.getElementById("musicTitle").textContent = T.title;
    const d = this.data;
    if (!d) {
      this.body.innerHTML = `<div class="muted">…</div>`;
      return;
    }
    const moving = this.isMoving() || d.moving;
    const picks = moving ? d.picks.slice(0, 1) : d.picks;
    let html = "";
    if (moving) html += `<div class="mu-note">${escapeHtml(T.moving)}</div>`;
    html += picks.map((p, i) => this.pickHtml(p, i === 0, moving)).join("");
    if (!moving) {
      html += `<button class="btn mu-more" data-more>${escapeHtml(T.refresh)}</button>`;
      html += this.prefsHtml(d.prefs);
    }
    this.body.innerHTML = html;
    this.body.querySelectorAll("[data-play]").forEach((b) => {
      b.onclick = () => {
        const p = picks[+b.dataset.play];
        this.start(p, b.dataset.app || this.provider(p), true);
      };
    });
    this.body.querySelectorAll("[data-vote]").forEach((b) => {
      b.onclick = async () => {
        const p = picks[+b.dataset.i];
        await this.feedback(p.id, b.dataset.vote);
        b.classList.add("on");
        if (b.dataset.vote === "dislike") this.load();
      };
    });
    this.body.querySelector("[data-more]")?.addEventListener("click", () => this.load());
    if (!moving) this.wirePrefs(d.prefs);
  }

  provider(p) {
    const want = this.data?.prefs?.provider || p.provider || "youtube_music";
    // In the app, prefer a music app the phone really has.
    if (this.installed && !this.installed.includes(want)) return this.installed[0] || want;
    return want;
  }

  pickHtml(p, first, moving) {
    const T = this.t;
    const app = this.provider(p);
    const appName = this.data.providers[app] || app;
    const others = Object.keys(p.links).filter((k) => k !== app);
    const i = this.data.picks.indexOf(p);
    return `<div class="mu-pick${first ? " first" : ""}">
      <div class="mu-head"><b>${escapeHtml(p.title)}</b>${p.reason ? `<small>${escapeHtml(p.reason)}</small>` : ""}</div>
      <div class="mu-row">
        <button class="btn primary mu-play" data-play="${i}">▶ ${escapeHtml(T.play)} <small>${escapeHtml(T.on(appName))}</small></button>
        ${moving ? "" : `<button class="round sm" data-vote="like" data-i="${i}" title="${escapeHtml(T.like)}">👍</button><button class="round sm" data-vote="dislike" data-i="${i}" title="${escapeHtml(T.dislike)}">👎</button>`}
      </div>
      ${moving || !first ? "" : `<div class="mu-apps small muted">${escapeHtml(T.other)}: ${others.map((k) => `<button class="linkbtn" data-play="${i}" data-app="${k}">${escapeHtml(this.data.providers[k] || k)}</button>`).join(" · ")}</div>`}
    </div>`;
  }

  prefsHtml(prefs) {
    const T = this.t;
    const L = this.lang();
    const chip = (group, key, label, on) => `<button class="mu-chip${on ? " on" : ""}" data-g="${group}" data-k="${key}">${escapeHtml(label)}</button>`;
    const langs = Object.keys(LANG_NAMES).map((k) => chip("langs", k, LANG_NAMES[k], prefs.langs.includes(k))).join("");
    const kinds = Object.keys(KIND_NAMES.en).map((k) => chip("genres", k, (KIND_NAMES[L] || KIND_NAMES.en)[k], prefs.genres.includes(k))).join("");
    const eras = Object.keys(ERA_NAMES.en).map((k) => chip("eras", k, (ERA_NAMES[L] || ERA_NAMES.en)[k], prefs.eras.includes(k))).join("");
    const apps = Object.entries(this.data.providers)
      .map(([k, v]) => `<option value="${k}"${(prefs.provider || "youtube_music") === k ? " selected" : ""}>${escapeHtml(v)}</option>`).join("");
    return `<div class="mu-prefs">
      <b>${escapeHtml(T.youLike)}</b>
      <div class="mu-label">${escapeHtml(T.langs)}</div><div class="mu-chips">${langs}</div>
      <div class="mu-label">${escapeHtml(T.kinds)}</div><div class="mu-chips">${kinds}</div>
      <div class="mu-label">${escapeHtml(T.eras)}</div><div class="mu-chips">${eras}</div>
      <label class="mu-label">${escapeHtml(T.app)} <select id="muApp">${apps}</select></label>
      <form class="mu-say" id="muSay"><input id="muSayInput" placeholder="${escapeHtml(T.sayHint)}" autocomplete="off" /><button class="btn">${escapeHtml(T.save)}</button></form>
    </div>`;
  }

  wirePrefs(prefs) {
    const p = structuredClone(prefs);
    const save = async () => {
      try {
        const r = await fetch(`/api/music/${this.truckId}/prefs`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ prefs: p }) });
        if (r.status === 409) this.banner("info", this.t.title, this.t.stoppedOnly);
      } catch {}
      this.load();
    };
    this.body.querySelectorAll(".mu-chip").forEach((b) => {
      b.onclick = () => {
        const list = p[b.dataset.g];
        const i = list.indexOf(b.dataset.k);
        if (i >= 0) list.splice(i, 1);
        else list.push(b.dataset.k);
        save();
      };
    });
    const app = document.getElementById("muApp");
    if (app) app.onchange = () => ((p.provider = app.value), save());
    const form = document.getElementById("muSay");
    if (form)
      form.onsubmit = async (e) => {
        e.preventDefault();
        const text = document.getElementById("muSayInput").value.trim();
        if (!text) return;
        try {
          await fetch(`/api/music/${this.truckId}/prefs/say`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
        } catch {}
        this.load();
      };
  }

  async feedback(station, kind) {
    try {
      await fetch(`/api/music/${this.truckId}/feedback`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ station, kind }) });
    } catch {}
  }

  /** Open a pick in a music app. ``fromTap`` is true when the driver pressed a button (a browser
   * only opens a new tab from a tap). */
  async start(p, app, fromTap) {
    this.current = p;
    const pkg = this.data?.packages?.[app];
    const url = p.links?.[app];
    if (fromTap) this.feedback(p.id, "played");
    if (this.native?.play) {
      const r = await this.native.play({ query: p.query, package: pkg || "", url: url || "" }).catch(() => null);
      if (r?.ok) {
        this.close();
        return true;
      }
    }
    if (fromTap && url) {
      window.open(url, "_blank", "noopener");
      this.close();
      return true;
    }
    return false;
  }

  /** The co-pilot's ``play_music`` action (asked for by voice or typed). */
  async onPlay(a) {
    const p = { id: a.station, title: a.title, query: a.query, reason: a.reason, links: a.links, provider: a.provider };
    if (!this.data) await this.load();
    const app = this.provider(p);
    const started = a.autoplay ? await this.start(p, app, false) : false;
    if (started) {
      this.banner("info", `♪ ${a.title}`, a.reason || "");
      return;
    }
    // A browser will not open a tab without a tap: show the pick with its big button.
    if (this.data) {
      const picks = [p, ...(a.choices || [])].map((x) => ({ ...x, links: x.links || a.links }));
      this.data = { ...this.data, picks, moving: a.moving };
    }
    this.sheet.classList.add("show");
    this.render();
  }

  /** pause | resume | next_song: media keys to whatever is playing (app only). */
  async onControl(op) {
    if (this.native?.key) {
      const r = await this.native.key({ op }).catch(() => null);
      if (r?.ok) return;
    }
    this.banner("info", this.t.nowPlaying, this.t.pausedBrowser);
  }

  onPrefs() {
    if (this.sheet.classList.contains("show")) this.load();
  }
}
