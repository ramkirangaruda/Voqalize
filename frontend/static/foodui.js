// Food stops on the driver screen: cheap, good places to eat that a truck can stop at.
//
//   - route choices: "🍛 3 good food stops" on each choice, "Best food" on the one with the best
//     stop, and the meal pick under the choices ("Lunch: Punjabi Dhaba · 20 km · ~12:44")
//   - driving: the next meal stop in the "Ahead" list, and food pins along the route
//   - the food sheet (🍛 button): every good stop ahead with why it is good, what you eat (veg /
//     non-veg / anything), a quick rating (stars, meal price, truck parking) and "add a dhaba here"
//
// The server finds and scores the places (app/food.py); this file only shows them.
import { escapeHtml } from "./map.js?v=8";
import { fmtDist } from "./navtext.js?v=8";

export const FOOD_T = {
  en: {
    title: "Food on the way",
    chip: "Where can I eat?",
    meals: { breakfast: "Breakfast", lunch: "Lunch", dinner: "Dinner", break: "Tea break" },
    good: (n) => (n === 1 ? "1 good food stop" : `${n} good food stops`),
    best: "Best food",
    parking: { drivers_yes: "Truck parking (drivers say)", mapped: "Truck parking", near: "Truck park next door", fuel: "By a fuel pump", likely: "Usually room for trucks", drivers_no: "No truck parking (drivers say)", "": "Parking not known" },
    price: { cheap: "Cheap (guess)", mid: "Price not known", costly: "Costs more" },
    priceInr: (p) => `~₹${p} a meal`,
    stars: (s, n) => `★ ${s} (${n})`,
    unrated: "No ratings yet",
    diet: { veg_only: "Pure veg", veg: "Veg options", nonveg: "Non-veg" },
    side: { left: "on your left", right: "on your right", across: "across the road (U-turn)" },
    closed: "closed then",
    none: "No good place to eat on the road ahead yet.",
    noData: "No food places loaded for these roads. Add a good dhaba when you find one.",
    eat: "I eat",
    diets: { any: "Anything", veg: "Veg", nonveg: "Non-veg" },
    rate: "Rate",
    rateQ: (n) => `How was ${n}?`,
    pricePh: "Meal ₹",
    parkingQ: "Truck parking?",
    yes: "Yes",
    no: "No",
    save: "Save",
    saved: "Thanks, saved for all drivers",
    add: "Add a dhaba here",
    addName: "Name (optional)",
    note: "Places from OpenStreetMap. “Cheap” is a guess from the kind of place until drivers give a price; stars are only from our drivers.",
    eta: (t) => `~${t}`,
  },
  hi: {
    title: "रास्ते में खाना",
    chip: "खाना कहाँ मिलेगा?",
    meals: { breakfast: "नाश्ता", lunch: "दोपहर का खाना", dinner: "रात का खाना", break: "चाय का ब्रेक" },
    good: (n) => `खाने की ${n} अच्छी जगहें`,
    best: "सबसे अच्छा खाना",
    parking: { drivers_yes: "ट्रक पार्किंग (ड्राइवरों के अनुसार)", mapped: "ट्रक पार्किंग", near: "पास में ट्रक पार्किंग", fuel: "पेट्रोल पंप के पास", likely: "आमतौर पर ट्रक की जगह", drivers_no: "ट्रक पार्किंग नहीं (ड्राइवरों के अनुसार)", "": "पार्किंग पता नहीं" },
    price: { cheap: "सस्ता (अंदाज़ा)", mid: "दाम पता नहीं", costly: "महंगा" },
    priceInr: (p) => `खाना ~₹${p}`,
    stars: (s, n) => `★ ${s} (${n})`,
    unrated: "अभी कोई रेटिंग नहीं",
    diet: { veg_only: "शुद्ध शाकाहारी", veg: "शाकाहारी भी", nonveg: "मांसाहारी" },
    side: { left: "बाईं ओर", right: "दाईं ओर", across: "सड़क के उस पार (यू-टर्न)" },
    closed: "तब बंद",
    none: "आगे रास्ते पर अभी खाने की कोई अच्छी जगह नहीं।",
    noData: "इन सड़कों की खाने की जगहें अभी नहीं हैं। अच्छा ढाबा मिले तो जोड़िए।",
    eat: "मैं खाता हूँ",
    diets: { any: "कुछ भी", veg: "शाकाहारी", nonveg: "मांसाहारी" },
    rate: "रेटिंग दें",
    rateQ: (n) => `${n} कैसा था?`,
    pricePh: "खाना ₹",
    parkingQ: "ट्रक पार्किंग?",
    yes: "हाँ",
    no: "नहीं",
    save: "सेव करें",
    saved: "धन्यवाद, सब ड्राइवरों के लिए सेव हुआ",
    add: "यहाँ ढाबा जोड़ें",
    addName: "नाम (चाहें तो)",
    note: "जगहें OpenStreetMap से। “सस्ता” जगह की किस्म से अंदाज़ा है, जब तक ड्राइवर दाम न बताएँ; स्टार सिर्फ़ हमारे ड्राइवरों के हैं।",
    eta: (t) => `~${t}`,
  },
  ta: {
    title: "வழியில் சாப்பாடு",
    chip: "எங்கே சாப்பிடலாம்?",
    meals: { breakfast: "காலை உணவு", lunch: "மதிய உணவு", dinner: "இரவு உணவு", break: "டீ இடைவேளை" },
    good: (n) => `${n} நல்ல உணவகங்கள்`,
    best: "சிறந்த சாப்பாடு",
    parking: { drivers_yes: "லாரி நிறுத்தம் (டிரைவர்கள் சொல்கிறார்கள்)", mapped: "லாரி நிறுத்தம்", near: "அருகில் லாரி நிறுத்தம்", fuel: "பெட்ரோல் பங்க் அருகில்", likely: "பொதுவாக லாரிக்கு இடம்", drivers_no: "லாரி நிறுத்தம் இல்லை (டிரைவர்கள்)", "": "நிறுத்தம் தெரியாது" },
    price: { cheap: "மலிவு (ஊகம்)", mid: "விலை தெரியாது", costly: "விலை அதிகம்" },
    priceInr: (p) => `சாப்பாடு ~₹${p}`,
    stars: (s, n) => `★ ${s} (${n})`,
    unrated: "இன்னும் மதிப்பீடு இல்லை",
    diet: { veg_only: "சுத்த சைவம்", veg: "சைவமும் உண்டு", nonveg: "அசைவம்" },
    side: { left: "இடது பக்கம்", right: "வலது பக்கம்", across: "சாலையின் மறுபக்கம் (யு-டர்ன்)" },
    closed: "அப்போது மூடியிருக்கும்",
    none: "முன்னால் வழியில் இன்னும் நல்ல உணவகம் இல்லை.",
    noData: "இந்த சாலைகளுக்கு உணவகங்கள் இன்னும் இல்லை. நல்ல தாபா கிடைத்தால் சேர்க்கவும்.",
    eat: "நான் சாப்பிடுவது",
    diets: { any: "எதுவும்", veg: "சைவம்", nonveg: "அசைவம்" },
    rate: "மதிப்பிடு",
    rateQ: (n) => `${n} எப்படி இருந்தது?`,
    pricePh: "சாப்பாடு ₹",
    parkingQ: "லாரி நிறுத்தம்?",
    yes: "ஆம்",
    no: "இல்லை",
    save: "சேமி",
    saved: "நன்றி, எல்லா டிரைவர்களுக்கும் சேமிக்கப்பட்டது",
    add: "இங்கே தாபா சேர்",
    addName: "பெயர் (விருப்பம்)",
    note: "இடங்கள் OpenStreetMap-இலிருந்து. டிரைவர்கள் விலை சொல்லும் வரை “மலிவு” என்பது ஊகம்; ஸ்டார்கள் எங்கள் டிரைவர்களிடமிருந்து மட்டும்.",
    eta: (t) => `~${t}`,
  },
  kn: {
    title: "ದಾರಿಯಲ್ಲಿ ಊಟ",
    chip: "ಎಲ್ಲಿ ಊಟ ಮಾಡಬಹುದು?",
    meals: { breakfast: "ತಿಂಡಿ", lunch: "ಮಧ್ಯಾಹ್ನದ ಊಟ", dinner: "ರಾತ್ರಿ ಊಟ", break: "ಚಹಾ ವಿರಾಮ" },
    good: (n) => `${n} ಒಳ್ಳೆಯ ಊಟದ ಸ್ಥಳಗಳು`,
    best: "ಉತ್ತಮ ಊಟ",
    parking: { drivers_yes: "ಲಾರಿ ಪಾರ್ಕಿಂಗ್ (ಚಾಲಕರ ಪ್ರಕಾರ)", mapped: "ಲಾರಿ ಪಾರ್ಕಿಂಗ್", near: "ಪಕ್ಕದಲ್ಲಿ ಲಾರಿ ಪಾರ್ಕಿಂಗ್", fuel: "ಪೆಟ್ರೋಲ್ ಬಂಕ್ ಪಕ್ಕ", likely: "ಸಾಮಾನ್ಯವಾಗಿ ಲಾರಿಗೆ ಜಾಗ", drivers_no: "ಲಾರಿ ಪಾರ್ಕಿಂಗ್ ಇಲ್ಲ (ಚಾಲಕರು)", "": "ಪಾರ್ಕಿಂಗ್ ಗೊತ್ತಿಲ್ಲ" },
    price: { cheap: "ಕಡಿಮೆ ಬೆಲೆ (ಅಂದಾಜು)", mid: "ಬೆಲೆ ಗೊತ್ತಿಲ್ಲ", costly: "ಹೆಚ್ಚು ಬೆಲೆ" },
    priceInr: (p) => `ಊಟ ~₹${p}`,
    stars: (s, n) => `★ ${s} (${n})`,
    unrated: "ಇನ್ನೂ ರೇಟಿಂಗ್ ಇಲ್ಲ",
    diet: { veg_only: "ಶುದ್ಧ ಸಸ್ಯಾಹಾರಿ", veg: "ಸಸ್ಯಾಹಾರವೂ ಇದೆ", nonveg: "ಮಾಂಸಾಹಾರಿ" },
    side: { left: "ಎಡಗಡೆ", right: "ಬಲಗಡೆ", across: "ರಸ್ತೆಯ ಆಚೆ (ಯು-ಟರ್ನ್)" },
    closed: "ಆಗ ಮುಚ್ಚಿರುತ್ತದೆ",
    none: "ಮುಂದಿನ ದಾರಿಯಲ್ಲಿ ಇನ್ನೂ ಒಳ್ಳೆಯ ಊಟದ ಸ್ಥಳ ಇಲ್ಲ.",
    noData: "ಈ ರಸ್ತೆಗಳ ಊಟದ ಸ್ಥಳಗಳು ಇನ್ನೂ ಇಲ್ಲ. ಒಳ್ಳೆ ಡಾಬಾ ಸಿಕ್ಕರೆ ಸೇರಿಸಿ.",
    eat: "ನಾನು ತಿನ್ನುವುದು",
    diets: { any: "ಏನಾದರೂ", veg: "ಸಸ್ಯಾಹಾರ", nonveg: "ಮಾಂಸಾಹಾರ" },
    rate: "ರೇಟ್ ಮಾಡಿ",
    rateQ: (n) => `${n} ಹೇಗಿತ್ತು?`,
    pricePh: "ಊಟ ₹",
    parkingQ: "ಲಾರಿ ಪಾರ್ಕಿಂಗ್?",
    yes: "ಹೌದು",
    no: "ಇಲ್ಲ",
    save: "ಉಳಿಸಿ",
    saved: "ಧನ್ಯವಾದ, ಎಲ್ಲಾ ಚಾಲಕರಿಗಾಗಿ ಉಳಿಸಲಾಗಿದೆ",
    add: "ಇಲ್ಲಿ ಡಾಬಾ ಸೇರಿಸಿ",
    addName: "ಹೆಸರು (ಐಚ್ಛಿಕ)",
    note: "ಸ್ಥಳಗಳು OpenStreetMap ನಿಂದ. ಚಾಲಕರು ಬೆಲೆ ಹೇಳುವವರೆಗೆ “ಕಡಿಮೆ ಬೆಲೆ” ಅಂದಾಜು ಮಾತ್ರ; ಸ್ಟಾರ್‌ಗಳು ನಮ್ಮ ಚಾಲಕರಿಂದ ಮಾತ್ರ.",
    eta: (t) => `~${t}`,
  },
};

const ICON = { tea: "☕", cafe: "☕", fast_food: "🥙", food_court: "🍽️", services: "🍽️" };
export const foodIcon = (kind) => ICON[kind] || "🍛";

export class FoodUI {
  constructor({ nav, truckId, lang, onToast = () => {} }) {
    this.nav = nav;
    this.truckId = truckId;
    this.lang = lang; // () => current language
    this.onToast = onToast;
    this.data = null; // last /api/trucks/{id}/food answer
    this.forKey = "";
    this.at = 0;
    this.markers = new Map();
    this.focus = null;
    this.open_ = false;
    this.rating = null; // place id whose rating form is open
    this.nav.map.on("zoomend", () => this.drawPins());
  }

  t() {
    return FOOD_T[this.lang()] || FOOD_T.en;
  }

  name(v) {
    return (v.names && v.names[this.lang()]) || v.name;
  }

  // ── data ──────────────────────────────────────────────────────────────
  async refresh(routeKey, force = false) {
    const now = Date.now();
    if (!force && routeKey === this.forKey && now - this.at < 60_000) return;
    this.forKey = routeKey;
    this.at = now;
    try {
      this.data = await (await fetch(`/api/trucks/${this.truckId}/food`)).json();
    } catch {
      return; // offline: keep what we have
    }
    this.drawPins();
    if (this.open_) this.renderSheet();
  }

  // ── route choices ─────────────────────────────────────────────────────
  optionTags(o, options) {
    const f = o.food;
    if (!f) return "";
    const T = this.t();
    let tags = f.good ? `<span class="tag food">🍛 ${escapeHtml(T.good(f.good))}</span>` : "";
    const score = (x) => (x.food && x.food.best ? x.food.best.score : 0);
    const top = Math.max(...options.map(score));
    if (options.length > 1 && top > 0 && score(o) === top && options.filter((x) => score(x) === top).length === 1) tags += `<span class="tag good">${escapeHtml(T.best)}</span>`;
    return tags;
  }

  metaLine(meal) {
    if (!meal) return "";
    const T = this.t();
    const facts = [fmtDist(meal.km, this.lang()), T.eta(meal.eta), this.priceText(meal), T.parking[meal.parking] ?? ""].filter(Boolean);
    return `${foodIcon(meal.kind)} <b>${escapeHtml(T.meals[meal.meal] || T.meals.break)}:</b> ${escapeHtml(this.name(meal))} · ${escapeHtml(facts.join(" · "))}`;
  }

  priceText(v) {
    const T = this.t();
    if (v.price_inr) return T.priceInr(v.price_inr);
    return v.price === "cheap" ? T.price.cheap : v.price === "costly" ? T.price.costly : "";
  }

  // ── driving: the next meal stop in "Ahead" ────────────────────────────
  aheadItem(meal) {
    if (!meal || meal.km > 60) return "";
    const T = this.t();
    const sub = [T.meals[meal.meal] || "", this.priceText(meal), T.parking[meal.parking] ?? "", meal.across ? T.side.across : T.side[meal.side]].filter(Boolean).join(" · ");
    return `<div class="item food" data-food-open="1"><span class="ic">${foodIcon(meal.kind)}</span><span class="nm">${escapeHtml(this.name(meal))}<small>${escapeHtml(sub)}</small></span><span class="km">${escapeHtml(fmtDist(meal.km, this.lang()))}</span></div>`;
  }

  // ── map pins ──────────────────────────────────────────────────────────
  drawPins() {
    const stops = (this.data && this.data.stops) || [];
    const meal = this.data && this.data.meal;
    const z = this.nav.map.getZoom();
    const want = new Map();
    for (const v of stops) {
      if (!v.good && v.id !== meal?.id && v.id !== this.focus) continue;
      const pick = v.id === meal?.id || v.id === this.focus;
      const label = pick || z >= 13;
      want.set(`${v.id}:${pick}:${label}:${v.stars}`, { v, pick, label });
    }
    for (const [k, mk] of this.markers) if (!want.has(k)) (mk.remove(), this.markers.delete(k));
    for (const [k, { v, pick, label }] of want) {
      if (this.markers.has(k)) continue;
      const el = document.createElement("div");
      el.className = `foodpin${pick ? " pick" : ""}`;
      el.innerHTML = `<div class="fp">${foodIcon(v.kind)}</div>${label ? `<div class="fplbl">${escapeHtml(this.name(v))}${v.stars ? ` · ★${v.stars}` : ""}</div>` : ""}`;
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        this.open(v.id);
      });
      const mk = new maplibregl.Marker({ element: el, anchor: "top", offset: [0, -13] }).setLngLat([v.lng, v.lat]).addTo(this.nav.map);
      this.markers.set(k, mk);
    }
  }

  // ── the voice said where to eat ───────────────────────────────────────
  show(p) {
    if (p.stops && p.stops.length) this.data = { ...(this.data || {}), stops: p.stops, meal: p.meal || this.data?.meal };
    else if (p.meal && this.data) this.data.meal = p.meal;
    this.focus = p.focus_id || null;
    this.drawPins();
    if (this.open_) this.renderSheet();
  }

  // ── the sheet ─────────────────────────────────────────────────────────
  open(focusId = null) {
    this.open_ = true;
    if (focusId) this.focus = focusId;
    document.getElementById("foodSheet").classList.add("show");
    this.renderSheet();
    this.refresh(this.forKey, true);
  }

  close() {
    this.open_ = false;
    this.rating = null;
    document.getElementById("foodSheet").classList.remove("show");
  }

  itemHtml(v) {
    const T = this.t();
    const facts = [
      this.priceText(v),
      v.stars ? T.stars(v.stars, v.ratings) : T.unrated,
      T.parking[v.parking] ?? "",
      v.diet ? T.diet[v.diet] : "",
      v.open === false ? T.closed : "",
    ].filter(Boolean);
    const where = `${fmtDist(v.km, this.lang())} · ${T.eta(v.eta)} · ${v.across ? T.side.across : T.side[v.side]}`;
    const meal = this.data?.meal?.id === v.id ? `<span class="tag food">${escapeHtml(T.meals[this.data.meal.meal] || "")}</span> ` : "";
    const form = this.rating === v.id ? this.rateForm(v) : "";
    return `<div class="fitem${v.id === this.focus ? " focus" : ""}${v.good ? "" : " weak"}" data-id="${escapeHtml(v.id)}">
      <span class="fic">${foodIcon(v.kind)}</span>
      <div class="fnm"><b>${meal}${escapeHtml(this.name(v))}</b><small>${escapeHtml(facts.join(" · "))}</small><small class="muted">${escapeHtml(where)}</small></div>
      <button class="mini" data-rate="${escapeHtml(v.id)}">${escapeHtml(T.rate)}</button>
    </div>${form}`;
  }

  rateForm(v) {
    const T = this.t();
    const stars = [1, 2, 3, 4, 5].map((n) => `<button class="star" data-star="${n}" aria-label="${n}">★</button>`).join("");
    return `<div class="rateform" data-for="${escapeHtml(v.id)}">
      <div class="rq">${escapeHtml(T.rateQ(this.name(v)))}</div>
      <div class="stars">${stars}</div>
      <div class="rrow"><input type="number" inputmode="numeric" min="10" max="1500" class="rprice" placeholder="${escapeHtml(T.pricePh)}" />
      <span class="small">${escapeHtml(T.parkingQ)}</span><button class="mini" data-park="1">${escapeHtml(T.yes)}</button><button class="mini" data-park="0">${escapeHtml(T.no)}</button></div>
      <button class="go small" data-save="${escapeHtml(v.id)}">${escapeHtml(T.save)}</button>
    </div>`;
  }

  renderSheet() {
    const T = this.t();
    const d = this.data || {};
    document.getElementById("foodTitle").textContent = T.title;
    const diet = d.diet || "any";
    document.getElementById("foodDiet").innerHTML =
      `<span class="small muted">${escapeHtml(T.eat)}</span>` +
      ["any", "veg", "nonveg"].map((k) => `<button class="chip${k === diet ? " on" : ""}" data-diet="${k}">${escapeHtml(T.diets[k])}</button>`).join("");
    const stops = d.stops || [];
    const meal = d.meal ? `<div class="fmeal">${this.metaLine(d.meal)}</div>` : "";
    const empty = !stops.length ? `<div class="none">${escapeHtml(d.status && d.status.places ? T.none : T.noData)}</div>` : "";
    document.getElementById("foodList").innerHTML = meal + stops.map((v) => this.itemHtml(v)).join("") + empty;
    document.getElementById("foodAdd").textContent = T.add;
    document.getElementById("foodNote").textContent = T.note;
    const f = document.querySelector("#foodList .focus");
    if (f) f.scrollIntoView({ block: "nearest" });
  }

  // ── taps in the sheet ─────────────────────────────────────────────────
  async onClick(e) {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.diet) {
      await fetch(`/api/trucks/${this.truckId}/food/pref`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ diet: b.dataset.diet }) }).catch(() => {});
      return this.refresh(this.forKey, true);
    }
    if (b.dataset.rate) {
      this.rating = this.rating === b.dataset.rate ? null : b.dataset.rate;
      this.form = { stars: null, parking: null };
      return this.renderSheet();
    }
    const form = b.closest(".rateform");
    if (b.dataset.star && form) {
      this.form.stars = +b.dataset.star;
      form.querySelectorAll(".star").forEach((s) => s.classList.toggle("on", +s.dataset.star <= this.form.stars));
      return;
    }
    if (b.dataset.park && form) {
      this.form.parking = b.dataset.park === "1";
      form.querySelectorAll("[data-park]").forEach((s) => s.classList.toggle("on", s === b));
      return;
    }
    if (b.dataset.save && form) {
      const price = parseInt(form.querySelector(".rprice").value, 10);
      const body = { truck_id: this.truckId, stars: this.form.stars, parking: this.form.parking, price_inr: price >= 10 && price <= 1500 ? price : null, client_ref: `tap-${b.dataset.save}-${Date.now()}` };
      if (body.stars == null && body.parking == null && body.price_inr == null) return;
      const r = await fetch(`/api/food/${encodeURIComponent(b.dataset.save)}/rate`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).catch(() => null);
      if (r && r.ok) this.onToast(this.t().saved);
      this.rating = null;
      return this.refresh(this.forKey, true);
    }
    if (b.id === "foodAdd") {
      const row = document.getElementById("foodAddRow");
      row.hidden = !row.hidden;
      document.getElementById("foodAddName").placeholder = this.t().addName;
      document.getElementById("foodAddSave").textContent = this.t().save;
      if (!row.hidden) document.getElementById("foodAddName").focus();
      return;
    }
    if (b.id === "foodAddSave") {
      const name = document.getElementById("foodAddName").value.trim().slice(0, 80);
      document.getElementById("foodAddRow").hidden = true;
      document.getElementById("foodAddName").value = "";
      const r = await fetch("/api/food/places", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ truck_id: this.truckId, name, client_ref: `add-${Date.now()}` }) }).catch(() => null);
      if (r && r.ok) this.onToast(this.t().saved);
      return this.refresh(this.forKey, true);
    }
  }
}
