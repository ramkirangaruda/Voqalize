// Chalans panel on the fleet desk: every traffic fine with who was driving and why.
//
// Self-contained: it adds its own header button and drawer, so fleet.html only loads this
// script and its stylesheet. The server works out the driver and the likely reason
// (backend/app/chalans.py); this page shows it, takes a new chalan (typed, or the e-challan
// SMS pasted in, with photos) and records who takes over a truck.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
// Chalans are issued in India: show and type their times in India time, whatever the computer's clock says.
const TZ = "Asia/Kolkata";
const when = (ts) => new Date(ts * 1000).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone: TZ });
const fromInput = (v) => (v ? new Date(`${v}:00+05:30`).getTime() / 1000 : NaN);
const post = (url, body) =>
  fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) }).then(async (r) => {
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail || `HTTP ${r.status}`);
    return j;
  });

const WHO = { driver: "the driver", owner: "the owner", either: "driver or owner" };
const STRENGTH = { strong: "✔", some: "•", against: "✖", unknown: "?" };

let data = null;
let drivers = null;
let rendered = "";

// ─── the button and the drawer ────────────────────────────────────────────

const btn = document.createElement("button");
btn.className = "btn";
btn.id = "chalansBtn";
btn.title = "Traffic chalans: who was driving and why";
btn.innerHTML = '🧾 Chalans <span class="cnt chcnt" id="chalansCount" hidden></span>';
const anchor = $("detailsBtn");
anchor ? anchor.before(btn) : document.querySelector("header.top")?.append(btn);

const panel = document.createElement("section");
panel.className = "card drawer";
panel.id = "chalansPanel";
panel.innerHTML = `
  <div class="rowhead"><b>Chalans · who was driving and why</b>
    <span><button class="btn sm primary" id="chAddBtn">+ Add chalan</button> <button class="round sm" id="chClose">✕</button></span></div>
  <form class="chform" id="chForm" hidden>
    <label class="wide">Paste the e-challan SMS (optional)
      <textarea id="chSms" rows="3" placeholder="Challan No. ... issued against vehicle no. DL1LAB2290 for Over Speeding on 12/12/2026 at 14:32 ... Rs 2000"></textarea></label>
    <div class="wide"><button type="button" class="btn sm" id="chRead">Read the SMS</button> <span class="small muted" id="chReadMsg"></span></div>
    <div class="wide chwarn" id="chWarn" hidden></div>
    <label>Truck <select id="chTruck"></select></label>
    <label id="chPlateWrap" hidden>Vehicle number on the chalan <input id="chPlate" placeholder="e.g. DL 1L AB 2290" /></label>
    <label>Date and time on the chalan (India time) <input type="datetime-local" id="chWhen" required /></label>
    <label>Offence <select id="chOffence"></select></label>
    <label>Offence as written <input id="chOffText" placeholder="e.g. Over speeding 74/60" /></label>
    <label>Amount, ₹ <input type="number" id="chAmount" min="0" step="1" /></label>
    <label>Chalan number <input id="chNo" /></label>
    <label>Place on the chalan <input id="chPlace" placeholder="e.g. Mukarba Chowk" /></label>
    <label>Photo of the chalan <input type="file" id="chPhoto" accept="image/*" capture="environment" multiple /></label>
    <label class="wide">Note <input id="chNote" /></label>
    <div class="wide"><button class="btn primary" id="chSave">Save and find the driver</button> <span class="small" id="chSaveMsg"></span></div>
  </form>
  <div class="chsum" id="chSum"></div>
  <div class="chlist" id="chList"></div>
  <h3>Who is driving</h3>
  <p class="muted small">When another driver takes a truck, record it here, so a chalan that arrives weeks later names the person who was really driving.</p>
  <div class="chdrivers" id="chDrivers"></div>
  <p class="muted small" style="font-size:11px">Reasons come from the trip, GPS and warnings recorded at that time. Speed limits are the national limits for goods vehicles (80 km/h on expressways and four-lane divided roads, 60 km/h elsewhere, MoRTH 2018); a lower local limit may apply. Check any chalan on echallan.parivahan.gov.in, never through a link in an SMS.</p>`;
(document.querySelector("section.drawer:last-of-type") || document.body.lastElementChild).after(panel);

const others = () => ["details", "signsPanel"].map($).filter(Boolean);
btn.onclick = () => {
  others().forEach((p) => p.classList.remove("show"));
  panel.classList.toggle("show");
  if (panel.classList.contains("show")) load(true);
};
["detailsBtn", "signsBtn"].forEach((id) => $(id)?.addEventListener("click", () => panel.classList.remove("show")));
$("chClose").onclick = () => panel.classList.remove("show");
$("chAddBtn").onclick = () => {
  const f = $("chForm");
  f.hidden = !f.hidden;
  if (!f.hidden && !$("chWhen").value) $("chWhen").value = localInput(Date.now() / 1000);
};

function localInput(ts) {
  return new Date(ts * 1000 + 5.5 * 3600 * 1000).toISOString().slice(0, 16);
}

// ─── the form ─────────────────────────────────────────────────────────────

function fillSelects() {
  if (!data || !drivers) return;
  if (!$("chTruck").options.length) {
    $("chTruck").innerHTML = drivers.trucks.map((t) => `<option value="${esc(t.truck_id)}">${esc(t.truck_id)} · ${esc(t.plate)}</option>`).join("") + '<option value="">Another vehicle</option>';
  }
  if (!$("chOffence").options.length) {
    $("chOffence").innerHTML = '<option value="">Not known</option>' + data.offences.map((o) => `<option value="${esc(o.code)}">${esc(o.label)}</option>`).join("");
  }
}

$("chTruck").onchange = () => ($("chPlateWrap").hidden = !!$("chTruck").value);
$("chRead").onclick = async () => {
  const text = $("chSms").value.trim();
  if (!text) return;
  try {
    const p = await post("/api/chalans/parse", { text });
    if (p.truck_id) $("chTruck").value = p.truck_id;
    else if (p.plate) {
      $("chTruck").value = "";
      $("chPlate").value = p.plate;
    }
    $("chPlateWrap").hidden = !!$("chTruck").value;
    if (p.ts) $("chWhen").value = localInput(p.ts);
    if (p.offence) $("chOffence").value = p.offence;
    if (p.offence_text) $("chOffText").value = p.offence_text;
    if (p.amount) $("chAmount").value = p.amount;
    if (p.chalan_no) $("chNo").value = p.chalan_no;
    if (p.place) $("chPlace").value = p.place;
    const got = ["plate", "ts", "offence", "amount", "chalan_no", "place"].filter((k) => p[k]).length;
    $("chReadMsg").textContent = `Read ${got} of 6 fields${p.plate ? ` (vehicle ${p.plate})` : ""}. Check them before saving.`;
    $("chWarn").hidden = !p.warnings.length;
    $("chWarn").innerHTML = p.warnings.map((w) => `⚠ ${esc(w)}`).join("<br>");
  } catch (e) {
    $("chReadMsg").textContent = `Could not read it: ${e.message}`;
  }
};

// Phone photos are large: send a JPEG at most 1600 px on its long side.
function shrink(file) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      const k = Math.min(1, 1600 / Math.max(img.width, img.height));
      const c = document.createElement("canvas");
      c.width = Math.round(img.width * k);
      c.height = Math.round(img.height * k);
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(img.src);
      resolve(c.toDataURL("image/jpeg", 0.82));
    };
    img.onerror = () => reject(new Error("not an image"));
    img.src = URL.createObjectURL(file);
  });
}

$("chForm").onsubmit = async (e) => {
  e.preventDefault();
  const truck = $("chTruck").value;
  const ts = fromInput($("chWhen").value);
  if (!isFinite(ts)) return ($("chSaveMsg").textContent = "Give the date and time on the chalan.");
  const body = {
    truck_id: truck || null,
    plate: truck ? null : $("chPlate").value.trim() || null,
    ts,
    offence: $("chOffence").value || null,
    offence_text: $("chOffText").value || null,
    amount: $("chAmount").value ? +$("chAmount").value : null,
    chalan_no: $("chNo").value || null,
    place: $("chPlace").value || null,
    note: $("chNote").value || null,
    sms: $("chSms").value.trim() || null,
  };
  $("chSave").disabled = true;
  $("chSaveMsg").textContent = "Saving…";
  try {
    const c = await post("/api/chalans", body);
    for (const f of $("chPhoto").files) {
      try {
        await post(`/api/chalans/${encodeURIComponent(c.id)}/photos`, { data_url: await shrink(f) });
      } catch (err) {
        $("chSaveMsg").textContent = `Saved, but a photo was not: ${err.message}`;
      }
    }
    $("chForm").reset();
    $("chForm").hidden = true;
    $("chWarn").hidden = true;
    $("chReadMsg").textContent = "";
    $("chPlateWrap").hidden = true;
    if (!$("chSaveMsg").textContent.startsWith("Saved, but")) $("chSaveMsg").textContent = "";
    await load(true);
    document.getElementById(`ch-${c.id}`)?.scrollIntoView({ block: "nearest" });
  } catch (err) {
    $("chSaveMsg").textContent = err.message;
  } finally {
    $("chSave").disabled = false;
  }
};

// ─── the list ─────────────────────────────────────────────────────────────

function verdict(r) {
  if (r.supported === true) return '<span class="chtag ok">Trip data agrees</span>';
  if (r.supported === false) return '<span class="chtag bad">Trip data disagrees</span>';
  if (r.source === "data") return '<span class="chtag guess">Guessed from trip data</span>';
  return '<span class="chtag none">Not checkable from trip data</span>';
}

function card(c) {
  const a = c.analysis || {};
  const r = a.reason || {};
  const d = a.driver || {};
  const at = a.at || {};
  const who = d.name
    ? `<b>${esc(d.name)}</b> <span class="muted small">${d.source === "shift" ? "recorded shift" : "assigned driver, no shift recorded"}</span>`
    : '<b>Driver not known</b>';
  const where = at.lat != null
    ? `<a class="small" target="_blank" rel="noopener" href="https://www.openstreetmap.org/?mlat=${at.lat}&mlon=${at.lng}#map=16/${at.lat}/${at.lng}">${esc(at.road || "map")}</a>${at.speed_kmh != null ? ` · ${at.speed_kmh} km/h${at.simulated ? " (simulated)" : ""}` : ""}${at.limit_kmh ? ` · limit ${at.limit_kmh} km/h` : ""}`
    : a.trip ? `<span class="small">trip via ${esc((a.trip.roads || []).slice(0, 3).join(", "))}</span>` : '<span class="small muted">no trip or GPS at that time</span>';
  const findings = (a.findings || []).map((f) => `<li class="f-${esc(f.strength)}"><span>${STRENGTH[f.strength] || "•"}</span> ${esc(f.text)}</li>`).join("");
  const doubts = (a.doubts || []).map((x) => `<div class="chdoubt">⚠ ${esc(x)}</div>`).join("");
  const photos = (c.photos || []).map((p) => `<a target="_blank" href="${globalThis.SAATHI_BASE || ""}/api/chalans/${encodeURIComponent(c.id)}/photos/${p}"><img loading="lazy" src="${globalThis.SAATHI_BASE || ""}/api/chalans/${encodeURIComponent(c.id)}/photos/${p}" alt="chalan photo" /></a>`).join("");
  const charge = ["driver", "owner"].map((k) => `<button class="btn sm${c.charged_to === k ? " on" : ""}" data-charge="${k}">${k === "driver" ? "Driver pays" : "Owner pays"}</button>`).join("");
  return `<div class="chc${c.status === "new" ? " new" : ""}" id="ch-${esc(c.id)}" data-id="${esc(c.id)}">
    <div class="chtop"><span class="chwhen">${when(c.ts)}</span> <b>${esc(c.truck_id || "")}</b> <span class="muted small">${esc(c.plate)}</span>
      ${c.source === "sample" ? '<span class="utag">Sample</span>' : ""} ${c.status === "new" ? '<span class="chtag new">New</span>' : ""}
      <span class="chamt">${c.amount != null ? inr.format(c.amount) : ""}</span></div>
    <div class="chwho">${who} · ${where}</div>
    <div class="chwhy"><b>${esc(r.text || "Reason not known")}</b> ${verdict(r)} ${r.usually ? `<span class="muted small">usually paid by ${WHO[r.usually] || r.usually}</span>` : ""}
      ${c.offence_text ? `<div class="small muted">On the chalan: “${esc(c.offence_text)}”${c.chalan_no ? ` · No. ${esc(c.chalan_no)}` : ""}${c.place ? ` · ${esc(c.place)}` : ""}</div>` : ""}</div>
    ${doubts}
    ${findings ? `<ul class="chfind">${findings}</ul>` : ""}
    ${photos ? `<div class="chphotos">${photos}</div>` : ""}
    ${c.note ? `<div class="small muted">${esc(c.note)}</div>` : ""}
    <div class="chacts">${charge}
      <button class="btn sm${c.paid ? " on" : ""}" data-paid="${c.paid ? 0 : 1}">${c.paid ? "Paid ✔" : "Mark paid"}</button>
      ${c.status === "new" ? '<button class="btn sm" data-status="reviewed">Seen</button>' : ""}
      <button class="btn sm" data-status="${c.status === "disputed" ? "reviewed" : "disputed"}">${c.status === "disputed" ? "Disputed ✔" : "Dispute"}</button>
      <label class="btn sm chphoto">+ Photo<input type="file" accept="image/*" capture="environment" hidden data-photo /></label>
      <button class="btn sm" data-reanalyse>Check again</button>
      <button class="btn sm danger" data-delete>Delete</button></div>
  </div>`;
}

function render(force = false) {
  if (!data) return;
  const n = data.new;
  $("chalansCount").hidden = !n;
  $("chalansCount").textContent = n;
  if (!panel.classList.contains("show")) return;
  fillSelects();
  const sig = JSON.stringify([data.chalans, drivers]);
  // Never rebuild under someone typing a driver's name.
  const busy = [...$("chDrivers").querySelectorAll("input")].some((i) => i.value || i === document.activeElement);
  if (!force && (sig === rendered || busy)) return;
  rendered = sig;
  $("chSum").innerHTML = data.by_driver.length
    ? data.by_driver
        .map((s) => `<span class="chpill"><b>${esc(s.driver)}</b> ${s.count} chalan${s.count === 1 ? "" : "s"} · ${inr.format(s.amount)}${s.unpaid ? ` · ${inr.format(s.unpaid)} unpaid` : ""}${s.after_warning ? ` · ${s.after_warning} after a warning` : ""}</span>`)
        .join("")
    : "";
  $("chList").innerHTML = data.chalans.length ? data.chalans.map(card).join("") : '<div class="muted small">No chalans yet. Add one when it arrives.</div>';
  $("chDrivers").innerHTML = (drivers?.trucks || [])
    .map((t) => {
      const cur = t.current || {};
      const since = cur.source === "shift" ? ` since ${when(cur.since)}` : " (assigned)";
      return `<div class="chdrv" data-truck="${esc(t.truck_id)}"><b>${esc(t.truck_id)}</b> <span class="muted small">${esc(t.plate)}</span> · ${esc(cur.name)}<span class="muted small">${since}</span>
        <span class="chdrvset"><input placeholder="New driver's name" /> <input type="datetime-local" title="From (leave empty for now)" /> <button class="btn sm" data-setdriver>Takes over</button></span></div>`;
    })
    .join("");
}

async function load(force = false) {
  try {
    const [c, d] = await Promise.all([fetch("/api/chalans").then((r) => r.json()), panel.classList.contains("show") || !drivers ? fetch("/api/drivers").then((r) => r.json()) : drivers]);
    data = c;
    drivers = d;
    render(force);
  } catch {}
}

panel.addEventListener("click", async (e) => {
  const el = e.target.closest("button");
  if (!el) return;
  const row = el.closest(".chc");
  const id = row?.dataset.id;
  try {
    if (el.dataset.charge && id) await post(`/api/chalans/${id}`, { charged_to: row.querySelector(`[data-charge="${el.dataset.charge}"]`).classList.contains("on") ? "" : el.dataset.charge, status: "reviewed" });
    else if (el.dataset.paid && id) await post(`/api/chalans/${id}`, { paid: el.dataset.paid === "1" });
    else if (el.dataset.status && id) await post(`/api/chalans/${id}`, { status: el.dataset.status });
    else if (el.hasAttribute("data-reanalyse") && id) await post(`/api/chalans/${id}/reanalyse`);
    else if (el.hasAttribute("data-delete") && id) {
      if (!confirm("Delete this chalan and its photos?")) return;
      await post(`/api/chalans/${id}/delete`);
    } else if (el.hasAttribute("data-setdriver")) {
      const box = el.closest(".chdrv");
      const [name, from] = box.querySelectorAll("input");
      if (!name.value.trim()) return name.focus();
      await post(`/api/trucks/${encodeURIComponent(box.dataset.truck)}/driver`, { driver: name.value.trim(), started: from.value ? fromInput(from.value) : null });
      name.value = "";
      from.value = "";
      drivers = null;
    } else return;
  } catch (err) {
    alert(err.message);
  }
  load(true);
});

panel.addEventListener("change", async (e) => {
  if (!e.target.matches("[data-photo]")) return;
  const id = e.target.closest(".chc")?.dataset.id;
  const f = e.target.files[0];
  if (!id || !f) return;
  try {
    await post(`/api/chalans/${encodeURIComponent(id)}/photos`, { data_url: await shrink(f) });
  } catch (err) {
    alert(err.message);
  }
  load(true);
});

load();
// A new chalan shows on the button within a minute; nothing is asked while the tab is hidden.
setInterval(() => document.visibilityState === "visible" && load(), 60000);
