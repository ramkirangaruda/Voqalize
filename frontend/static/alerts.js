// Getting an alert to the driver's ears, reliably.
//
// Alerts reach the page two ways: pushed over a server-sent-events stream (about 100 ms),
// and by the 1 s poll as a backup. This class takes both, drops duplicates, and then:
//   1. at once: chime and banner (never wait for speech)
//   2. a spoken line, one at a time, danger first, waiting for a quiet moment
//   3. drops lines that went stale (the truck has already passed that point)
//   4. falls back to the browser's voice when the voice call is down
// Every alert is timed and reported to /api/alert-metrics, so "how long does a warning
// take?" has a measured answer (see /api/alert-stats).

const STALE_MS = { blocked: 45_000, held: 45_000, approach: 90_000, arrived: 120_000, advice: 90_000, food: 120_000, food_near: 60_000, food_rate: 300_000 };
// Food suggestions wait behind every road warning and every piece of driving advice.
const PRIORITY = { blocked: 0, held: 0, approach: 1, advice: 1, arrived: 2, food: 4, food_near: 4, food_rate: 4 };
const QUIET_MS = 1200; // let the agent finish its sentence first (danger does not wait)
const MAX_WAIT_MS = 4000;
const GAP_MS = 1200;

export class AlertDelivery {
  constructor({ agent, chime, banner, report = true }) {
    this.agent = agent;
    this.chime = chime;
    this.banner = banner;
    this.report = report;
    this.seen = new Set();
    this.queue = [];
    this.busy = false;
  }

  // alert: {seq, type, text, age_ms}; channel: "sse" | "poll"
  push(alert, channel) {
    if (this.seen.has(alert.seq)) return false;
    this.seen.add(alert.seq);
    const item = { ...alert, channel, tPage: performance.now(), ageAtPage: alert.age_ms ?? 0 };
    if (item.ageAtPage > (STALE_MS[alert.type] ?? 60_000)) {
      this._metric(item, { path: "skipped", queueMs: 0, replyMs: null, ok: false, note: "stale when it reached the page" });
      return false;
    }
    // 1. Instant, local, no network.
    if (alert.type === "blocked" || alert.type === "held") {
      this.chime("danger");
      this.banner("danger", "Restriction ahead", alert.text);
    } else if (alert.type === "approach" || alert.type === "advice") {
      this.chime("info");
    }
    this.queue.push(item);
    this.queue.sort((a, b) => (PRIORITY[a.type] ?? 3) - (PRIORITY[b.type] ?? 3) || a.seq - b.seq);
    this._drain();
    return true;
  }

  async _drain() {
    if (this.busy) return;
    this.busy = true;
    try {
      while (this.queue.length) {
        const item = this.queue.shift();
        const waited = () => performance.now() - item.tPage;
        if (item.ageAtPage + waited() > (STALE_MS[item.type] ?? 60_000)) {
          this._metric(item, { path: "skipped", queueMs: Math.round(waited()), replyMs: null, ok: false, note: "stale while queued" });
          continue;
        }
        // Wait for a quiet moment, except for danger.
        if (PRIORITY[item.type] !== 0) {
          const start = performance.now();
          while (performance.now() - this.agent.lastBotAt < QUIET_MS && performance.now() - start < MAX_WAIT_MS) {
            await new Promise((r) => setTimeout(r, 150));
          }
        }
        const queueMs = Math.round(waited());
        const r = await this.agent.alertTurn(item.seq);
        this._metric(item, { path: r.path, queueMs, replyMs: r.replyMs, ok: r.ok, note: r.note || "" });
        await new Promise((r) => setTimeout(r, GAP_MS));
      }
    } finally {
      this.busy = false;
    }
  }

  _metric(item, m) {
    this.last = { seq: item.seq, type: item.type, channel: item.channel, age_ms: Math.round(item.ageAtPage), queue_ms: m.queueMs, reply_ms: m.replyMs, path: m.path, ok: m.ok, note: m.note };
    if (!this.report) return;
    fetch("/api/alert-metrics", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(this.last),
      keepalive: true,
    }).catch(() => {});
  }
}

// The push channel. EventSource reconnects by itself; the 1 s poll covers any gap.
export function openAlertStream(truckId, getAfter, onAlert, onState) {
  if (!("EventSource" in window)) return null;
  const es = new EventSource(`/api/stream?truck=${encodeURIComponent(truckId)}&after=${getAfter()}`);
  es.addEventListener("alert", (e) => {
    try {
      onAlert(JSON.parse(e.data));
    } catch {}
  });
  es.onopen = () => onState?.("open");
  es.onerror = () => onState?.("down");
  return es;
}
