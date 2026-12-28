// Driver photo checks on the fleet desk: who is enrolled, checks that need the owner's eyes
// (with the photo next to the enrolment photo), "Check now", approve or reset an enrolment.
//
// Self-contained: it adds its own header button and panel, and talks only to /api/identity/...
// When the server has FLEET_KEY set, it asks for the key once and keeps it in this browser.
import { TRUCK_COLORS } from "./map.js?v=8";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const KEY = "saathi-fleet-key";
const key = () => {
  try {
    return localStorage.getItem(KEY) || "";
  } catch {
    return "";
  }
};

// ── header button and panel ───────────────────────────────────────────────
const btn = document.createElement("button");
btn.className = "btn";
btn.id = "idBtn";
btn.title = "Random photo checks of who is driving each truck";
btn.innerHTML = '🪪 Driver checks <span class="cnt idf-cnt" id="idCount" hidden></span>';
const anchor = $("detailsBtn");
anchor?.parentNode.insertBefore(btn, anchor);

const panel = document.createElement("section");
panel.className = "card drawer idf";
panel.id = "idPanel";
panel.innerHTML = `<div class="rowhead"><b>Driver photo checks</b><button class="round sm" id="idClose">✕</button></div>
  <p class="muted small">At random times, only when the truck is stopped, the driver app takes two photos (one looking at the camera, one with the head turned)
  and compares the face with the driver's enrolment photo. Good matches end quietly. Everything else waits here for you. A score is a hint, not proof:
  look at the photos and call the driver before you act.</p>
  <div class="small" id="idStatus"></div>
  <h3>Needs your eyes</h3><div class="idf-list" id="idAlerts"></div>
  <h3>Trucks</h3><div class="idf-trucks" id="idTrucks"></div>
  <h3>Recent checks</h3><div class="idf-list recent" id="idRecent"></div>`;
document.body.appendChild(panel);

btn.onclick = () => {
  for (const id of ["details", "signsPanel"]) $(id)?.classList.remove("show");
  panel.classList.toggle("show");
  load(true);
};
$("idClose").onclick = () => panel.classList.remove("show");
for (const id of ["detailsBtn", "signsBtn"]) $(id)?.addEventListener("click", () => panel.classList.remove("show"));

// ── data ──────────────────────────────────────────────────────────────────
async function api(path, body) {
  const headers = { "X-Fleet-Key": key() };
  const init = body === undefined ? { headers } : { method: "POST", headers: { ...headers, "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const r = await fetch(`/api/identity${path}`, init);
  if (r.status === 401) {
    const k = prompt("Fleet key for driver photo checks (set as FLEET_KEY on the server):");
    if (k) {
      try {
        localStorage.setItem(KEY, k);
      } catch {}
      return api(path, body);
    }
    throw new Error("no key");
  }
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r;
}

const photoUrls = new Map(); // photo path -> blob: URL (photos need the key header, so no plain <img src>)
async function photo(path) {
  if (photoUrls.has(path)) return photoUrls.get(path);
  try {
    const r = await api(path);
    const u = URL.createObjectURL(await r.blob());
    photoUrls.set(path, u);
    return u;
  } catch {
    photoUrls.set(path, null);
    return null;
  }
}
async function fillPhotos(box) {
  for (const img of box.querySelectorAll("img[data-src]")) {
    const u = await photo(img.dataset.src);
    if (u) img.src = u;
    else img.replaceWith(Object.assign(document.createElement("div"), { className: "idf-nophoto", textContent: img.dataset.none || "no photo" }));
    img.removeAttribute("data-src");
  }
}

// ── rendering ─────────────────────────────────────────────────────────────
const STATUS = {
  match: ["Match", "good"],
  mismatch: ["Different face", "bad"],
  unclear: ["Unsure", "warn"],
  no_face: ["No clear face", "warn"],
  missed: ["Missed", "warn"],
  review: ["Look at photo", "warn"],
};
const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "");
const dot = (tid) => `<span class="dot" style="background:${TRUCK_COLORS[tid] || "#888"}"></span>`;

function alertCard(a) {
  const [label, cls] = STATUS[a.status] || [a.status, "warn"];
  const photos = a.photos
    ? `<figure><img data-src="/checks/${esc(a.id)}/photo?frame=0" alt="Check photo" /><figcaption>Check photo</figcaption></figure>
       ${a.photos > 1 ? `<figure><img data-src="/checks/${esc(a.id)}/photo?frame=1" alt="Head turned" /><figcaption>Head turned</figcaption></figure>` : ""}`
    : `<div class="idf-nophoto">no photo${a.status === "missed" ? " (not answered)" : ""}</div>`;
  return `<div class="idf-alert" data-id="${esc(a.id)}">
    <div class="idf-photos">
      <figure><img data-src="/trucks/${esc(a.truck_id)}/enrol-photo" data-none="no enrolment photo" alt="Enrolment photo" /><figcaption>Enrolled: ${esc(a.driver_name)}</figcaption></figure>
      ${photos}
    </div>
    <div class="idf-body">
      <div>${dot(a.truck_id)}<b>${esc(a.truck_id)}</b> <span class="idf-tag ${cls}">${esc(label)}</span>
        ${a.score != null ? `<span class="muted small">similarity ${a.score.toFixed(2)}</span>` : ""}</div>
      <div class="small">${esc(a.text)}</div>
      <div class="muted small">${esc(when(a.answered_at))}${a.faces > 1 ? ` · ${a.faces} faces in the photo` : ""}${a.reason === "owner" ? " · you asked for it" : ""}</div>
      <div class="acts">
        <button class="btn primary" data-review="driver">It's ${esc(a.driver_name.split(" ")[0])}</button>
        <button class="btn danger" data-review="not_driver">Not the driver</button>
      </div>
    </div>
  </div>`;
}

const CONSENT = { given: "agreed", declined: "said no", null: "not asked yet" };
const ENROL = { none: "not enrolled", pending: "enrolled, waiting for your approval", approved: "enrolled" };
function truckRow(tid, t) {
  const open = t.open
    ? t.open.due
      ? t.open.motion?.safe
        ? "check on the driver's screen now"
        : "check due, waiting for the truck to stop"
      : "next check planned (time kept secret)"
    : "";
  const last = t.last ? `last: ${(STATUS[t.last.status] || [t.last.status])[0]}${t.last.score != null ? ` (${t.last.score.toFixed(2)})` : ""}, ${when(t.last.answered_at)}` : "no checks yet";
  return `<div class="idf-truck" data-truck="${esc(tid)}">
    <div class="idf-thumb">${t.has_photo ? `<img data-src="/trucks/${esc(tid)}/enrol-photo" alt="" />` : '<div class="idf-nophoto">—</div>'}</div>
    <div class="idf-body">
      <div>${dot(tid)}<b>${esc(tid)}</b> ${esc(t.driver)} · <span class="muted">${esc(CONSENT[t.consent] || t.consent)}, ${esc(ENROL[t.enrolment] || t.enrolment)}</span></div>
      <div class="muted small">${esc(last)}${open ? ` · ${esc(open)}` : ""}</div>
      <div class="acts">
        ${t.enrolment === "pending" ? '<button class="btn primary" data-act="approve">Approve enrolment</button>' : ""}
        ${t.consent === "given" ? '<button class="btn" data-act="check-now">Check now</button>' : ""}
        ${t.enrolment !== "none" ? '<button class="btn" data-act="reset">Reset enrolment</button>' : ""}
      </div>
    </div>
  </div>`;
}

function recentRow(c) {
  const [label, cls] = STATUS[c.status] || [c.status, "warn"];
  const dec = c.decision ? ` · you said: ${c.decision === "driver" ? "it's the driver" : "NOT the driver"}` : "";
  return `<div class="idf-recent">${dot(c.truck_id)}<b>${esc(c.truck_id)}</b> <span class="idf-tag ${cls}">${esc(label)}</span>
    <span class="muted small">${esc(when(c.answered_at))}${c.score != null ? ` · ${c.score.toFixed(2)}` : ""}${esc(dec)}</span></div>`;
}

let data = null;
let lastHtml = "";
async function load(force = false) {
  try {
    data = await (await api("/fleet")).json();
  } catch {
    return;
  }
  const n = data.alerts.length;
  $("idCount").hidden = !n;
  $("idCount").textContent = n;
  if (!panel.classList.contains("show")) return;
  const st = data.status;
  const notes = [];
  if (!st.enabled) notes.push("Photo checks are off on the server (FACE_CHECKS=0).");
  else if (st.engine === "off") notes.push("Automatic face matching is off: every check comes here for you to look at.");
  else if (!st.models_present) notes.push("Face models are not downloaded yet: checks come here for you to look at until they are.");
  if (st.error) notes.push(`Matching problem: ${st.error}`);
  if (!st.encrypted) notes.push("Photos are stored unencrypted: set FACE_PHOTO_KEY on the server.");
  if (!st.fleet_key) notes.push("Anyone with this page's address can see these photos: set FLEET_KEY on the server.");
  const html = [
    notes.map((x) => `<div class="idf-note">${esc(x)}</div>`).join("") +
      `<div class="muted small">Matching: ${esc(st.engine)} (${esc(st.model)}), match at similarity ≥ ${st.thresholds.match}, unsure from ${st.thresholds.unsure}. Photos of a match are deleted after ${st.retention.match_hours} h, others after ${st.retention.other_days} days.</div>`,
    data.alerts.map(alertCard).join("") || '<div class="muted small">Nothing to look at.</div>',
    Object.entries(data.trucks).map(([tid, t]) => truckRow(tid, t)).join(""),
    data.recent.map(recentRow).join("") || '<div class="muted small">No checks yet. Start a trip on a driver screen, or press "Check now".</div>',
  ];
  const all = html.join("\u0000");
  if (!force && all === lastHtml) return;
  lastHtml = all;
  [$("idStatus").innerHTML, $("idAlerts").innerHTML, $("idTrucks").innerHTML, $("idRecent").innerHTML] = html;
  fillPhotos(panel);
}

panel.addEventListener("click", async (e) => {
  const rv = e.target.closest("[data-review]");
  if (rv) {
    const id = rv.closest("[data-id]").dataset.id;
    rv.disabled = true;
    await api(`/checks/${encodeURIComponent(id)}/review`, { decision: rv.dataset.review }).catch(() => {});
    return load(true);
  }
  const act = e.target.closest("[data-act]");
  if (act) {
    const tid = act.closest("[data-truck]").dataset.truck;
    if (act.dataset.act === "reset" && !confirm(`Delete ${tid}'s enrolment photos? The driver will be asked to enrol again.`)) return;
    act.disabled = true;
    await api(`/trucks/${encodeURIComponent(tid)}/${act.dataset.act}`, {}).catch(() => {});
    for (const [k, u] of photoUrls) if (k.includes(`/trucks/${tid}/`)) (u && URL.revokeObjectURL(u), photoUrls.delete(k));
    return load(true);
  }
});

load();
setInterval(load, 8000);
window.__idfleet = { load, get data() { return data; } };
