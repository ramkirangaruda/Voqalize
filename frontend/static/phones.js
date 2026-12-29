// Phones on the fleet desk: connect a driver's phone to a truck with a one-time code, make an
// invite link for several people (judges, testers), and see or disconnect what is signed in.
const $ = (id) => document.getElementById(id);
const make = (tag, props = {}, ...kids) => {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids);
  return e;
};
const when = (ts) => new Date(ts * 1000).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

const btn = make("button", { className: "btn", id: "phonesBtn", title: "Connect drivers' phones, and see who is signed in" }, "📱 Phones");
$("detailsBtn")?.before(btn);
const list = make("div", { className: "small" });
const out = make("div", { className: "phcode" });
const pickTruck = make("select", { id: "phTruck" });
const close = make("button", { className: "round sm", textContent: "✕" });
const one = make("button", { className: "btn primary", id: "phOne", textContent: "Code for one phone (24 hours)" });
const many = make("button", { className: "btn", id: "phMany", textContent: "Invite link for 25 people (14 days)" });
const signOut = make("button", { className: "btn", textContent: "Sign out of the fleet desk" });
const panel = make("section", { className: "card drawer", id: "phonesPanel" },
  make("div", { className: "rowhead" }, make("b", { textContent: "Phones" }), close),
  make("p", { className: "muted small", textContent: "A driver's phone is connected to one truck and sees only that truck. Give the code to the driver: they type it on the driver screen, or open the link. Anyone with an invite link can act as that truck's driver, so share it only with people you trust." }),
  make("div", { className: "phmake" }, pickTruck, " ", one, " ", many), out, make("h3", { textContent: "Signed in" }), list, make("p", {}, signOut));
document.body.append(panel);

async function post(path, body = {}) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : `HTTP ${r.status}`);
  return data;
}

function row(text, label, path) {
  const b = make("button", { className: "btn sm", textContent: label });
  b.onclick = async () => {
    b.disabled = true;
    await post(path).catch(() => {});
    load();
  };
  return make("div", { className: "phrow" }, make("span", { textContent: text }), " ", b);
}

async function load() {
  const r = await fetch("/api/auth/devices").catch(() => null);
  if (!r?.ok) return;
  const d = await r.json();
  if (!pickTruck.options.length) pickTruck.append(...d.trucks.map((t) => make("option", { textContent: t })));
  signOut.hidden = d.me === "local";
  one.disabled = many.disabled = !d.ready;
  if (!d.ready) {
    list.textContent = "FLEET_KEY is not set, so only this computer can use the server and phones cannot connect. Set it (at least 12 characters) and restart the server.";
    return;
  }
  list.replaceChildren(
    ...d.devices.map((s) => s.id === d.me
      ? make("div", { className: "phrow", textContent: "This browser (fleet desk)" })
      : row(`${s.role === "owner" ? "Fleet desk" : `Driver, ${s.truck_id}`} · ${s.label || "phone"} · last seen ${when(s.last_seen)}`, "Disconnect", `/api/auth/devices/${encodeURIComponent(s.id)}/revoke`)),
    ...d.codes.map((c) => row(`Unused code for ${c.truck_id} · ${c.uses_left} left · until ${when(c.expires_at)}`, "Cancel", `/api/auth/codes/${encodeURIComponent(c.id)}/revoke`)),
  );
}

async function code(uses, hours) {
  try {
    const c = await post("/api/auth/codes", { truck_id: pickTruck.value, uses, hours });
    const link = `${globalThis.SAATHI_BASE || location.origin}/driver?truck=${encodeURIComponent(c.truck)}#pair=${c.code}`;
    const copy = make("button", { className: "btn sm", textContent: "Copy link" });
    copy.onclick = () => navigator.clipboard.writeText(link).then(() => (copy.textContent = "Copied"), () => {});
    out.replaceChildren(make("div", { className: "phbig", textContent: c.code }), make("div", { className: "small" }, `For ${c.truck}, ${uses === 1 ? "one phone" : `up to ${uses} phones`}, until ${when(c.expires_at)}. It is shown only once. `, copy), make("div", { className: "small phlink", textContent: link }));
  } catch (e) {
    out.textContent = `Not made: ${e.message}`;
  }
  load();
}
one.onclick = () => code(1, 24);
many.onclick = () => code(25, 24 * 14);
signOut.onclick = () => globalThis.SaathiAuth.signOut();
close.onclick = () => panel.classList.remove("show");
btn.onclick = () => {
  if (panel.classList.toggle("show")) load();
  else out.replaceChildren();
};
