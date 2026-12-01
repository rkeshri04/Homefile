"use strict";
const $ = (id) => document.getElementById(id);
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}
const LEVELS = ["Very low", "Low", "Moderate", "High", "Very high"];
const PERIL_ORDER = ["wildfire", "flood", "wind", "earthquake", "heat", "winter", "history"];
const PERIL_NAME = { wildfire: "Wildfire", flood: "Flood", wind: "Wind, hurricane & hail", earthquake: "Earthquake",
  heat: "Heat & drought", winter: "Winter storms", history: "Disaster history", other: "Other" };
const EXAMPLES = [
  ["Boulder foothills, CO", "4450 Fourmile Canyon Dr, Boulder, CO 80302"],
  ["Malibu canyon, CA", "6000 Paseo Canyon Dr, Malibu, CA 90265"],
  ["Meyerland, Houston", "5100 Jason St, Houston, TX 77096"],
  ["Miami Beach, FL", "1000 W 47th St, Miami Beach, FL 33140"],
  ["Columbus, OH", "1500 Bryden Rd, Columbus, OH 43205"],
];
let pinMap = null, marker = null, chosen = null, current = null;

function showError(msg) { $("error").textContent = msg || ""; $("error").hidden = !msg; }
function show(id) { for (const s of ["step-address", "step-pin"]) $(s).hidden = s !== id; }

function init() {
  for (const [label, q] of EXAMPLES) $("examples").append(h("button", { type: "button", onclick: () => { $("addr").value = q; locate(); } }, label));
  $("addr-form").addEventListener("submit", (e) => { e.preventDefault(); locate(); });
  $("back").addEventListener("click", () => { show("step-address"); $("addr").focus(); });
  $("build").addEventListener("click", build);
  $("file").addEventListener("change", checkSeal);
  const id = new URLSearchParams(location.search).get("f");
  if (id) fetch(`api/file/${encodeURIComponent(id)}`).then((r) => r.ok ? r.json() : Promise.reject())
    .then((d) => { $("step-address").hidden = true; render(d); }).catch(() => showError("That home file is no longer stored on this server."));
}

async function locate() {
  const q = $("addr").value.trim();
  if (q.length < 3) return;
  showError(""); $("find").disabled = true; $("find").textContent = "Finding…";
  try {
    const r = await fetch("api/locate", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ query: q }) });
    const j = await r.json().catch(() => null);
    if (!r.ok) throw new Error(typeof j?.detail === "string" ? j.detail : `Address lookup failed (HTTP ${r.status}).`);
    if (!j) throw new Error("Address lookup returned an invalid response. Please try again.");
    chosen = { lat: j.pin.lat, lon: j.pin.lon, address: j.best.label };
    show("step-pin");
    $("pin-msg").textContent = j.pin.snapped
      ? `We found “${j.best.label}” and moved the pin ${Math.round(j.pin.moved_m)} m from the street to what looks like the nearest roof. Check it — automatic roof-finding is often wrong in wooded or rural lots. Drag the pin onto your house; vegetation distances are measured from it.`
      : `We found “${j.best.label}”. Drag the pin onto your roof — vegetation distances are measured from this building.`;
    drawPinMap();
  } catch (e) { showError(e.message); }
  finally { $("find").disabled = false; $("find").textContent = "Find my home"; }
}

function drawPinMap() {
  if (pinMap) pinMap.remove();
  pinMap = L.map("pinmap", { zoomSnap: 0.25 }).setView([chosen.lat, chosen.lon], 19);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 20, maxNativeZoom: 19, attribution: "© OpenStreetMap contributors" }).addTo(pinMap);
  loadAerial(chosen.lat, chosen.lon);
  marker = L.marker([chosen.lat, chosen.lon], { draggable: true, keyboard: true, title: "Your house — drag to move" }).addTo(pinMap);
  marker.on("dragend", () => { const p = marker.getLatLng(); chosen.lat = +p.lat.toFixed(7); chosen.lon = +p.lng.toFixed(7); $("pin-hint").textContent = `Pin at ${chosen.lat}, ${chosen.lon}`; });
  pinMap.on("click", (e) => { marker.setLatLng(e.latlng); marker.fire("dragend"); });
  $("pin-hint").textContent = "Tip: click the map to move the pin, or drag it.";
}
async function loadAerial(lat, lon) {
  try {
    const r = await fetch(`api/aerial?lat=${lat}&lon=${lon}`);
    if (!r.ok) return;
    const [w, s, e, n] = r.headers.get("X-Bounds").split(",").map(Number);
    const url = URL.createObjectURL(await r.blob());
    L.imageOverlay(url, [[s, w], [n, e]], { attribution: `USDA NAIP ${r.headers.get("X-Image-Date")}` }).addTo(pinMap);
  } catch {}
}

async function build() {
  if (!chosen) return;
  $("build").disabled = true; showError("");
  $("step-pin").hidden = true; $("report").hidden = true;
  try {
    const r = await fetch("api/report", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(chosen) });
    if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error(typeof j.detail === "string" ? j.detail : "Could not build the report."); }
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = "", done = false, gotTerminalEvent = false;
    const handleLine = (line) => {
      if (!line.trim()) return;
      const ev = JSON.parse(line);
      if (ev.type === "file" || ev.type === "error") gotTerminalEvent = true;
      onEvent(ev);
    };
    while (!done) {
      const c = await reader.read(); done = c.done;
      buf += dec.decode(c.value || new Uint8Array(), { stream: !done });
      let i; while ((i = buf.indexOf("\n")) >= 0) { const line = buf.slice(0, i); buf = buf.slice(i + 1); handleLine(line); }
    }
    if (buf.trim()) handleLine(buf);
    if (!gotTerminalEvent) throw new Error("The report stream ended before Homefile could finish. Check Vercel Function Logs and confirm Blob storage is connected.");
  } catch (e) { $("progress").hidden = true; $("step-pin").hidden = false; showError(e.message); $("step-address").hidden = false; }
  finally { $("build").disabled = false; }
}
function onEvent(ev) {
  if (ev.type === "start") {
    $("progress").hidden = false;
    $("steps").replaceChildren(...ev.tasks.map((t) => h("li", { "data-t": t }, h("span", { class: "dot" }), h("span", {}, t), h("small", {}, "…"))));
  } else if (ev.type === "progress") {
    const li = [...$("steps").children].find((x) => x.dataset.t === ev.task);
    if (li) { li.className = ev.ok ? "done" : "fail"; li.lastChild.textContent = ev.ok ? "done" : "unavailable"; }
  } else if (ev.type === "file") {
    $("progress").hidden = true; render(ev.file);
    history.replaceState(null, "", `?f=${ev.file.id}`);
  } else if (ev.type === "error") {
    $("progress").hidden = true; $("step-address").hidden = false;
    showError(ev.message);
  }
}

const lvlClass = (l) => (l == null ? "cna" : `c${l}`);
const pct = (x) => (x == null ? "—" : `${Math.round(x * 100)}%`);

function render(d) {
  current = d;
  const p = d.place, s = d.summary;
  const wf = s.perils.find((x) => x.peril === "wildfire");
  // The yard only matters where wildfire can reach it; otherwise it stays in the wildfire section below.
  const zones = wf && wf.level >= 2 ? d.findings.find((f) => f.id === "wildfire-zones" && f.status === "ok") : null;
  const root = $("report");
  root.replaceChildren(
    h("div", { class: "r-head" },
      h("div", {},
        h("p", { class: "addrline" }, p.address || `${p.lat}, ${p.lon}`),
        h("p", { class: "meta" }, `${p.county}, ${p.state} · ZIP ${p.zip || "—"} · census tract ${p.tract} · generated ${d.generated_at.slice(0, 10)}`)),
      h("div", { id: "minimap", role: "img", "aria-label": "Map of the home's location" })),
    h("section", { class: "panel" },
      h("h2", {}, "What an insurer sees"),
      h("p", { class: "message" }, s.message),
      h("div", { class: "perils" }, s.perils.map((x) => h("div", { class: "peril" },
        h("span", {}, x.label),
        h("span", { class: "bar", role: "img", "aria-label": `${x.label}: ${x.level_label}` }, [0, 1, 2, 3, 4].map((i) => h("i", { class: i <= x.level ? `b${x.level}` : "" }))),
        h("span", { class: `lvl ${lvlClass(x.level)}` }, x.level_label))))),
    d.actions.length ? h("section", { class: "panel" },
      h("h2", {}, "What to do first"),
      h("ol", { class: "todo" }, d.actions.map((a) => h("li", {},
        h("h3", {}, a.title), h("p", {}, a.text), h("p", { class: "because" }, h("b", {}, "Why: "), a.because))))) : null,
    zones ? zonesPanel(zones) : null,
    ...groups(d),
    rightsPanel(d.rights),
    sharePanel(d));
  root.hidden = false;
  drawMini(p);
  root.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

function zonesPanel(z) {
  const m = z.metrics;
  const rows = [["0–5 ft", "zone0"], ["5–30 ft", "zone1"], ["30–100 ft", "zone2"]];
  return h("section", { class: "panel" },
    h("h2", {}, "Your defensible space, measured from the air"),
    h("div", { class: "zones" },
      h("figure", { style: "margin:0" }, h("img", { src: z.images[0].src, alt: `Aerial image of the house with rings at 5, 30 and 100 feet; vegetation within 30 feet highlighted in orange` }),
        h("figcaption", {}, z.images[0].label)),
      h("div", {},
        h("table", { class: "ztable" },
          h("thead", {}, h("tr", {}, h("th", {}, "Zone"), h("th", {}, "Green vegetation"), h("th", {}, "Dense shrubs / trees"), m.earlier_image_date ? h("th", {}, `In ${m.earlier_image_date.slice(0, 4)}`) : null)),
          h("tbody", {}, rows.map(([label, k]) => h("tr", {},
            h("td", {}, label),
            h("td", { class: "num" }, pct(m[`${k}_vegetation`]), h("div", { class: "meterline" }, h("i", { style: `width:${Math.round((m[`${k}_vegetation`] || 0) * 100)}%` }))),
            h("td", { class: "num" }, pct(m[`${k}_dense_vegetation`])),
            m.earlier_image_date ? h("td", { class: "num" }, pct(m[`${k}_vegetation_earlier`])) : null)))),
        h("p", { class: "detail", style: "color:var(--muted);font-size:14px" }, z.detail),
        h("p", { class: "detail", style: "color:var(--muted);font-size:13px" }, `Image ${m.image_date} at ${m.resolution_m} m. House outline ${m.house_outline}.`))));
}

function groups(d) {
  const by = {};
  for (const f of d.findings) (by[f.peril] ||= []).push(f);
  return PERIL_ORDER.concat(Object.keys(by).filter((k) => !PERIL_ORDER.includes(k))).filter((k) => by[k]).map((k) => {
    const sp = d.summary.perils.find((x) => x.peril === k);
    return h("section", { class: "group" },
      h("h2", {}, PERIL_NAME[k] || k, sp ? h("span", { class: `pill ${lvlClass(sp.level)}` }, sp.level_label) : null),
      h("div", { class: "cards" }, by[k].map(card)));
  });
}
function card(f) {
  const img = f.images && f.images[0] && !(current.summary.perils.find((x) => x.peril === "wildfire")?.level >= 2)
    ? h("img", { src: f.images[0].src, alt: f.images[0].label, style: "max-width:320px;width:100%;border-radius:8px" }) : null;
  const rows = Object.entries(f.metrics).filter(([k, v]) => v != null && v !== "" && typeof v !== "object" && k !== "raw_level");
  const lists = Object.entries(f.metrics).filter(([, v]) => Array.isArray(v) && v.length);
  return h("section", { class: "card" },
    h("header", {}, h("div", {}, h("h3", {}, f.title), h("div", { class: "src" }, f.source)),
      h("span", { class: `pill ${lvlClass(f.level)}` }, f.level_label)),
    h("p", {}, f.headline),
    img,
    f.detail ? h("p", { class: "detail" }, f.detail) : null,
    (rows.length || lists.length || f.provenance.length) ? h("details", {}, h("summary", {}, "Numbers and sources"),
      h("table", { class: "kv" }, h("tbody", {},
        rows.map(([k, v]) => h("tr", {}, h("td", {}, k.replaceAll("_", " ")), h("td", {}, String(v)))),
        lists.map(([k, v]) => h("tr", {}, h("td", {}, k.replaceAll("_", " ")), h("td", {}, v.map(fmtItem).join("; ")))),
        f.provenance.map((pv) => h("tr", {}, h("td", {}, "source"), h("td", {}, [pv.name, pv.scene_id, pv.datetime, pv.url].filter(Boolean).join(" — "))))))) : null);
}
function fmtItem(x) {
  if (typeof x !== "object") return String(x);
  if (x.name && x.year) return `${x.name} ${x.year}${x.acres ? ` (${x.acres.toLocaleString()} ac)` : ""}`;
  if (x.title && x.date) return `${x.title} (${x.date})`;
  if (x.year && x.claims) return `${x.year}: ${x.claims}`;
  return Object.values(x).join(" ");
}

function rightsPanel(r) {
  return h("section", { class: "panel" },
    h("h2", {}, `Your rights${r.state ? " in " + r.state : ""}`),
    h("ul", { class: "rights" }, r.items.map((x) => h("li", {}, h("strong", {}, x.title), x.text))),
    h("p", { class: "caveat", style: "color:var(--muted);font-size:13px;margin:14px 0 0" }, r.caveat + " ",
      h("a", { href: r.regulator.url, target: "_blank", rel: "noopener" }, r.regulator.name)));
}

function sharePanel(d) {
  const letter = h("textarea", { class: "letter", "aria-label": "Draft letter to your insurer" }, letterText(d));
  return h("section", { class: "panel share" },
    h("h2", {}, "Take this to your insurer or agent"),
    h("p", { style: "margin:0;color:var(--muted)" }, "Print or save this page as a PDF, or send the sealed file. Below is a draft letter asking your insurer to explain and reconsider — edit it, add your photos and receipts."),
    h("div", { class: "btns" },
      h("button", { type: "button", onclick: () => window.print() }, "Print / save PDF"),
      h("button", { type: "button", class: "ghost", onclick: () => download(d) }, "Download sealed file (.json)"),
      h("button", { type: "button", class: "ghost", onclick: (e) => copy(e.target, `${location.origin}${location.pathname}?f=${d.id}`, "Link copied") }, "Copy link"),
      h("button", { type: "button", class: "ghost", onclick: (e) => copy(e.target, letter.value, "Letter copied") }, "Copy letter")),
    h("details", { class: "noprint" }, h("summary", {}, "Draft letter to your insurer"), letter),
    h("code", {}, `sha256:${d.seal.fingerprint}`));
}
function letterText(d) {
  const p = d.place, s = d.summary;
  const top = s.perils.filter((x) => x.level >= 2).map((x) => `${x.label.toLowerCase()} (${x.level_label.toLowerCase()})`);
  const z = d.findings.find((f) => f.id === "wildfire-zones" && f.status === "ok");
  const lines = [
    `[Your name]\n[Policy number]\n[Date]\n`,
    `Re: Request for the basis of my rating / non-renewal — ${p.address || p.lat + ", " + p.lon}\n`,
    `Dear underwriting team,\n`,
    `Please tell me in writing which risk models or third-party scores you used for this property, the score assigned, the data date it relies on, and the specific factors driving it.\n`,
    `Public records for this address show the following${top.length ? `; the main exposures are ${top.join(" and ")}` : ""}:`,
    ...d.findings.filter((f) => f.status === "ok" && f.level != null && f.peril !== "history").slice(0, 7).map((f) => `  • ${f.title}: ${f.headline}`),
  ];
  if (z) lines.push(`\nSince that imagery was taken I have completed the following mitigation (photos and receipts attached):\n  • [e.g. cleared all vegetation and mulch within 5 ft of the house — date]\n  • [e.g. installed 1/8-inch metal mesh on all vents — date]\n  • [e.g. Class A roof / ember-resistant gutters — date]`);
  lines.push(`\nPlease re-evaluate my property with this information, tell me which mitigation discounts I qualify for, and explain the appeal process available to me under ${p.state || "state"} law.\n`,
    `Sincerely,\n[Your name]\n`,
    `Attached: Homefile ${d.id}, generated ${d.generated_at} (sha256:${d.seal.fingerprint.slice(0, 16)}…)`);
  return lines.join("\n");
}

function drawMini(p) {
  const m = L.map("minimap", { zoomControl: false, attributionControl: true, dragging: false, scrollWheelZoom: false }).setView([p.lat, p.lon], 15);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "© OpenStreetMap" }).addTo(m);
  L.circleMarker([p.lat, p.lon], { radius: 7, color: "#1f4e79", weight: 3, fillOpacity: .6 }).addTo(m);
}
function download(d) {
  const a = h("a", { href: URL.createObjectURL(new Blob([JSON.stringify(d)], { type: "application/json" })), download: `homefile-${d.id}.json` });
  document.body.append(a); a.click(); a.remove();
}
async function copy(btn, text, ok) {
  try { await navigator.clipboard.writeText(text); const t = btn.textContent; btn.textContent = ok; setTimeout(() => (btn.textContent = t), 1800); }
  catch { prompt("Copy:", text); }
}
async function checkSeal(ev) {
  const f = ev.target.files[0], out = $("sealresult");
  if (!f) return;
  try {
    const r = await fetch("api/check-seal", { method: "POST", headers: { "content-type": "application/json" }, body: await f.text() });
    const j = await r.json(); if (!r.ok) throw 0;
    out.className = j.valid ? "ok" : "no";
    out.textContent = j.valid ? `✓ Intact — sha256:${j.fingerprint}` : `✕ ${j.reason}${j.altered.length ? " Changed: " + j.altered.join(", ") + "." : ""}`;
  } catch { out.className = "no"; out.textContent = "✕ Not a readable Homefile."; }
  ev.target.value = "";
}
init();
