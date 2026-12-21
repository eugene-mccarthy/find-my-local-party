// Find my local party. One map, three views: local parties, Green councillors and a party's page.
// Every party has a stable address, #/party/<slug>, built from its name as the party's finder gives it
// (lower case, "&" as "and", anything else not a letter or digit as a hyphen).

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const pct = (x) => `${Math.round(x * 100)}%`;
const short = (name) => name.replace(/ Green Party$/, "").replace(/ Greens$/, "");

const EW = [[-6.45, 49.85], [1.85, 55.85]];
// One colour for each regional party, soft enough to read the streets through.
const PALETTE = ["#1B9E77", "#D95F02", "#7570B3", "#E7298A", "#66A61E", "#E6AB02", "#1F78B4", "#A6761D", "#B15928", "#6A3D9A"];

const S = {
  parties: [], bySlug: new Map(), byName: new Map(), regions: [], regionBySlug: new Map(), places: null,
  cllrs: null, wardById: new Map(), wardsByParty: new Map(), repsByParty: new Map(), repsByRegion: new Map(),
  geo: null, map: null, mapReady: null, mode: "parties", selected: null, hovered: null, selWard: null, hoverWard: null,
  index: [], match: null,
};

// ---------- Data ----------
const load = (f) => fetch(`data/${f}`).then((r) => { if (!r.ok) throw new Error(f); return r.json(); });

async function init() {
  const [parties, regions, places] = await Promise.all([load("parties.json"), load("regions.json"), load("places.json")]);
  S.parties = parties; S.regions = regions; S.places = places;
  regions.forEach((r, i) => { r.colour = PALETTE[i % PALETTE.length]; S.regionBySlug.set(r.slug, r); });
  for (const p of parties) {
    S.bySlug.set(p.slug, p); S.byName.set(p.name.toLowerCase(), p);
    p.regionInfo = regions.find((r) => r.name === p.region) || null;
  }
  buildIndex();
  drawKey();
  window.addEventListener("hashchange", route);
  route();
  setupMap();
  loadCouncillors();
}

function loadCouncillors() {
  if (S.cllrsP) return S.cllrsP;
  S.cllrsP = load("councillors.json").then((c) => {
    S.cllrs = c;
    for (const w of c.wards) {
      S.wardById.set(w.id, w);
      if (!S.wardsByParty.has(w.party)) S.wardsByParty.set(w.party, []);
      S.wardsByParty.get(w.party).push(w);
    }
    for (const r of c.reps) {
      if (r.party) { if (!S.repsByParty.has(r.party)) S.repsByParty.set(r.party, []); S.repsByParty.get(r.party).push(r); }
      if (r.region) { if (!S.repsByRegion.has(r.region)) S.repsByRegion.set(r.region, []); S.repsByRegion.get(r.region).push(r); }
    }
    const b = new Date(c.built);
    $("#built").textContent = `Councillors last gathered ${b.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" })}.`;
    route(true);
    return c;
  }).catch(() => { S.cllrs = { wards: [], reps: [], count: 0 }; });
  return S.cllrsP;
}

// ---------- Routing ----------
function route(soft) {
  const h = decodeURIComponent(location.hash.replace(/^#\/?/, ""));
  const [page, arg] = [h.split("/")[0], h.split("/").slice(1).join("/")];
  const show = (id) => $$(".view").forEach((v) => (v.hidden = v.id !== id));
  $$(".header-links a").forEach((a) => a.removeAttribute("aria-current"));
  if (page === "party" && S.bySlug.has(arg)) {
    show("view-party");
    $('[data-nav="home"]').setAttribute("aria-current", "page");
    if (soft !== true || S.pageSlug !== arg) renderParty(S.bySlug.get(arg), soft === true);
    else renderPartyCouncillors(S.bySlug.get(arg));
    S.pageSlug = arg;
    return;
  }
  const fromPage = S.pageSlug;
  S.pageSlug = null;
  if (page === "parties") {
    show("view-parties");
    $('[data-nav="parties"]').setAttribute("aria-current", "page");
    renderAZ();
    document.title = "Every Green local party A to Z: Find my local party";
    if (arg) document.getElementById(`r-${arg}`)?.scrollIntoView(); else window.scrollTo(0, 0);
    return;
  }
  const wasHidden = $("#view-map").hidden;
  show("view-map");
  placeMap($("#map-slot"));
  if (wasHidden && soft !== true) window.scrollTo(0, 0);
  if (fromPage && S.map) {
    // Back from a party page: keep that party chosen on the local parties map.
    if (page !== "councillors") { S.selected = fromPage; paintSelected(); fitTo(S.bySlug.get(fromPage).bbox); }
    else S.map.fitBounds(EW, { padding: 10, duration: 0 });
    paintOwnWards(null);
  }
  const mode = page === "councillors" ? "councillors" : "parties";
  $(`[data-nav="${mode === "councillors" ? "councillors" : "home"}"]`).setAttribute("aria-current", "page");
  setMode(mode);
  if (mode === "councillors" && arg && S.cllrs) selectWard(arg, true);
  else if (mode === "parties" && soft !== true && !S.selected) homePanel();
  document.title = mode === "councillors" ? "Green councillors map: Find my local party" : "Find my local party: Green Party local parties in England and Wales";
  if (page === "party") { $("#panel").innerHTML = `<p class="empty">We couldn't find that local party. Try the search box or the <a href="#/parties">A to Z</a>.</p>`; }
}

// ---------- Map ----------
function placeMap(slot) {
  const m = $("#map");
  if (m.parentElement !== slot) slot.appendChild(m);
  if (S.map) requestAnimationFrame(() => S.map.resize());
}

function regionColourExpr() {
  const e = ["match", ["get", "region"]];
  for (const r of S.regions) e.push(r.slug, r.colour);
  e.push("#9AA5A0");
  return e;
}

function setupMap() {
  if (!window.maplibregl) {
    $("#map").innerHTML = `<p class="map-loading">The map didn't load. Search still works.</p>`;
    return;
  }
  placeMap($("#map").parentElement.id === "map-home" ? (S.pageSlug ? $("#party-map") : $("#map-slot")) : $("#map").parentElement);
  const map = new maplibregl.Map({
    container: "map", style: "https://tiles.openfreemap.org/styles/positron", bounds: EW, fitBoundsOptions: { padding: 10 },
    maxBounds: [[-12, 48.5], [6, 57.5]], attributionControl: { compact: true }, dragRotate: false, pitchWithRotate: false,
  });
  map.touchZoomRotate.disableRotation();
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
  S.map = map;
  S.mapReady = new Promise((ok) => map.on("load", ok)).then(async () => {
    const [parties, regions] = await Promise.all([load("parties.geojson"), load("regions.geojson")]);
    S.geo = parties;
    for (const f of parties.features) f.bbox = f.bbox || bboxOf(f.geometry);
    // The streets and places stay readable over the fills: fills go under the basemap's labels.
    const firstLabel = map.getStyle().layers.find((l) => l.type === "symbol")?.id;
    map.addSource("parties", { type: "geojson", data: parties, promoteId: "slug" });
    map.addSource("regions", { type: "geojson", data: regions });
    map.addSource("party-points", { type: "geojson", data: { type: "FeatureCollection", features: S.parties.map((p) => ({ type: "Feature", properties: { slug: p.slug, label: short(p.name) }, geometry: { type: "Point", coordinates: p.centre } })) } });
    map.addLayer({ id: "party-fill", type: "fill", source: "parties", paint: {
      "fill-color": regionColourExpr(),
      "fill-opacity": ["case", ["boolean", ["feature-state", "sel"], false], 0.5, ["boolean", ["feature-state", "hover"], false], 0.34, ["boolean", ["feature-state", "dim"], false], 0.05, 0.2],
    } }, firstLabel);
    map.addLayer({ id: "party-line", type: "line", source: "parties", paint: {
      "line-color": "#00643B", "line-opacity": 0.7, "line-width": ["interpolate", ["linear"], ["zoom"], 5, 0.4, 9, 1, 12, 1.6],
    } }, firstLabel);
    map.addLayer({ id: "region-line", type: "line", source: "regions", layout: { "line-join": "round" }, paint: {
      "line-color": "#003A20", "line-width": ["interpolate", ["linear"], ["zoom"], 5, 1.6, 9, 3, 12, 4.5],
    } }, firstLabel);
    map.addLayer({ id: "party-sel", type: "line", source: "parties", filter: ["==", ["get", "slug"], ""], layout: { "line-join": "round" }, paint: {
      "line-color": "#231F20", "line-width": ["interpolate", ["linear"], ["zoom"], 5, 2, 10, 3.5],
    } });
    map.addLayer({ id: "party-label", type: "symbol", source: "party-points", minzoom: 7.2, layout: {
      "text-field": ["get", "label"], "text-font": ["Noto Sans Bold"], "text-size": ["interpolate", ["linear"], ["zoom"], 7, 11, 11, 14],
      "text-max-width": 8, "text-padding": 4,
    }, paint: { "text-color": "#003A20", "text-halo-color": "rgba(255,255,255,0.92)", "text-halo-width": 1.6 } });
    hookPartyEvents(map);
    await loadCouncillors();
    const wards = await load("wards.geojson").catch(() => ({ type: "FeatureCollection", features: [] }));
    map.addSource("wards", { type: "geojson", data: wards, promoteId: "id" });
    map.addLayer({ id: "ward-fill", type: "fill", source: "wards", layout: { visibility: "none" }, paint: {
      "fill-color": "#00A85A",
      "fill-opacity": ["case", ["boolean", ["feature-state", "sel"], false], 0.95, ["boolean", ["feature-state", "hover"], false], 0.9, ["boolean", ["feature-state", "other"], false], 0.22, 0.75],
    } }, "party-label");
    map.addLayer({ id: "ward-line", type: "line", source: "wards", layout: { visibility: "none" }, paint: {
      "line-color": ["case", ["boolean", ["feature-state", "sel"], false], "#231F20", "#003A20"],
      "line-width": ["case", ["boolean", ["feature-state", "sel"], false], 3, 0.8],
    } }, "party-label");
    hookWardEvents(map);
    applyMode();
    if (S.pageSlug) focusParty(S.bySlug.get(S.pageSlug), false);
    else if (S.selected) { paintSelected(); }
  });
}

function bboxOf(g) {
  let x0 = 180, y0 = 90, x1 = -180, y1 = -90;
  const walk = (c) => { if (typeof c[0] === "number") { x0 = Math.min(x0, c[0]); x1 = Math.max(x1, c[0]); y0 = Math.min(y0, c[1]); y1 = Math.max(y1, c[1]); } else c.forEach(walk); };
  walk(g.coordinates);
  return [x0, y0, x1, y1];
}

const hoverPopup = () => S.popup || (S.popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10, maxWidth: "260px" }));

function hookPartyEvents(map) {
  map.on("mousemove", "party-fill", (e) => {
    if (S.mode !== "parties" && !S.pageSlug) return;
    const f = e.features[0]; if (!f) return;
    setHover(f.properties.slug);
    map.getCanvas().style.cursor = "pointer";
    const p = S.bySlug.get(f.properties.slug);
    if (p) hoverPopup().setLngLat(e.lngLat).setHTML(`<strong>${esc(p.name)}</strong><span class="small">${esc(regionLabel(p))}</span>`).addTo(map);
  });
  map.on("mouseleave", "party-fill", () => { setHover(null); map.getCanvas().style.cursor = ""; S.popup?.remove(); });
  map.on("click", "party-fill", (e) => {
    if (S.mode !== "parties" || S.pageSlug) return;
    const f = e.features[0]; if (!f) return;
    selectParty(f.properties.slug, { fly: false });
  });
}

function hookWardEvents(map) {
  map.on("mousemove", "ward-fill", (e) => {
    const f = e.features[0]; if (!f) return;
    if (S.hoverWard !== f.id) {
      if (S.hoverWard != null) map.setFeatureState({ source: "wards", id: S.hoverWard }, { hover: false });
      S.hoverWard = f.id; map.setFeatureState({ source: "wards", id: f.id }, { hover: true });
    }
    map.getCanvas().style.cursor = "pointer";
    const w = S.wardById.get(f.id);
    if (w) hoverPopup().setLngLat(e.lngLat).setHTML(`<strong>${esc(w.name)}</strong><span class="small">${esc(w.council)}. ${w.councillors.length} Green councillor${w.councillors.length === 1 ? "" : "s"}</span>`).addTo(map);
  });
  map.on("mouseleave", "ward-fill", () => {
    if (S.hoverWard != null) map.setFeatureState({ source: "wards", id: S.hoverWard }, { hover: false });
    S.hoverWard = null; map.getCanvas().style.cursor = ""; S.popup?.remove();
  });
  map.on("click", "ward-fill", (e) => {
    const f = e.features[0]; if (!f) return;
    if (S.pageSlug) { document.getElementById(`ward-${f.id}`)?.scrollIntoView({ behavior: "smooth", block: "center" }); return; }
    location.hash = `#/councillors/${f.id}`;
  });
}

function setHover(slug) {
  const map = S.map; if (!map?.getSource("parties")) return;
  if (S.hovered === slug) return;
  if (S.hovered) map.setFeatureState({ source: "parties", id: S.hovered }, { hover: false });
  S.hovered = slug;
  if (slug) map.setFeatureState({ source: "parties", id: slug }, { hover: true });
}

// On a party's page its own wards are bright and its neighbours' wards pale.
function paintOwnWards(slug) {
  const map = S.map; if (!map?.getSource("wards") || !S.cllrs) return;
  for (const w of S.cllrs.wards) map.setFeatureState({ source: "wards", id: w.id }, { other: !!slug && w.party !== slug });
}

function paintSelected() {
  const map = S.map; if (!map?.getLayer("party-sel")) return;
  for (const p of S.parties) map.setFeatureState({ source: "parties", id: p.slug }, { sel: p.slug === S.selected });
  map.setFilter("party-sel", ["==", ["get", "slug"], S.selected || ""]);
}

function fitTo(bbox, pad = 40) {
  if (!S.map || !bbox) return;
  S.map.fitBounds([[bbox[0], bbox[1]], [bbox[2], bbox[3]]], { padding: pad, maxZoom: 12.5, duration: matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 700 });
}

function unionBox(boxes) {
  return boxes.reduce((a, b) => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])]);
}

// ---------- Modes: local parties or Green councillors ----------
function setMode(mode) {
  S.mode = mode;
  $$(".map-style button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.layer === mode)));
  $("#key").hidden = mode !== "parties";
  applyMode();
  if (mode === "councillors" && !S.selWard) councillorPanel();
  if (mode === "parties") { $("#map-count").textContent = `${S.parties.length} local parties in ${S.regions.length} regional and national parties`; if (S.selected) partyPanel(S.bySlug.get(S.selected)); }
}

function applyMode() {
  const map = S.map; if (!map?.getLayer("ward-fill")) return;
  const showWards = S.mode === "councillors" || !!S.pageSlug;
  map.setLayoutProperty("ward-fill", "visibility", showWards ? "visible" : "none");
  map.setLayoutProperty("ward-line", "visibility", showWards ? "visible" : "none");
  map.setPaintProperty("party-fill", "fill-opacity", S.mode === "councillors" && !S.pageSlug
    ? 0.07
    : ["case", ["boolean", ["feature-state", "sel"], false], S.pageSlug ? 0.28 : 0.5, ["boolean", ["feature-state", "hover"], false], 0.34, 0.2]);
  if (S.pageSlug) { S.selected = S.pageSlug; paintSelected(); }
  else if (S.mode === "councillors") { S.selected = null; paintSelected(); }
}

$$(".map-style button").forEach((b) => b.addEventListener("click", () => {
  location.hash = b.dataset.layer === "councillors" ? "#/councillors" : "#/";
}));

// ---------- Panels ----------
function regionLabel(p) {
  if (!p.regionInfo) return p.region || "";
  return p.regionInfo.national ? `National party: ${p.regionInfo.name}` : `Regional party: ${p.regionInfo.name}`;
}
function regionTag(p) {
  const r = p.regionInfo;
  if (!r) return esc(p.region || "Not known");
  const name = r.website ? `<a href="${esc(r.website)}" rel="noopener">${esc(r.name)}</a>` : esc(r.name);
  return `<span class="region-tag"><span class="sw" style="--c:${r.colour}"></span>${name}${r.national ? " (national party)" : ""}</span>`;
}

function homePanel() {
  const n = S.parties.length;
  $("#panel").innerHTML = `
    <h2>Find your local Green Party</h2>
    <p class="lede">Every part of England and Wales has a Green Party local party. Find yours to get involved, volunteer or stand for election.</p>
    <ol class="panel-steps">
      <li>Type your postcode in the search box at the top.</li>
      <li>Or search for a ward, constituency, council or local party.</li>
      <li>Or select an area on the map.</li>
    </ol>
    <p class="sub">${n} local parties, each part of a regional party, or of the Wales Green Party in Wales. Thick lines on the map mark where one regional party ends and the next begins.</p>
    <div class="actions"><a class="btn line" href="#/councillors">Green councillors map</a><a class="btn line" href="#/parties">Every party A to Z</a></div>`;
}

const LINK_LABELS = { website: "Website", email: "Email", facebook: "Facebook", x: "X", instagram: "Instagram", bluesky: "Bluesky" };
function linkList(links) {
  const items = Object.entries(LINK_LABELS).filter(([k]) => links?.[k]).map(([k, label]) => {
    const href = k === "email" ? `mailto:${links[k]}` : links[k];
    return `<li><a href="${esc(href)}" rel="noopener"${k === "email" ? ` title="${esc(links[k])}"` : ""}>${label}</a></li>`;
  });
  return items.length ? `<ul class="links">${items.join("")}</ul>` : "";
}

function partyPanel(p) {
  if (!p) return homePanel();
  const m = S.match && S.match.slug === p.slug ? S.match : null;
  const councils = p.councils.filter((c) => c[2] >= 0.5).map((c) => c[1]);
  const nC = S.wardsByParty.get(p.slug)?.reduce((a, w) => a + w.councillors.length, 0) || 0;
  $("#panel").innerHTML = `
    ${m ? `<p class="sub" style="margin-top:0">${m.note}</p>` : ""}
    <h2>${esc(p.name)}</h2>
    <p class="sub">${regionTag(p)}</p>
    ${linkList(p.links) || `<p class="empty">The party's finder has no website or social links for this party.</p>`}
    <dl class="facts">
      ${councils.length ? `<dt>Councils</dt><dd>${esc(councils.join(", "))}</dd>` : ""}
      <dt>Constituencies</dt><dd>${esc(p.seats.filter((s) => s[2] >= 0.1).map((s) => s[1]).join(", ") || "None")}</dd>
      <dt>Green councillors</dt><dd>${S.cllrs ? nC : "Loading"}</dd>
    </dl>
    ${m?.others?.length ? `<div class="also">Also covering part of ${esc(m.place)}:<ul>${m.others.map(([s, sh]) => `<li><a href="#/party/${s}">${esc(S.bySlug.get(s)?.name)}</a> (${pct(sh)})</li>`).join("")}</ul></div>` : ""}
    <div class="actions" style="margin-top:18px"><a class="btn" href="#/party/${p.slug}">Open the party page</a></div>`;
}

function selectParty(slug, { fly = true } = {}) {
  S.selected = slug;
  const p = S.bySlug.get(slug);
  paintSelected();
  partyPanel(p);
  if (fly && p) fitTo(p.bbox);
}

function councillorPanel() {
  const c = S.cllrs;
  const reps = c?.reps || [];
  const mps = reps.filter((r) => r.role === "MP");
  $("#panel").innerHTML = c ? `
    <h2>Green councillors</h2>
    <p class="lede"><span class="big-number">${c.count.toLocaleString("en-GB")}</span><br>Green councillors in ${c.wards.length.toLocaleString("en-GB")} wards and divisions</p>
    <p class="sub">Select a green ward on the map to see its councillors and how to contact them. Pale areas show the local party boundaries underneath.</p>
    ${mps.length ? `<h3>Green MPs</h3><ul class="reps">${mps.map((r) => `<li><strong>${esc(r.name)}</strong><br><span class="small">${esc(r.area)}${r.party ? `, <a href="#/party/${r.party}">${esc(S.bySlug.get(r.party)?.name)}</a>` : ""}</span></li>`).join("")}</ul>` : ""}
    <p class="small" style="margin-top:16px">From election results gathered by Democracy Club and from council websites. Someone who has stood down or changed party since may still show.</p>`
    : `<p class="empty">Loading councillors.</p>`;
  $("#map-count").textContent = c ? `${c.count.toLocaleString("en-GB")} Green councillors` : "";
}

function cllrItem(c) {
  const bits = [];
  if (c.email) bits.push(`<a href="mailto:${esc(c.email)}">${esc(c.email)}</a>`);
  if (c.phone) bits.push(`<a href="tel:${esc(c.phone.replace(/[^\d+]/g, ""))}">${esc(c.phone)}</a>`);
  if (c.url) bits.push(`<a href="${esc(c.url)}" rel="noopener">Council profile</a>`);
  if (!c.email && !c.phone && c.dc) bits.push(`<a href="${esc(c.dc)}" rel="noopener">Election record</a>`);
  return `<li><strong>${esc(c.name)}</strong>${c.elected ? ` <span class="small">elected ${esc(new Date(c.elected).getFullYear())}</span>` : ""}
    ${bits.length ? `<div class="cllr-links">${bits.join("")}</div>` : ""}</li>`;
}

function selectWard(id, fly) {
  const w = S.wardById.get(id);
  const map = S.map;
  if (map?.getSource("wards")) {
    if (S.selWard != null) map.setFeatureState({ source: "wards", id: S.selWard }, { sel: false });
    if (w) map.setFeatureState({ source: "wards", id }, { sel: true });
  }
  S.selWard = w ? id : null;
  if (!w) return councillorPanel();
  const p = S.bySlug.get(w.party);
  $("#panel").innerHTML = `
    <p class="sub" style="margin-top:0"><a href="#/councillors">All Green councillors</a></p>
    <h2>${esc(w.name)}</h2>
    <p class="sub">${esc(w.council)}</p>
    <ul class="cllrs">${w.councillors.map(cllrItem).join("")}</ul>
    ${p ? `<p class="also">Local party: <a href="#/party/${p.slug}">${esc(p.name)}</a></p>` : ""}`;
  if (fly && w.centre && map) map.easeTo({ center: w.centre, zoom: Math.max(map.getZoom(), 11.5), duration: 700 });
}

// ---------- Key ----------
function drawKey() {
  $("#key").innerHTML = S.regions.map((r) => `<li><button type="button" data-region="${r.slug}" aria-pressed="false">
    <span class="sw" style="--c:${r.colour}"></span>${esc(short(r.name))}${r.national ? ` <span class="tag">national party</span>` : ""}</button></li>`).join("");
  $("#key").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    const on = b.getAttribute("aria-pressed") !== "true";
    $$("#key button").forEach((x) => x.setAttribute("aria-pressed", "false"));
    b.setAttribute("aria-pressed", String(on));
    const map = S.map; if (!map?.getSource("parties")) return;
    for (const f of S.geo.features) map.setFeatureState({ source: "parties", id: f.properties.slug }, { dim: on && f.properties.region !== b.dataset.region });
    map.setPaintProperty("party-fill", "fill-opacity", ["case", ["boolean", ["feature-state", "sel"], false], 0.5, ["boolean", ["feature-state", "dim"], false], 0.04, ["boolean", ["feature-state", "hover"], false], 0.34, 0.2]);
    if (on) {
      const boxes = S.parties.filter((p) => p.regionInfo?.slug === b.dataset.region).map((p) => p.bbox);
      if (boxes.length) fitTo(unionBox(boxes), 20);
    } else S.map.fitBounds(EW, { padding: 10 });
  });
}

// ---------- Party page ----------
function renderParty(p, keepScroll) {
  const r = p.regionInfo;
  const m = S.match && S.match.slug === p.slug ? S.match : null;
  document.title = `${p.name}: Find my local party`;
  const seats = p.seats.filter((s) => s[3] >= 0.01 || s[2] >= 0.05);
  const councils = p.councils;
  const regionLine = r ? (r.national
    ? `Part of the ${r.website ? `<a href="${esc(r.website)}" rel="noopener">${esc(r.name)}</a>` : esc(r.name)}, the national party for Wales`
    : `Part of the ${r.website ? `<a href="${esc(r.website)}" rel="noopener">${esc(r.name)}</a>` : esc(r.name)}`) : "";
  $("#view-party").innerHTML = `
    <section class="party-hero">
      <div class="wrap">
        <a class="back" href="#/">Back to the map</a>
        <h1>${esc(p.name)}</h1>
        ${regionLine ? `<p>${regionLine}</p>` : ""}
        ${linkList(p.links)}
      </div>
    </section>
    <main class="wrap party-body">
      ${m ? `<p class="box" style="margin:0 0 28px;padding:16px 20px">${m.note}${m.others?.length ? ` Also covering part of it: ${m.others.map(([s, sh]) => `<a href="#/party/${s}">${esc(S.bySlug.get(s)?.name)}</a> (${pct(sh)})`).join(", ")}.` : ""}</p>` : ""}
      <div id="party-map" class="map-slot small" aria-label="Map of the party's area"></div>
      <div class="party-grid" style="margin-top:40px">
        <div>
          <section id="party-cllrs"></section>
          <section>
            <h2>Constituencies</h2>
            <p class="intro">Westminster constituencies with any part in this party's area, and how much of each is in it, by population.</p>
            ${seats.length ? `<div class="table-wrap"><table class="plain"><thead><tr><th scope="col">Constituency</th><th scope="col" class="num">Share in this party</th></tr></thead>
              <tbody>${seats.map((s) => `<tr><th scope="row">${esc(s[1])}</th><td class="num"><span class="share"><span class="bar"><i style="width:${Math.round(s[2] * 100)}%"></i></span>${pct(s[2])}</span></td></tr>`).join("")}</tbody></table></div>` : `<p class="empty">None found.</p>`}
          </section>
          <section>
            <h2>Councils</h2>
            <p class="intro">Councils with any part in this party's area. County councils are listed as well as district councils.</p>
            ${councils.length ? `<div class="table-wrap"><table class="plain"><thead><tr><th scope="col">Council</th><th scope="col" class="num">Share in this party</th></tr></thead>
              <tbody>${councils.map((c) => `<tr><th scope="row">${esc(c[1])}</th><td class="num"><span class="share"><span class="bar"><i style="width:${Math.round(c[2] * 100)}%"></i></span>${pct(c[2])}</span></td></tr>`).join("")}</tbody></table></div>` : `<p class="empty">None found.</p>`}
          </section>
        </div>
        <aside>
          <section class="box">
            <h2>Committee</h2>
            ${p.committee.length ? `<dl class="committee">${p.committee.map((c) => `<dt>${esc(c.role)}</dt><dd>${esc(c.name)}${c.email ? `<a href="mailto:${esc(c.email)}">${esc(c.email)}</a>` : ""}</dd>`).join("")}</dl>
              <p class="source">As the party publishes it${p.committee_source ? ` on <a href="${esc(p.committee_source)}" rel="noopener">its website</a>` : ""}${p.committee_as_of ? ` (${esc(p.committee_as_of.replace(/^page /, ""))})` : ""}.</p>`
              : `<p class="empty" style="margin:8px 0 0">This party doesn't publish its committee on its own website. Contact it through ${p.links.website ? "its website" : p.links.email ? "its email address" : "its regional party"}.</p>`}
          </section>
          <section class="box" style="margin-top:24px">
            <h2>${r?.national ? "National party" : "Regional party"}</h2>
            ${r ? `<p style="margin:8px 0 0">${regionTag(p)}</p>
              <p class="small" style="margin:10px 0 0">${S.parties.filter((x) => x.regionInfo === r).length} local parties. <a href="#/parties/${r.slug}">See them all</a>.</p>` : `<p class="empty">Not known.</p>`}
            ${p.code ? `<p class="small" style="margin:10px 0 0">Party code ${esc(p.code)}</p>` : ""}
          </section>
        </aside>
      </div>
    </main>`;
  renderPartyCouncillors(p);
  placeMap($("#party-map"));
  if (!keepScroll) window.scrollTo(0, 0);
  focusParty(p, true);
}

function renderPartyCouncillors(p) {
  const el = $("#party-cllrs"); if (!el) return;
  if (!S.cllrs) { el.innerHTML = `<h2>Green councillors</h2><p class="empty">Loading.</p>`; return; }
  const wards = (S.wardsByParty.get(p.slug) || []).slice().sort((a, b) => a.council.localeCompare(b.council) || a.name.localeCompare(b.name));
  const n = wards.reduce((a, w) => a + w.councillors.length, 0);
  const reps = [...(S.repsByParty.get(p.slug) || []), ...(p.regionInfo ? S.repsByRegion.get(p.regionInfo.slug) || [] : [])]
    .filter((r) => r.role !== "Mayor" || r.party === p.slug);
  let html = `<h2>Green councillors</h2>`;
  if (!n) html += `<p class="empty">No Green councillors in this party's area that we know of.</p>`;
  else {
    html += `<p class="intro">${n} Green councillor${n === 1 ? "" : "s"} in ${wards.length} ward${wards.length === 1 ? "" : "s"} and division${wards.length === 1 ? "" : "s"}, shown in green on the map. From election results gathered by Democracy Club, with contact details from council websites. Someone who has stood down or changed party since may still show.</p>`;
    let council = null;
    for (const w of wards) {
      if (w.council !== council) { html += `<h3>${esc(w.council)}</h3>`; council = w.council; }
      html += `<div class="ward-block" id="ward-${esc(w.id)}"><h3>${esc(w.name)}</h3><ul class="cllrs">${w.councillors.map(cllrItem).join("")}</ul></div>`;
    }
  }
  if (reps.length) {
    html += `<h2 style="margin-top:40px">Other Green representatives</h2><ul class="reps">${reps.map((r) => `<li><strong>${esc(r.name)}</strong><br><span class="small">${esc(r.role)}${r.area ? ` for ${esc(r.area)}` : ""}, elected ${new Date(r.elected).getFullYear()}</span></li>`).join("")}</ul>`;
  }
  el.innerHTML = html;
}

async function focusParty(p, wait) {
  if (!S.map) return;
  if (wait) await S.mapReady;
  if (S.pageSlug !== p.slug) return;
  S.selected = p.slug;
  applyMode();
  paintSelected();
  paintOwnWards(p.slug);
  S.map.resize();
  fitTo(p.bbox, 30);
}

// ---------- A to Z ----------
function renderAZ() {
  if ($("#view-parties").dataset.done) return;
  $("#view-parties").dataset.done = "1";
  const html = S.regions.map((r) => {
    const ps = S.parties.filter((p) => p.regionInfo === r).sort((a, b) => a.name.localeCompare(b.name));
    return `<section class="az-region" id="r-${r.slug}"><h2><span class="sw" style="--c:${r.colour}"></span>${esc(r.name)}${r.national ? ` <span class="tag">national party</span>` : ""}</h2>
      <ul>${ps.map((p) => `<li><a href="#/party/${p.slug}">${esc(p.name)}</a></li>`).join("")}</ul></section>`;
  }).join("");
  const loose = S.parties.filter((p) => !p.regionInfo);
  $("#view-parties").innerHTML = `<main class="wrap az-body">
    <h1>Every local party</h1>
    <p>All ${S.parties.length} Green Party local parties in England and Wales, under their regional party. In Wales they belong to the Wales Green Party, a national party.</p>
    <div class="az-grid">${html}${loose.length ? `<section class="az-region"><h2>Regional party not known</h2><ul>${loose.map((p) => `<li><a href="#/party/${p.slug}">${esc(p.name)}</a></li>`).join("")}</ul></section>` : ""}</div></main>`;
}

// ---------- Search ----------
const POSTCODE = /^[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}$/i;
const OUTCODE = /^[A-Z]{1,2}\d[A-Z\d]?$/i;

function buildIndex() {
  const idx = [];
  for (const p of S.parties) idx.push({ kind: "Local party", name: p.name, slug: p.slug });
  for (const [code, name, ps] of S.places.seats) idx.push({ kind: "Constituency", name, ps, code });
  for (const [code, name, ps] of S.places.councils) idx.push({ kind: "Council", name, ps, code });
  for (const [code, name, council, ps] of S.places.wards) idx.push({ kind: "Ward", name, sub: council, ps, code });
  for (const it of idx) it.low = it.name.toLowerCase();
  S.index = idx;
}
const ORDER = { "Local party": 0, Council: 1, Constituency: 2, Ward: 3 };
function matchIndex(q) {
  const ql = q.toLowerCase().trim();
  const word = new RegExp(`\\b${ql.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`, "i");
  const rank = (it) => (it.low === ql ? 0 : it.low.startsWith(ql) ? 1 : word.test(it.name) ? 2 : it.low.includes(ql) ? 3 : 9);
  return S.index.map((it) => [rank(it), it]).filter(([r]) => r < 9)
    .sort((a, b) => a[0] - b[0] || ORDER[a[1].kind] - ORDER[b[1].kind] || a[1].name.localeCompare(b[1].name))
    .slice(0, 10).map(([, it]) => it);
}

function goToItem(it, note) {
  closeSuggestions();
  $("#find-q").value = "";
  $("#find-msg").textContent = "";
  if (it.slug) { S.match = null; location.hash = `#/party/${it.slug}`; return; }
  const [top, ...rest] = it.ps;
  const p = S.bySlug.get(top[0]);
  const what = it.kind === "Ward" ? `${it.name} ward (${it.sub})` : it.kind === "Council" ? `${it.name} council` : `${it.name} constituency`;
  S.match = {
    slug: top[0], place: it.name,
    note: note || (rest.length ? `Most of ${esc(what)} (${pct(top[1])}) is in ${esc(p.name)}.` : `${esc(what)} is in ${esc(p.name)}.`),
    others: rest,
  };
  if (location.hash === `#/party/${top[0]}`) renderParty(p); else location.hash = `#/party/${top[0]}`;
}

async function findPostcode(q) {
  const msg = $("#find-msg");
  msg.textContent = "Looking up your postcode.";
  const pc = q.replace(/\s+/g, "").toUpperCase();
  const nice = pc.replace(/^(.+)(\d[A-Z]{2})$/, "$1 $2");
  // The party's own finder first: it is the source of truth for local parties.
  try {
    const r = await fetch(`https://data.greenparty.org.uk/api/v1/${encodeURIComponent(pc)}/`);
    if (r.ok) {
      const j = await r.json();
      const vals = Object.values(j.constituencies || {});
      const lp = vals.find((v) => v.detailedType === "Local Party");
      const ward = vals.find((v) => v.detailedType === "Ward");
      const council = vals.find((v) => v.detailedType === "Council");
      const p = lp && (S.byName.get(lp.name.trim().toLowerCase()));
      if (p) {
        const where = [ward && `${esc(ward.name)} ward`, council && esc(council.name)].filter(Boolean).join(", ");
        return goToItem({ ps: [[p.slug, 1]], kind: "Postcode", name: nice }, `${esc(nice)}${where ? ` is in ${where}. It` : ""} is in ${esc(p.name)}, according to the party's finder.`);
      }
    }
  } catch { /* fall back to postcodes.io below */ }
  try {
    const r = await fetch(`https://api.postcodes.io/postcodes/${encodeURIComponent(pc)}`);
    const j = await r.json();
    if (!j.result) { msg.textContent = "We couldn't find that postcode."; return; }
    if (!["England", "Wales"].includes(j.result.country)) { msg.textContent = "That postcode isn't in England or Wales. Scotland and Northern Ireland have their own Green parties."; return; }
    const slug = partyAt(j.result.longitude, j.result.latitude);
    if (!slug) { msg.textContent = "We couldn't place that postcode in a local party."; return; }
    goToItem({ ps: [[slug, 1]], kind: "Postcode", name: nice }, `${esc(nice)} is in ${esc(j.result.admin_ward)} ward, ${esc(j.result.admin_district)}. It is most likely in ${esc(S.bySlug.get(slug).name)}.`);
  } catch { msg.textContent = "Postcode lookup isn't working right now. Try a ward, council or party name."; }
}

async function findOutcode(q) {
  const msg = $("#find-msg");
  msg.textContent = "Looking up that postcode area.";
  try {
    const r = await fetch(`https://api.postcodes.io/outcodes/${encodeURIComponent(q.toUpperCase())}`);
    const j = await r.json();
    if (!j.result) { msg.textContent = "We couldn't find that postcode area."; return; }
    const slug = partyAt(j.result.longitude, j.result.latitude);
    if (!slug) { msg.textContent = "That postcode area isn't in England or Wales."; return; }
    goToItem({ ps: [[slug, 1]], kind: "Postcode", name: q.toUpperCase() }, `The middle of ${esc(q.toUpperCase())} is in ${esc(S.bySlug.get(slug).name)}. A postcode area can cross into another party, so enter your full postcode to be sure.`);
  } catch { msg.textContent = "Postcode lookup isn't working right now."; }
}

// Which party's area holds a point, by testing the simplified boundaries.
function partyAt(x, y) {
  if (!S.geo) return null;
  const inRing = (ring) => {
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [xi, yi] = ring[i], [xj, yj] = ring[j];
      if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  };
  const inPoly = (poly) => inRing(poly[0]) && !poly.slice(1).some(inRing);
  let best = null, bestD = Infinity;
  for (const f of S.geo.features) {
    const b = f.bbox;
    const g = f.geometry;
    if (x >= b[0] && x <= b[2] && y >= b[1] && y <= b[3]) {
      const polys = g.type === "Polygon" ? [g.coordinates] : g.coordinates;
      if (polys.some(inPoly)) return f.properties.slug;
    }
    const d = Math.hypot(Math.max(b[0] - x, 0, x - b[2]), Math.max(b[1] - y, 0, y - b[3]));
    if (d < bestD) { bestD = d; best = f.properties.slug; }
  }
  return bestD < 0.05 ? best : null;
}

const findQ = $("#find-q"), findList = $("#find-list");
let suggestions = [], active = -1;
function boldMatch(name, q) {
  const i = name.toLowerCase().indexOf(q.toLowerCase());
  return i < 0 ? esc(name) : `${esc(name.slice(0, i))}<strong>${esc(name.slice(i, i + q.length))}</strong>${esc(name.slice(i + q.length))}`;
}
function closeSuggestions() {
  suggestions = []; active = -1;
  findList.hidden = true; findList.innerHTML = "";
  findQ.setAttribute("aria-expanded", "false"); findQ.removeAttribute("aria-activedescendant");
}
function showSuggestions() {
  const q = findQ.value.trim();
  if (!S.index.length || q.length < 2 || /\d/.test(q)) return closeSuggestions();
  suggestions = matchIndex(q); active = -1;
  findQ.removeAttribute("aria-activedescendant");
  findList.innerHTML = suggestions.length
    ? suggestions.map((s, i) => `<li id="find-opt-${i}" role="option" aria-selected="false" data-i="${i}">
        <span class="find-name">${boldMatch(s.name, q)}${s.sub ? `<span class="sub">${esc(s.sub)}</span>` : ""}</span><span class="kind">${s.kind}</span></li>`).join("")
    : `<li class="find-none" role="presentation">Nothing matches that. Try a postcode.</li>`;
  findList.hidden = false; findQ.setAttribute("aria-expanded", "true");
}
function setActive(i) {
  const opts = $$("[role=option]", findList); if (!opts.length) return;
  active = (i + opts.length) % opts.length;
  opts.forEach((o, j) => o.setAttribute("aria-selected", String(j === active)));
  findQ.setAttribute("aria-activedescendant", opts[active].id);
  opts[active].scrollIntoView({ block: "nearest" });
}
findQ.addEventListener("input", () => { $("#find-msg").textContent = ""; showSuggestions(); });
findQ.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown") { e.preventDefault(); if (findList.hidden) showSuggestions(); setActive(active + 1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); setActive(active - 1); }
  else if (e.key === "Escape") closeSuggestions();
});
findList.addEventListener("mousedown", (e) => e.preventDefault());
findList.addEventListener("click", (e) => { const li = e.target.closest("[role=option]"); if (li) goToItem(suggestions[+li.dataset.i]); });
findQ.addEventListener("blur", () => setTimeout(closeSuggestions, 150));
$("#find").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = findQ.value.trim();
  if (!q) return;
  if (active >= 0 && suggestions[active]) return goToItem(suggestions[active]);
  if (POSTCODE.test(q)) return findPostcode(q);
  if (OUTCODE.test(q)) return findOutcode(q);
  const m = matchIndex(q);
  if (m.length) return goToItem(m[0]);
  $("#find-msg").textContent = "Nothing matches that. Try a postcode, or a ward, council or party name.";
});

init().catch((e) => {
  console.error(e);
  $("#panel").innerHTML = `<p class="empty">The site's data didn't load. Try reloading the page.</p>`;
});
