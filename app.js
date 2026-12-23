/* Stillup: renders api/v1/status.json. No dependencies, no build step. */

const state = { data: null, view: document.getElementById("view"), loading: document.getElementById("loading") };

const esc = (value) =>
  String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));

const num = (value) => Number(value || 0).toLocaleString("en-IN");
const mins = (value) => {
  const m = Math.round(Number(value) || 0);
  if (m < 1) return "under a minute";
  if (m < 60) return `${m} min`;
  const h = m / 60;
  if (h < 48) return `${h.toFixed(h < 10 ? 1 : 0)} h`;
  return `${(h / 24).toFixed(1)} d`;
};
const day = (iso) => {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
};
const clock = (iso) => {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
};

function pill(indicator) {
  const label = { none: "operational", minor: "minor", major: "major", critical: "critical" }[indicator] || indicator;
  return `<span class="pill ${esc(indicator)}">${esc(label)}</span>`;
}

/* A 14-point line of the daily time-in-incident figure. Flat when there is one point. */
function spark(history, width = 92, height = 22) {
  if (!history || history.length < 2) return "";
  const values = history.map((h) => Number(h.minutes) || 0);
  const max = Math.max(...values, 1);
  const step = width / (values.length - 1);
  const points = values.map((v, i) => `${(i * step).toFixed(1)},${(height - (v / max) * (height - 3) - 1.5).toFixed(1)}`);
  return `<svg class="spark" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" aria-hidden="true">
    <polyline points="${points.join(" ")}" fill="none" stroke="#a86b00" stroke-width="1.4" stroke-linejoin="round" stroke-linecap="round"/>
  </svg>`;
}

function overview() {
  const d = state.data;
  const services = d.services || [];
  const worst = services.filter((s) => s.indicator && s.indicator !== "none").length;
  const maxMinutes = Math.max(...services.map((s) => s.window.minutes), 1);

  const rows = services.map((s) => {
    const w = s.window;
    const width = Math.max(w.minutes > 0 ? 3 : 0, Math.round((w.minutes / maxMinutes) * 100));
    const quiet = w.incidents === 0 ? " quiet" : "";
    const label = w.incidents === 0
      ? "no incidents logged"
      : `${num(w.incidents)} incident${w.incidents === 1 ? "" : "s"} · ${mins(w.minutes)} covered`;
    return `<li><button class="row" type="button" data-slug="${esc(s.slug)}">
      <span class="row-top"><span class="name">${esc(s.name)}</span>${pill(s.indicator)}</span>
      <span class="row-sub"><span class="nums">${label}</span>${spark(s.history)}</span>
      <span class="bar${quiet}"><i style="width:${width}%"></i></span>
    </button></li>`;
  }).join("");

  const failed = (d.failed || []).length
    ? `<p class="note">${d.failed.length} service${d.failed.length === 1 ? "" : "s"} could not be read on the last run: ${d.failed.map((f) => esc(f.name)).join(", ")}. The list below is what came back.</p>`
    : "";

  return `<h1>${services.length} services, read from their own status pages</h1>
    <p class="lede">${worst === 0 ? "Every one of them says it is operational right now." : `${worst} of them ${worst === 1 ? "is" : "are"} reporting something less than operational right now.`}
    ${d.totals.with_incidents === 0 ? "None logged an incident in the last 30 days." : `${d.totals.with_incidents} logged at least one incident in the last 30 days.`}</p>
    <p class="stamp">read ${esc(clock(d.generated_at))} · window ${esc(d.window_days)} days · ordered by current status, then by time in incident</p>
    ${failed}
    <ul class="services">${rows}</ul>`;
}

function serviceView(slug) {
  const d = state.data;
  const s = (d.services || []).find((x) => x.slug === slug);
  if (!s) return `<a class="back" href="#/">&larr; all services</a><h1>Not found</h1><p class="lede">That service is not in the last snapshot.</p>`;

  const w = s.window;
  const impacts = Object.entries(w.by_impact || {}).filter(([, count]) => count > 0);
  const degraded = s.components.degraded || [];
  const comps = degraded.length
    ? `<table class="comps">${degraded.slice(0, 12).map((c) => `<tr><td>${esc(c.name)}</td><td class="st">${esc(String(c.status).replace(/_/g, " "))}</td></tr>`).join("")}</table>
       ${degraded.length > 12 ? `<p class="stamp">and ${degraded.length - 12} more</p>` : ""}`
    : `<p class="note quiet">All ${num(s.components.total)} components are reported operational.</p>`;

  const recent = (s.recent || []).length
    ? `<ul class="incidents">${s.recent.map((i) => `<li>
        ${i.url ? `<a href="${esc(i.url)}" rel="noopener" target="_blank">${esc(i.name)}</a>` : `<span class="name">${esc(i.name)}</span>`}
        <div class="inc-meta"><span>${esc(i.impact)}</span><span>${esc(day(i.started))}</span><span>${i.resolved ? `${mins(i.minutes)} long` : "still open"}</span><span>${esc(i.status)}</span></div>
      </li>`).join("")}</ul>`
    : `<p class="note quiet">No incident logged in the last ${esc(w.days)} days.</p>`;

  const truncated = w.truncated
    ? `<p class="note">This service logged more than the 50 incidents the status API returns, so the window below is a floor: it counts the incidents still inside the API's last 50, and the real figure is higher.</p>`
    : "";

  return `<a class="back" href="#/">&larr; all services</a>
    <div class="detail-head">
      <h1>${esc(s.name)}</h1>
      <p>${pill(s.indicator)} <span class="stamp" style="display:inline">${esc(s.description)}</span></p>
    </div>
    <div class="grid">
      <div class="stat"><b>${num(w.incidents)}</b><span>incidents, ${esc(w.days)} days</span></div>
      <div class="stat"><b>${mins(w.minutes)}</b><span>time covered</span></div>
      <div class="stat"><b>${num(s.components.operational)}/${num(s.components.total)}</b><span>components up</span></div>
      <div class="stat"><b>${esc(day(s.read_at))}</b><span>last read</span></div>
    </div>
    <div class="chips">${impacts.length ? impacts.map(([k, v]) => `<span class="chip">${esc(k)} <b>${num(v)}</b></span>`).join("") : `<span class="chip">no incidents</span>`}</div>
    ${truncated}
    <h2>What it says right now</h2>
    ${comps}
    <h2>The last ${esc(w.days)} days</h2>
    ${historyChart(s.history)}
    <h2>Recent incidents</h2>
    ${recent}
    <p class="stamp">read from <a href="${esc(s.homepage)}" rel="noopener" target="_blank">${esc(s.homepage.replace(/^https:\/\//, ""))}</a> on ${esc(clock(s.read_at))}</p>`;
}

function historyChart(history) {
  const points = (history || []).filter((h) => h && h.date);
  if (points.length < 2) {
    return `<p class="note quiet">History starts today: this project stores one row per day, so a trend appears from the second run onwards.</p>`;
  }
  const w = 640, h = 150, pad = 6;
  const values = points.map((p) => Number(p.minutes) || 0);
  const max = Math.max(...values, 1);
  const step = (w - pad * 2) / (values.length - 1);
  const coords = values.map((v, i) => [pad + i * step, h - pad - (v / max) * (h - pad * 2)]);
  const line = coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const area = `${pad},${h - pad} ${line} ${(pad + (values.length - 1) * step).toFixed(1)},${h - pad}`;
  return `<div class="chart-box">
    <p class="chart-cap">minutes covered by an incident, per daily run</p>
    <svg viewBox="0 0 ${w} ${h}" width="100%" height="150" role="img" aria-label="Time in incident per daily run, ${points.length} runs, highest ${mins(max)}">
      <polygon points="${area}" fill="#a86b00" opacity="0.10"/>
      <polyline points="${line}" fill="none" stroke="#a86b00" stroke-width="2" stroke-linejoin="round"/>
    </svg>
    <p class="chart-cap">${esc(points[0].date)} to ${esc(points[points.length - 1].date)} · highest ${mins(max)}</p>
  </div>`;
}

function method() {
  const d = state.data;
  return `<a class="back" href="#/">&larr; all services</a>
    <h1>What these numbers are</h1>
    <div class="method">
    <p>Every service on this page runs a public status page. A scheduled job reads ten of them once a day from their own JSON API, keeps what it read, and commits it, so this page is static and there is no server to wake up.</p>
    <ul>
      <li><b>Time covered</b> is not an uptime percentage, and these pages do not publish one. It is the time inside the last ${esc(d.window_days)} days that was covered by at least one incident the service logged. Overlapping incidents are merged, so two incidents running at once count once.</li>
      <li><b>Incidents</b> counts the incident records the service created inside the window. A service that keeps one long incident open for a month scores one incident and a lot of time covered.</li>
      <li><b>Components up</b> counts the leaves of the service's component list, so group headings are not counted twice. Maintenance windows are listed as a degraded component while they run.</li>
      <li><b>The 50-incident cap</b>: the API returns at most 50 incidents. Where a service logged more than that inside the window, the service page says the window is a floor rather than a total.</li>
      <li><b>Impact</b> is the service's own label: critical, major, minor or none. It is not a measure of how many people were affected.</li>
      <li><b>What is missing</b>: these are self-reported pages, so a service that does not log an incident looks perfect. A partial outage that only affects one region, a slow API with no incident opened, and anything the vendor chose not to publish do not appear here at all.</li>
    </ul>
    <p>The snapshot in this build was generated at ${esc(clock(d.generated_at))} from ${esc(d.source)}.</p>
    </div>`;
}

function paint() {
  const hash = location.hash.replace(/^#/, "") || "/";
  const d = state.data;
  if (hash === "/method") {
    document.title = "What these numbers are · Stillup";
    state.view.innerHTML = method();
  } else if (hash.startsWith("/s/")) {
    const slug = hash.slice(3);
    const s = (d.services || []).find((x) => x.slug === slug);
    document.title = `${s ? s.name : "Not found"} · Stillup`;
    state.view.innerHTML = serviceView(slug);
  } else {
    document.title = "Stillup · status pages, read once a day";
    state.view.innerHTML = overview();
  }
  state.view.querySelectorAll("[data-slug]").forEach((button) => {
    button.addEventListener("click", () => {
      location.hash = `#/s/${button.dataset.slug}`;
    });
  });
  window.scrollTo(0, 0);
}

function render() {
  paint();
  state.view.insertAdjacentHTML("beforeend", nav());
}

function nav() {
  return `<p class="stamp" style="margin-top:18px"><a href="#/">services</a> · <a href="#/method">what these numbers are</a></p>`;
}

async function boot() {
  try {
    const response = await fetch("api/v1/status.json", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    state.data = await response.json();
  } catch (error) {
    state.loading.textContent = `Could not read the snapshot (${error.message}). Reload to try again.`;
    return;
  }
  state.loading.hidden = true;
  state.view.hidden = false;
  window.addEventListener("hashchange", render);
  render();
}

boot();
