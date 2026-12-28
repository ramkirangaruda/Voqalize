// Fuel on the driver screen: a photo (or a few seconds of video) of the fuel gauge before and
// after each trip, a refuel log with the pump bill, and the trip's fuel and cost estimate on the
// route card. Self-contained: it adds its own cards and sheets to the page and only talks to
// /api/fuel/... . A free vision model suggests the gauge level; the driver always confirms it.

const $ = (id) => document.getElementById(id);
const qs = new URLSearchParams(location.search);
const fmt = new Intl.NumberFormat("en-IN");

const S = {
  en: {
    est: (l, lo, hi) => `About ${l} L of diesel (${lo}–${hi})`,
    cost: (f, t) => `₹${f}` + (t ? ` + tolls ₹${t}` : ""),
    tank: (lab, l) => `Tank ${lab} (~${l} L)`,
    enough: "enough for this trip", notEnough: "may not be enough: plan a fill", noLevel: "No fuel photo yet",
    climb: (m) => `climbs ${m} m`, fuel: "Fuel", photoBtn: "Fuel photo", gaugeBefore: "Fuel gauge before the trip",
    gaugeAfter: "Fuel gauge at the end of the trip", gaugeSpot: "Fuel gauge photo", refuel: "Log a refuel",
    photo: "Photo", video: "Short video", reading: "Reading the gauge…", reads: (x) => `Saathi reads ${x}. Move the slider if that is wrong.`,
    noRead: "Set the slider to where the needle is.", load: "Load", empty: "Empty", half: "Half", full: "Full",
    odo: "Odometer km (optional)", save: "Save", skip: "Skip", saved: "Saved", why: "Why: the owner checks fuel against the trip.",
    receipt: "Pump bill photo", gaugeAfterFill: "Gauge after filling (optional)", litres: "Litres", amount: "Amount ₹",
    rate: "₹ per litre", fullTank: "Filled to full", station: "Pump name / place", needPhoto: "Take a photo of the fuel gauge first",
    afterCard: "Take a photo of the fuel gauge now", notes: "Noted for the owner:", readingBill: "Reading the bill…",
    billReads: "Filled in from the bill. Check the numbers.", startAnyway: "Start without photo",
  },
  hi: {
    est: (l, lo, hi) => `लगभग ${l} लीटर डीज़ल (${lo}–${hi})`,
    cost: (f, t) => `₹${f}` + (t ? ` + टोल ₹${t}` : ""),
    tank: (lab, l) => `टंकी ${lab} (~${l} लीटर)`,
    enough: "इस सफ़र के लिए काफ़ी", notEnough: "शायद काफ़ी नहीं: रास्ते में डीज़ल भरवाएँ", noLevel: "अभी डीज़ल की फ़ोटो नहीं",
    climb: (m) => `${m} मीटर चढ़ाई`, fuel: "डीज़ल", photoBtn: "डीज़ल फ़ोटो", gaugeBefore: "सफ़र से पहले डीज़ल मीटर",
    gaugeAfter: "सफ़र के बाद डीज़ल मीटर", gaugeSpot: "डीज़ल मीटर की फ़ोटो", refuel: "डीज़ल भरवाया",
    photo: "फ़ोटो", video: "छोटा वीडियो", reading: "मीटर पढ़ रहे हैं…", reads: (x) => `साथी को ${x} दिख रहा है। ग़लत हो तो स्लाइडर ठीक करें।`,
    noRead: "सुई जहाँ है, स्लाइडर वहाँ रखें।", load: "माल", empty: "खाली", half: "आधा", full: "पूरा",
    odo: "ओडोमीटर किमी (चाहें तो)", save: "सेव करें", skip: "छोड़ें", saved: "सेव हो गया", why: "मालिक सफ़र के हिसाब से डीज़ल मिलाते हैं।",
    receipt: "पंप की पर्ची की फ़ोटो", gaugeAfterFill: "भरने के बाद मीटर (चाहें तो)", litres: "लीटर", amount: "रकम ₹",
    rate: "₹ प्रति लीटर", fullTank: "टंकी फ़ुल करवाई", station: "पंप का नाम / जगह", needPhoto: "पहले डीज़ल मीटर की फ़ोटो लें",
    afterCard: "अब डीज़ल मीटर की फ़ोटो लें", notes: "मालिक के लिए नोट:", readingBill: "पर्ची पढ़ रहे हैं…",
    billReads: "पर्ची से भरा है। नंबर जाँच लें।", startAnyway: "फ़ोटो के बिना चलें",
  },
  ta: {
    est: (l, lo, hi) => `சுமார் ${l} லிட்டர் டீசல் (${lo}–${hi})`,
    cost: (f, t) => `₹${f}` + (t ? ` + டோல் ₹${t}` : ""),
    tank: (lab, l) => `டேங்க் ${lab} (~${l} லி)`,
    enough: "இந்த பயணத்துக்கு போதும்", notEnough: "போதாமல் போகலாம்: வழியில் டீசல் போடுங்க", noLevel: "இன்னும் டீசல் போட்டோ இல்லை",
    climb: (m) => `${m} மீ ஏற்றம்`, fuel: "டீசல்", photoBtn: "டீசல் போட்டோ", gaugeBefore: "பயணத்துக்கு முன் டீசல் மீட்டர்",
    gaugeAfter: "பயணம் முடிந்ததும் டீசல் மீட்டர்", gaugeSpot: "டீசல் மீட்டர் போட்டோ", refuel: "டீசல் போட்டது",
    photo: "போட்டோ", video: "சிறிய வீடியோ", reading: "மீட்டர் படிக்கிறேன்…", reads: (x) => `சாத்தி ${x} என்று படிக்கிறது. தவறு என்றால் ஸ்லைடரை நகர்த்துங்க.`,
    noRead: "முள் இருக்கும் இடத்துக்கு ஸ்லைடரை வையுங்க.", load: "லோடு", empty: "காலி", half: "பாதி", full: "முழு",
    odo: "ஓடோமீட்டர் கி.மீ (விருப்பம்)", save: "சேமி", skip: "தவிர்", saved: "சேமித்தது", why: "முதலாளி பயணத்தோடு டீசலை ஒப்பிடுவார்.",
    receipt: "பங்க் பில் போட்டோ", gaugeAfterFill: "நிரப்பிய பின் மீட்டர் (விருப்பம்)", litres: "லிட்டர்", amount: "தொகை ₹",
    rate: "லிட்டருக்கு ₹", fullTank: "டேங்க் நிரப்பியது", station: "பங்க் பெயர் / இடம்", needPhoto: "முதலில் டீசல் மீட்டர் போட்டோ எடுங்க",
    afterCard: "இப்போது டீசல் மீட்டர் போட்டோ எடுங்க", notes: "முதலாளிக்கு குறிப்பு:", readingBill: "பில் படிக்கிறேன்…",
    billReads: "பில்லிலிருந்து நிரப்பியது. எண்களை சரிபாருங்க.", startAnyway: "போட்டோ இல்லாமல் தொடங்கு",
  },
  kn: {
    est: (l, lo, hi) => `ಸುಮಾರು ${l} ಲೀಟರ್ ಡೀಸೆಲ್ (${lo}–${hi})`,
    cost: (f, t) => `₹${f}` + (t ? ` + ಟೋಲ್ ₹${t}` : ""),
    tank: (lab, l) => `ಟ್ಯಾಂಕ್ ${lab} (~${l} ಲೀ)`,
    enough: "ಈ ಪ್ರಯಾಣಕ್ಕೆ ಸಾಕು", notEnough: "ಸಾಕಾಗದಿರಬಹುದು: ದಾರಿಯಲ್ಲಿ ಡೀಸೆಲ್ ಹಾಕಿಸಿ", noLevel: "ಇನ್ನೂ ಡೀಸೆಲ್ ಫೋಟೋ ಇಲ್ಲ",
    climb: (m) => `${m} ಮೀ ಏರು`, fuel: "ಡೀಸೆಲ್", photoBtn: "ಡೀಸೆಲ್ ಫೋಟೋ", gaugeBefore: "ಪ್ರಯಾಣಕ್ಕೆ ಮೊದಲು ಡೀಸೆಲ್ ಮೀಟರ್",
    gaugeAfter: "ಪ್ರಯಾಣದ ನಂತರ ಡೀಸೆಲ್ ಮೀಟರ್", gaugeSpot: "ಡೀಸೆಲ್ ಮೀಟರ್ ಫೋಟೋ", refuel: "ಡೀಸೆಲ್ ಹಾಕಿಸಿದ್ದು",
    photo: "ಫೋಟೋ", video: "ಚಿಕ್ಕ ವೀಡಿಯೊ", reading: "ಮೀಟರ್ ಓದುತ್ತಿದ್ದೇನೆ…", reads: (x) => `ಸಾಥಿ ${x} ಎಂದು ಓದುತ್ತಿದೆ. ತಪ್ಪಾದರೆ ಸ್ಲೈಡರ್ ಸರಿಸಿ.`,
    noRead: "ಮುಳ್ಳು ಇರುವಲ್ಲಿಗೆ ಸ್ಲೈಡರ್ ಇಡಿ.", load: "ಲೋಡ್", empty: "ಖಾಲಿ", half: "ಅರ್ಧ", full: "ಪೂರ್ಣ",
    odo: "ಓಡೋಮೀಟರ್ ಕಿ.ಮೀ (ಬೇಕಿದ್ದರೆ)", save: "ಉಳಿಸಿ", skip: "ಬಿಡಿ", saved: "ಉಳಿಸಲಾಗಿದೆ", why: "ಮಾಲೀಕರು ಪ್ರಯಾಣದೊಂದಿಗೆ ಡೀಸೆಲ್ ಹೋಲಿಸುತ್ತಾರೆ.",
    receipt: "ಪಂಪ್ ಬಿಲ್ ಫೋಟೋ", gaugeAfterFill: "ತುಂಬಿಸಿದ ನಂತರ ಮೀಟರ್ (ಬೇಕಿದ್ದರೆ)", litres: "ಲೀಟರ್", amount: "ಮೊತ್ತ ₹",
    rate: "ಲೀಟರ್‌ಗೆ ₹", fullTank: "ಟ್ಯಾಂಕ್ ಪೂರ್ಣ ತುಂಬಿಸಿದೆ", station: "ಪಂಪ್ ಹೆಸರು / ಸ್ಥಳ", needPhoto: "ಮೊದಲು ಡೀಸೆಲ್ ಮೀಟರ್ ಫೋಟೋ ತೆಗೆಯಿರಿ",
    afterCard: "ಈಗ ಡೀಸೆಲ್ ಮೀಟರ್ ಫೋಟೋ ತೆಗೆಯಿರಿ", notes: "ಮಾಲೀಕರಿಗೆ ಟಿಪ್ಪಣಿ:", readingBill: "ಬಿಲ್ ಓದುತ್ತಿದ್ದೇನೆ…",
    billReads: "ಬಿಲ್‌ನಿಂದ ತುಂಬಿಸಲಾಗಿದೆ. ಸಂಖ್ಯೆಗಳನ್ನು ಪರಿಶೀಲಿಸಿ.", startAnyway: "ಫೋಟೋ ಇಲ್ಲದೆ ಹೊರಡಿ",
  },
};
const ago = (ts) => {
  const h = (Date.now() / 1000 - ts) / 3600;
  return h < 48 ? `${Math.round(h)} h` : `${Math.round(h / 24)} d`;
};
// What the owner will be told, in the driver's language (English uses the server's own words).
const FLAG = {
  hi: {
    price: "रेट मालिक के तय रेट से अलग है", bill_math: "पर्ची का हिसाब नहीं मिलता", over_capacity: "टंकी में इतनी जगह नहीं थी",
    no_receipt: "पर्ची की फ़ोटो नहीं", receipt_litres: "पर्ची के लीटर अलग हैं", receipt_vehicle: "पर्ची पर दूसरी गाड़ी का नंबर",
    receipt_date: "पर्ची की तारीख़ अलग है", receipt_fuel: "पर्ची डीज़ल की नहीं लगती", not_full: "फ़ुल लिखा, पर मीटर फ़ुल नहीं",
    changed_reading: "फ़ोटो से अलग लेवल चुना", same_photo: "यह फ़ोटो पहले भी भेजी गई थी", old_photo: "फ़ोटो पुरानी है", clock: "फ़ोन की घड़ी ग़लत है",
  },
  ta: {
    price: "விலை முதலாளி வைத்த விலையிலிருந்து வேறு", bill_math: "பில் கணக்கு சரியில்லை", over_capacity: "டேங்கில் இவ்வளவு இடம் இல்லை",
    no_receipt: "பில் போட்டோ இல்லை", receipt_litres: "பில்லில் லிட்டர் வேறு", receipt_vehicle: "பில்லில் வேறு வண்டி எண்",
    receipt_date: "பில் தேதி வேறு", receipt_fuel: "பில் டீசலுக்கு இல்லை போல", not_full: "நிரப்பியது என்றீர்கள், மீட்டர் முழுதாக இல்லை",
    changed_reading: "போட்டோவிலிருந்து வேறு அளவு வைத்தீர்கள்", same_photo: "இந்த போட்டோ முன்பே அனுப்பப்பட்டது", old_photo: "போட்டோ பழையது", clock: "போன் நேரம் தவறு",
  },
  kn: {
    price: "ದರ ಮಾಲೀಕರು ಇಟ್ಟ ದರಕ್ಕಿಂತ ಬೇರೆ", bill_math: "ಬಿಲ್ ಲೆಕ್ಕ ಸರಿ ಇಲ್ಲ", over_capacity: "ಟ್ಯಾಂಕ್‌ನಲ್ಲಿ ಇಷ್ಟು ಜಾಗ ಇರಲಿಲ್ಲ",
    no_receipt: "ಬಿಲ್ ಫೋಟೋ ಇಲ್ಲ", receipt_litres: "ಬಿಲ್‌ನಲ್ಲಿ ಲೀಟರ್ ಬೇರೆ", receipt_vehicle: "ಬಿಲ್‌ನಲ್ಲಿ ಬೇರೆ ವಾಹನ ಸಂಖ್ಯೆ",
    receipt_date: "ಬಿಲ್ ದಿನಾಂಕ ಬೇರೆ", receipt_fuel: "ಬಿಲ್ ಡೀಸೆಲ್‌ದು ಅಲ್ಲ ಅನಿಸುತ್ತದೆ", not_full: "ಪೂರ್ಣ ಎಂದಿರಿ, ಮೀಟರ್ ಪೂರ್ಣ ಇಲ್ಲ",
    changed_reading: "ಫೋಟೋಗಿಂತ ಬೇರೆ ಮಟ್ಟ ಇಟ್ಟಿರಿ", same_photo: "ಈ ಫೋಟೋ ಮೊದಲೇ ಕಳಿಸಲಾಗಿದೆ", old_photo: "ಫೋಟೋ ಹಳೆಯದು", clock: "ಫೋನ್ ಸಮಯ ತಪ್ಪು",
  },
};
const flagText = (f) => FLAG[lang()]?.[f.code] || f.text;
const EIGHTHS = ["E", "1/8", "1/4", "3/8", "1/2", "5/8", "3/4", "7/8", "F"];

function lang() {
  const v = $("lang")?.value || qs.get("lang") || "en";
  return S[v] ? v : "en";
}
const T = () => S[lang()];
function truckId() {
  return $("truck")?.value || qs.get("truck") || "T2";
}
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

async function api(path, body) {
  const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

// ── photos and video frames, shrunk on the phone before upload ─────────────

function toB64(buf) {
  let s = "";
  const b = new Uint8Array(buf);
  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));
  return btoa(s);
}

function shrink(source, w, h) {
  const k = Math.min(1, 1024 / Math.max(w, h));
  const c = document.createElement("canvas");
  c.width = Math.round(w * k);
  c.height = Math.round(h * k);
  c.getContext("2d").drawImage(source, 0, 0, c.width, c.height);
  return c.toDataURL("image/jpeg", 0.75).split(",")[1];
}

async function photoFromFile(file) {
  const head = toB64(await file.slice(0, 131072).arrayBuffer()); // camera time lives in the first bytes
  const url = URL.createObjectURL(file);
  try {
    const img = await new Promise((ok, bad) => {
      const i = new Image();
      i.onload = () => ok(i);
      i.onerror = () => bad(new Error("not a photo"));
      i.src = url;
    });
    return [{ data: shrink(img, img.naturalWidth, img.naturalHeight), head }];
  } finally {
    URL.revokeObjectURL(url);
  }
}

async function framesFromVideo(file) {
  const url = URL.createObjectURL(file);
  const v = document.createElement("video");
  v.muted = true;
  v.playsInline = true;
  v.preload = "auto";
  v.src = url;
  try {
    await new Promise((ok, bad) => {
      v.onloadeddata = ok;
      v.onerror = () => bad(new Error("this video cannot be read here"));
    });
    const out = [];
    const d = isFinite(v.duration) && v.duration > 0 ? v.duration : 1;
    for (const at of [0.35, 0.65, 0.92]) {
      v.currentTime = Math.min(d - 0.05, d * at);
      await new Promise((ok) => (v.onseeked = ok));
      out.push({ data: shrink(v, v.videoWidth, v.videoHeight), from_video: true });
    }
    return out;
  } finally {
    URL.revokeObjectURL(url);
  }
}

function picker(accept, onFile) {
  const i = document.createElement("input");
  i.type = "file";
  i.accept = accept;
  i.setAttribute("capture", "environment"); // open the camera, not the gallery, where the phone allows it
  i.onchange = () => i.files[0] && onFile(i.files[0]);
  i.click();
}

// ── the sheet ───────────────────────────────────────────────────────────────

const css = document.createElement("link");
css.rel = "stylesheet";
css.href = "/static/fuel.css?v=8";
document.head.appendChild(css);

const sheet = document.createElement("div");
sheet.className = "overlay fuel-ov";
sheet.id = "fuelSheet";
sheet.innerHTML = `<div class="panelcard tall fuel-card"><div class="rowhead"><b id="fuelTitle"></b><button class="round sm" id="fuelClose" aria-label="Close">✕</button></div><div class="fuel-body" id="fuelBody"></div></div>`;
document.body.appendChild(sheet);
// Closing the sheet cancels (the trip does not start); only Save or "Start without photo" go on.
$("fuelClose").onclick = () => close("cancelled");
sheet.addEventListener("click", (e) => e.target === sheet && close("cancelled"));

let onDone = null;
function open(title, html, done) {
  $("fuelTitle").textContent = title;
  $("fuelBody").innerHTML = html;
  onDone = done || null;
  sheet.classList.add("show");
}
function close(how) {
  sheet.classList.remove("show");
  const f = onDone;
  onDone = null;
  if (f) f(how);
}

function notesHtml(log) {
  const fl = (log.flags || []).filter((f) => f.code !== "no_photo");
  return fl.length ? `<div class="fuel-notes"><b>${T().notes}</b><ul>${fl.map((f) => `<li>${esc(flagText(f))}</li>`).join("")}</ul></div>` : "";
}

function gaugeSheet(stage, done) {
  const t = T();
  const title = stage === "before" ? t.gaugeBefore : stage === "after" ? t.gaugeAfter : t.gaugeSpot;
  const load = status?.load || "full";
  open(
    title,
    `<div class="fuel-cap"><button class="btn primary big" data-cap="photo">📷 ${t.photo}</button><button class="btn big" data-cap="video">🎥 ${t.video}</button></div>
    <div class="fuel-thumbs" id="fuelThumbs"></div>
    <div class="small muted" id="fuelRead">${t.needPhoto}</div>
    <div class="fuel-level"><input type="range" id="fuelLevel" min="0" max="8" step="1" value="4" disabled /><div class="fuel-ticks">${EIGHTHS.map((x) => `<span>${x}</span>`).join("")}</div><div class="fuel-val" id="fuelVal">–</div></div>
    ${stage !== "after" ? `<div class="fuel-load"><span>${t.load}</span>${["empty", "half", "full"].map((k) => `<button class="chip${k === load ? " on" : ""}" data-load="${k}">${t[k]}</button>`).join("")}</div>` : ""}
    <label class="fuel-field">${t.odo}<input id="fuelOdo" type="number" inputmode="numeric" min="0" /></label>
    <div class="btnrow"><button class="btn primary" id="fuelSave" disabled>${t.save}</button>${stage === "before" ? `<button class="btn" id="fuelSkip">${t.startAnyway}</button>` : ""}</div>
    <div class="small muted">${t.why}</div><div id="fuelResult"></div>`,
    done,
  );
  let photos = [];
  let chosenLoad = load;
  const slider = $("fuelLevel");
  const show = () => ($("fuelVal").textContent = EIGHTHS[slider.value]);
  slider.oninput = show;
  $("fuelBody").querySelectorAll("[data-load]").forEach((b) => (b.onclick = () => {
    chosenLoad = b.dataset.load;
    $("fuelBody").querySelectorAll("[data-load]").forEach((x) => x.classList.toggle("on", x === b));
  }));
  const take = (kind) =>
    picker(kind === "video" ? "video/*" : "image/*", async (file) => {
      $("fuelRead").textContent = t.reading;
      try {
        const imgs = kind === "video" ? await framesFromVideo(file) : await photoFromFile(file);
        $("fuelThumbs").innerHTML = imgs.map((i) => `<img src="data:image/jpeg;base64,${i.data}" alt="" />`).join("");
        const r = await api("/api/fuel/photos", { truck: truckId(), purpose: "gauge", images: imgs });
        photos = r.photos;
        slider.disabled = false;
        $("fuelSave").disabled = false;
        const rd = r.reading || {};
        if (rd.fraction != null) {
          slider.value = Math.round(rd.fraction * 8);
          $("fuelRead").textContent = t.reads(EIGHTHS[slider.value]);
        } else {
          $("fuelRead").textContent = t.noRead;
        }
        if (rd.odometer_km && !$("fuelOdo").value) $("fuelOdo").value = Math.round(rd.odometer_km);
        show();
      } catch (e) {
        $("fuelRead").textContent = String(e.message || e);
        slider.disabled = false;
        $("fuelSave").disabled = false;
      }
    });
  $("fuelBody").querySelectorAll("[data-cap]").forEach((b) => (b.onclick = () => take(b.dataset.cap)));
  $("fuelSave").onclick = async () => {
    $("fuelSave").disabled = true;
    try {
      const odo = parseFloat($("fuelOdo").value);
      const log = await api("/api/fuel/gauge", { truck: truckId(), level_frac: slider.value / 8, stage, photos, load: stage === "after" ? "" : chosenLoad, odometer_km: isFinite(odo) ? odo : null });
      $("fuelResult").innerHTML = `<div class="fuel-ok">✓ ${t.saved}: ${esc(log.level_label)} · ~${fmt.format(Math.round(log.level_l))} L</div>` + notesHtml(log);
      refresh();
      setTimeout(() => close("saved"), (log.flags || []).some((f) => f.code !== "no_photo") ? 2600 : 900);
    } catch (e) {
      $("fuelResult").textContent = String(e.message || e);
      $("fuelSave").disabled = false;
    }
  };
  if ($("fuelSkip")) $("fuelSkip").onclick = () => close("skipped");
}

function refuelSheet() {
  const t = T();
  open(
    t.refuel,
    `<div class="fuel-cap"><button class="btn primary big" data-cap="receipt">🧾 ${t.receipt}</button><button class="btn big" data-cap="gauge">⛽ ${t.gaugeAfterFill}</button></div>
    <div class="fuel-thumbs" id="fuelThumbs"></div><div class="small muted" id="fuelRead"></div>
    <div class="fuel-grid">
      <label class="fuel-field">${t.litres}<input id="fLitres" type="number" inputmode="decimal" step="0.01" min="1" /></label>
      <label class="fuel-field">${t.amount}<input id="fAmount" type="number" inputmode="decimal" step="0.01" min="1" /></label>
      <label class="fuel-field">${t.rate}<input id="fRate" type="number" inputmode="decimal" step="0.01" min="1" /></label>
      <label class="fuel-field">${t.odo}<input id="fOdo" type="number" inputmode="numeric" min="0" /></label>
    </div>
    <label class="fuel-field">${t.station}<input id="fStation" type="text" maxlength="80" /></label>
    <label class="fuel-check"><input id="fFull" type="checkbox" checked /> ${t.fullTank}</label>
    <div class="btnrow"><button class="btn primary" id="fuelSave">${t.save}</button></div><div id="fuelResult"></div>`,
  );
  let photos = [];
  const thumbs = [];
  const take = (purpose) =>
    picker("image/*", async (file) => {
      $("fuelRead").textContent = purpose === "receipt" ? t.readingBill : t.reading;
      try {
        const imgs = await photoFromFile(file);
        thumbs.push(imgs[0].data);
        $("fuelThumbs").innerHTML = thumbs.map((d) => `<img src="data:image/jpeg;base64,${d}" alt="" />`).join("");
        const r = await api("/api/fuel/photos", { truck: truckId(), purpose, images: imgs });
        photos = photos.concat(r.photos);
        const rd = r.reading || {};
        $("fuelRead").textContent = "";
        if (purpose === "receipt" && rd.found) {
          if (rd.litres && !$("fLitres").value) $("fLitres").value = rd.litres;
          if (rd.amount_inr && !$("fAmount").value) $("fAmount").value = rd.amount_inr;
          if (rd.rate_inr_l && !$("fRate").value) $("fRate").value = rd.rate_inr_l;
          if (rd.station && !$("fStation").value) $("fStation").value = rd.station;
          $("fuelRead").textContent = t.billReads;
        }
        if (purpose === "gauge" && rd.odometer_km && !$("fOdo").value) $("fOdo").value = Math.round(rd.odometer_km);
      } catch (e) {
        $("fuelRead").textContent = String(e.message || e);
      }
    });
  $("fuelBody").querySelectorAll("[data-cap]").forEach((b) => (b.onclick = () => take(b.dataset.cap)));
  const num = (id) => (isFinite(parseFloat($(id).value)) ? parseFloat($(id).value) : null);
  $("fuelSave").onclick = async () => {
    $("fuelSave").disabled = true;
    try {
      const log = await api("/api/fuel/refuel", {
        truck: truckId(), litres: num("fLitres"), amount_inr: num("fAmount"), price_inr_l: num("fRate"),
        full_tank: $("fFull").checked, photos, station: $("fStation").value, odometer_km: num("fOdo"),
      });
      $("fuelResult").innerHTML = `<div class="fuel-ok">✓ ${t.saved}: ${log.litres} L</div>` + notesHtml(log);
      refresh();
      setTimeout(() => close("saved"), (log.flags || []).length ? 2600 : 900);
    } catch (e) {
      $("fuelResult").textContent = String(e.message || e);
      $("fuelSave").disabled = false;
    }
  };
}

// ── what the page shows: the estimate on the route card, prompts, buttons ──

let status = null;
const estBox = document.createElement("div");
estBox.className = "fuel-est";
estBox.id = "fuelEst";
estBox.hidden = true;

function placeUi() {
  if (!estBox.isConnected && $("pvMeta")) $("pvMeta").after(estBox);
  const acts = document.querySelector("#nvPanel .nv-actions");
  if (acts && !$("fuelTile")) {
    const b = document.createElement("button");
    b.className = "tile";
    b.id = "fuelTile";
    b.innerHTML = `<span class="fuel-ico">⛽</span><span id="fuelTileText"></span>`;
    b.onclick = () => chooser();
    acts.insertBefore(b, acts.lastElementChild);
  }
  if ($("ar") && !$("fuelAfter")) {
    const c = document.createElement("button");
    c.className = "btn fuel-after";
    c.id = "fuelAfter";
    c.hidden = true;
    c.onclick = () => gaugeSheet("after");
    $("ar").appendChild(c);
  }
  const drawer = $("drawer");
  if (drawer && !$("fuelDrawer")) {
    const f = document.createElement("div");
    f.className = "field";
    f.id = "fuelDrawer";
    f.innerHTML = `<b id="fuelDrawerTitle"></b><div class="btnrow"><button class="btn" id="fuelDrawerGauge"></button><button class="btn" id="fuelDrawerRefuel"></button></div>`;
    drawer.querySelector(".field")?.after(f);
    $("fuelDrawerGauge").onclick = () => gaugeSheet(status?.need === "after" ? "after" : status?.status === "idle" ? "before" : "spot");
    $("fuelDrawerRefuel").onclick = () => refuelSheet();
  }
}

function chooser() {
  const t = T();
  open(t.fuel, `<div class="fuel-cap col"><button class="btn primary big" id="fcGauge">📷 ${t.gaugeSpot}</button><button class="btn big" id="fcRefuel">🧾 ${t.refuel}</button></div>`);
  $("fcGauge").onclick = () => gaugeSheet("spot");
  $("fcRefuel").onclick = () => refuelSheet();
}

function render() {
  placeUi();
  const t = T();
  if ($("fuelTileText")) $("fuelTileText").textContent = t.fuel;
  if ($("fuelDrawerTitle")) {
    $("fuelDrawerTitle").textContent = `⛽ ${t.fuel}`;
    $("fuelDrawerGauge").textContent = t.photoBtn;
    $("fuelDrawerRefuel").textContent = t.refuel;
  }
  if ($("fuelAfter")) {
    $("fuelAfter").textContent = `📷 ${t.afterCard}`;
    $("fuelAfter").hidden = status?.need !== "after";
  }
  const e = status?.estimate;
  if (!e) return (estBox.hidden = true);
  const lev = status.last;
  const parts = [
    `<div class="fuel-line"><span class="fuel-ico">⛽</span><b>${t.est(fmt.format(Math.round(e.litres)), Math.round(e.low), Math.round(e.high))}</b> · ${t.cost(fmt.format(e.fuel_inr), e.toll_inr ? fmt.format(e.toll_inr) : 0)}${e.climb_m ? ` · ${t.climb(e.climb_m)}` : ""}</div>`,
    `<div class="fuel-line small">${lev ? `${t.tank(lev.label, fmt.format(Math.round(lev.level_l)))}${Date.now() / 1000 - lev.ts > 3 * 3600 ? ` · ${ago(lev.ts)}` : ""}: <span class="${status.enough ? "ok" : "warn"}">${status.enough ? t.enough : t.notEnough}</span>` : `<span class="muted">${t.noLevel}</span>`}
      <button class="chip" id="fuelEstBtn">📷 ${t.photoBtn}</button></div>`,
  ];
  estBox.innerHTML = parts.join("");
  estBox.hidden = false;
  $("fuelEstBtn").onclick = () => gaugeSheet("before");
}

let busy = false;
async function refresh() {
  if (busy) return;
  busy = true;
  try {
    status = await api(`/api/fuel/trucks/${truckId()}`);
    render();
  } catch {
    /* offline: try again on the next round */
  } finally {
    busy = false;
  }
}

// Ask for the gauge photo when Start is pressed and there is no recent one (the driver can skip).
let bypass = false;
document.addEventListener(
  "click",
  (ev) => {
    const btn = ev.target.closest?.("#startBtn");
    if (!btn || bypass || status?.need !== "before") return;
    ev.stopImmediatePropagation();
    ev.preventDefault();
    gaugeSheet("before", (how) => {
      if (how === "cancelled") return;
      bypass = true;
      status = { ...status, need: null };
      btn.click();
      bypass = false;
    });
  },
  true,
);

const ready = setInterval(() => {
  if (!$("truck")?.value && !qs.get("truck")) return;
  clearInterval(ready);
  refresh();
  setInterval(() => {
    if (!sheet.classList.contains("show")) refresh();
  }, 15000);
  // The route card changes when the driver picks another route or destination: refresh soon after.
  const mo = new MutationObserver(() => {
    clearTimeout(refresh._t);
    refresh._t = setTimeout(refresh, 700);
  });
  mo.observe(document.body, { attributes: true, attributeFilter: ["class"] });
  if ($("pvKm")) mo.observe($("pvKm"), { childList: true, characterData: true, subtree: true });
}, 300);
