"use strict";
/* netlab web UI: plain JavaScript + SVG, no build step. */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const SVGNS = "http://www.w3.org/2000/svg";
const NODE_W = 140, NODE_H = 54;
const PLATFORM_LABEL = { ceos: "cEOS", sonic: "SONiC", xrd: "XRd", linux: "Linux" };
const DEFAULT_ROLE = { ceos: "leaf", sonic: "leaf", xrd: "pe", linux: "host" };
const ROLE_PREFIX = { host: "h" };

let designFitted = false, topoFitted = false;

const S = {
  system: null, platforms: {}, labs: [], lab: null,
  design: null, designDirty: false, intentSaved: "", revision: 0,
  selected: null,           // {type:"node", id} | {type:"link", index}
  connecting: false, armed: null,
  status: {}, deployed: null, job: null,
  view: "design", render: null, renderNode: null,
};

// ---------------------------------------------------------------- api

async function api(method, path, body, raw) {
  const opt = { method, headers: {} };
  if (raw !== undefined) { opt.body = raw; opt.headers["content-type"] = "text/yaml"; }
  else if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers["content-type"] = "application/json"; }
  const r = await fetch(path, opt);
  const data = await r.json().catch(() => null);
  if (!r.ok) {
    const e = new Error((data && data.error) || `${r.status} ${r.statusText}`);
    e.details = (data && data.details) || [];
    e.status = r.status;
    throw e;
  }
  return data;
}

function storageGet(k, d) { try { return localStorage.getItem(k) ?? d; } catch { return d; } }
function storageSet(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } }

function detailText(d) {
  if (typeof d === "string") return d;
  const msg = String(d.msg).replace(/^Value error, /, "");  // pydantic's prefix says nothing to a reader
  return d.loc ? `${d.loc}: ${msg}` : msg;
}

function setMsg(el, text, kind = "") { el.textContent = text; el.className = "msg " + kind; }

// ---------------------------------------------------------------- boot

async function boot() {
  [S.system, S.platforms, S.roles] = await Promise.all([api("GET", "/api/system"), api("GET", "/api/platforms"), api("GET", "/api/roles")]);
  if (!S.system.sudo_ok) {
    const b = $("#banner");
    b.hidden = false;
    b.innerHTML = 'Deploys need passwordless sudo for containerlab. Run <code>sudo visudo -f /etc/sudoers.d/netlab</code> ' +
      'and add <code>' + S.system.user + ' ALL=(root) NOPASSWD:SETENV: ' +
      (S.system.tools.containerlab || "/usr/bin/containerlab") + '</code>, then reload this page.';
  }
  $("#runtime").innerHTML = S.system.runtimes.map(r =>
    `<option value="${r}">${r === "c9s" ? "Clabernetes (Kubernetes)" : r === "docker" ? "Docker" : "Simulated"}</option>`).join("");
  $("#runtime").value = storageGet("runtime", S.system.runtimes[0]);
  if (!S.system.runtimes.includes($("#runtime").value)) $("#runtime").value = S.system.runtimes[0];
  $("#config-mode").value = storageGet("config-mode", "intent") === "bare" ? "bare" : "intent";
  $("#img-ceos").value = storageGet("img-ceos", S.system.runtimes[0] === "c9s" ? "kind-registry:5000/ceos:4.36.3.2M" : "");
  $("#new-example").innerHTML = '<option value="">Empty lab</option>' +
    S.system.examples.map(e => `<option value="${e}">Example: ${e}</option>`).join("");
  await loadLabs(storageGet("lab", null));
  setInterval(poll, 2000);
}

async function loadLabs(pick) {
  S.labs = await api("GET", "/api/labs");
  const sel = $("#lab-select");
  sel.innerHTML = S.labs.length ? S.labs.map(l => `<option>${l.name}</option>`).join("") : "<option value=''>No labs yet</option>";
  const name = S.labs.find(l => l.name === pick) ? pick : (S.labs[0] && S.labs[0].name);
  if (name) { sel.value = name; await openLab(name); }
  else { S.lab = null; S.design = null; drawCanvas(); openNew(); }
}

async function openLab(name) {
  flushInspector();
  if (S.designDirty && !confirm("Discard unsaved design changes?")) { $("#lab-select").value = S.lab; return; }
  const data = await api("GET", `/api/labs/${name}`);
  if (S.lab !== name) closeAllTerms();
  S.lab = name; storageSet("lab", name);
  S.ssh = null;
  S.design = data.design; S.revision = data.revision; S.deployed = data.deployed;
  S.designDirty = false; S.sel = new Set(); S.selLink = null; S.render = null; S.renderNode = null; S.status = {};
  S.intentSaved = data.intent_yaml;
  $("#intent-text").value = data.intent_yaml;
  $("#intent-errors").innerHTML = ""; setMsg($("#intent-msg"), "");
  autoPlace();
  $("#naming-series").checked = S.design.naming === "series";
  // a design with a device netlab cannot generate configs for (SONiC, XRd) deploys in bare mode
  const unrendered = [...new Set(Object.values(S.design.nodes).map(n => n.platform)
    .filter(p => S.platforms[p] && !S.platforms[p].rendered))];
  if (unrendered.length) $("#config-mode").value = "bare";
  S.unrendered = unrendered;
  drawCanvas(); drawInspector();
  designFitted = false;
  if (S.view === "design") requestAnimationFrame(() => { designVP.fit(nodeNames()); designFitted = true; });
  topoFitted = false; updateDesignButtons(); updateIntentButtons();
  $("#config").textContent = ""; $("#render-nodes").innerHTML = ""; $("#lint").innerHTML = ""; $("#alloc").innerHTML = "";
  $("#joblog").textContent = "";
  await poll();
  if (S.view === "render") doRender();
}

// ---------------------------------------------------------------- tabs

function showView(v) {
  flushInspector();
  S.view = v;
  $$(".tabs button").forEach(b => b.setAttribute("aria-selected", String(b.dataset.view === v)));
  $$(".view").forEach(s => s.hidden = s.id !== `view-${v}`);
  if (v === "render" && S.lab) doRender();
  if (v === "design") { drawCanvas(); if (!designFitted) { designVP.fit(nodeNames()); designFitted = true; } }
  if (v === "topology") { applyDock(); drawTopology(); const t = S.terms.find(x => x.id === S.activeTerm); if (t) t.term.focus(); }
  if (v === "lab") refreshSsh();
}

// ---------------------------------------------------------------- design model helpers

function nodeNames() { return Object.keys((S.design && S.design.nodes) || {}); }

function roleOrder() {
  const m = /asn:\s*\n((?:\s{6,}\S.*\n?)+)/.exec($("#intent-text").value);
  const roles = m ? [...m[1].matchAll(/^\s+([\w-]+):/gm)].map(x => x[1]) : ["spine", "leaf"];
  return roles;
}

const COMPACT_NAME = /^([a-z]{2}[a-z]{3}\d{2})-([a-z]{2})(\d{2})$/;

function catalogRole(role) { return (S.roles || []).find(r => r.role === role); }

function roleForName(name) {
  const m = COMPACT_NAME.exec(name);
  return m ? (S.roles || []).find(r => r.code === m[2]) : null;
}

function tierOf(name) {
  const n = S.design.nodes[name];
  if (n.platform === "linux") return 99;
  const known = catalogRole(n.role);
  if (known) return known.tier;
  const i = roleOrder().indexOf(n.role);
  return i < 0 ? 60 : 50 + i;
}

function autoPlace(force = false) {
  if (!S.design) return;
  const names = nodeNames();
  if (force) names.forEach(n => { S.design.nodes[n].ui = null; });
  const tiers = {};
  names.forEach(n => (tiers[tierOf(n)] ||= []).push(n));
  const keys = Object.keys(tiers).map(Number).sort((a, b) => a - b);
  const width = Math.max(900, $("#canvas").clientWidth || 900);
  const placedX = n => { const u = S.design.nodes[n].ui; return u && Number.isFinite(u.x) ? u.x : null; };
  const neighbourX = n => {
    const xs = S.design.links.flatMap(l => l.a.node === n ? [l.b.node] : l.b.node === n ? [l.a.node] : [])
      .map(placedX).filter(x => x !== null);
    return xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : Infinity;
  };
  keys.forEach((t, row) => {
    // lower tiers sit under what they connect to, so cables do not cross
    const list = row === 0 ? tiers[t].sort(naturalCmp)
      : tiers[t].sort((a, b) => (neighbourX(a) - neighbourX(b)) || naturalCmp(a, b));
    list.forEach((n, i) => {
      const node = S.design.nodes[n];
      if (node.ui && Number.isFinite(node.ui.x)) return;
      const gap = width / (list.length + 1);
      node.ui = { x: Math.round(gap * (i + 1) - NODE_W / 2), y: 60 + row * 150 };
    });
  });
}

function naturalCmp(a, b) { return a.localeCompare(b, undefined, { numeric: true }); }

function linkKind(l) {
  const a = S.design.nodes[l.a.node], b = S.design.nodes[l.b.node];
  if (!(a && b && a.platform !== "linux" && b.platform !== "linux")) return "access";
  return a.mlag && b.mlag ? "peer" : "fabric";
}

function nextIface(node) {
  const p = S.design.nodes[node].platform;
  const used = new Set(S.design.links.flatMap(l => [l.a, l.b]).filter(e => e.node === node).map(e => e.iface));
  for (let i = p === "xrd" ? 0 : 1; i < 1000; i++) {
    const name = p === "xrd" ? `Gi0-0-0-${i}` : `eth${i}`;
    if (!used.has(name)) return name;
  }
}

function newName(role) {
  const prefix = ROLE_PREFIX[role] || role;
  for (let i = 1; ; i++) if (!S.design.nodes[`${prefix}${i}`]) return `${prefix}${i}`;
}

function markDirty() { S.designDirty = true; updateDesignButtons(); }

function updateDesignButtons() {
  $("#save-design").disabled = !S.designDirty || !S.lab;
  if (S.designDirty) setMsg($("#design-msg"), "Unsaved changes");
}

// ---------------------------------------------------------------- canvas primitives

function el(tag, attrs = {}, parent) {
  const e = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}

function center(name) {
  const u = S.design.nodes[name].ui;
  return { x: u.x + NODE_W / 2, y: u.y + NODE_H / 2 };
}

function edgePoint(name, toward) {
  // where the line from the node centre toward a point leaves the faceplate
  const c = center(name), dx = toward.x - c.x, dy = toward.y - c.y;
  if (!dx && !dy) return c;
  const sx = (NODE_W / 2) / Math.abs(dx || 1e-9), sy = (NODE_H / 2) / Math.abs(dy || 1e-9);
  const s = Math.min(sx, sy);
  return { x: c.x + dx * s, y: c.y + dy * s };
}

function faceplate(g, name, n, st) {
  el("rect", { class: "plate", width: NODE_W, height: NODE_H, rx: 5 }, g);
  el("rect", { class: "stripe", width: 6, height: NODE_H - 2, x: 1, y: 1, rx: 4 }, g);
  for (let p = 0; p < 6; p++) el("rect", { class: "port", x: 70 + p * 10, y: NODE_H - 10, width: 6, height: 4, rx: 1 }, g);
  const t1 = el("text", { class: "name", x: 16, y: 22 }, g); t1.textContent = name;
  const t2 = el("text", { class: "sub", x: 16, y: 39 }, g); t2.textContent = `${PLATFORM_LABEL[n.platform]} ${n.role}`;
  if (n.internet) {
    const gl = el("g", { class: "globe", transform: `translate(${NODE_W - 30},14)` }, g);
    el("title", {}, gl).textContent = "Internet access";
    el("circle", { r: 5.5 }, gl);
    el("ellipse", { rx: 2.4, ry: 5.5 }, gl);
    el("line", { x1: -5.5, x2: 5.5, y1: 0, y2: 0 }, gl);
  }
  if (n.mlag) {
    const b = el("g", { class: "mlag-badge", transform: `translate(${NODE_W - 40},28)` }, g);
    el("title", {}, b).textContent = "MLAG leaf";
    el("rect", { width: 30, height: 13, rx: 3 }, b);
    const t = el("text", { x: 15, y: 9.8 }, b); t.textContent = "MLAG";
  }
  el("circle", { class: `led ${st}`, cx: NODE_W - 13, cy: 14, r: 5.5 }, g);
}

// ---------------------------------------------------------------- zoom and pan

class Viewport {
  constructor(svg, group, pattern, zoomLabel) {
    this.svg = svg; this.group = group; this.pattern = pattern; this.label = zoomLabel;
    this.k = 1; this.tx = 0; this.ty = 0;
    this.auto = true;   // true until the user zooms or pans; then layout changes leave the view alone
    svg.addEventListener("wheel", ev => {
      ev.preventDefault();
      const f = Math.exp(-ev.deltaY * (ev.ctrlKey ? 0.01 : 0.0015));
      this.zoomAt(f, ev.clientX, ev.clientY);
    }, { passive: false });
  }
  apply() {
    const t = `translate(${this.tx},${this.ty}) scale(${this.k})`;
    this.group.setAttribute("transform", t);
    if (this.pattern) this.pattern.setAttribute("patternTransform", t);
    if (this.label) this.label.textContent = `${Math.round(this.k * 100)}%`;
  }
  toWorld(cx, cy) {
    const r = this.svg.getBoundingClientRect();
    return { x: (cx - r.left - this.tx) / this.k, y: (cy - r.top - this.ty) / this.k };
  }
  zoomAt(f, cx, cy) {
    const r = this.svg.getBoundingClientRect();
    const px = cx === undefined ? r.width / 2 : cx - r.left, py = cy === undefined ? r.height / 2 : cy - r.top;
    const k = Math.min(3, Math.max(0.2, this.k * f));
    this.tx = px - (px - this.tx) * (k / this.k);
    this.ty = py - (py - this.ty) * (k / this.k);
    this.k = k; this.auto = false; this.apply();
  }
  panBy(dx, dy) { this.tx += dx; this.ty += dy; this.auto = false; this.apply(); }
  fit(names, maxK = 1) {
    const r = this.svg.getBoundingClientRect();
    if (!names.length || !r.width) { this.k = 1; this.tx = this.ty = 0; this.apply(); return; }
    const xs = names.map(n => S.design.nodes[n].ui.x), ys = names.map(n => S.design.nodes[n].ui.y);
    const x0 = Math.min(...xs) - 40, y0 = Math.min(...ys) - 40;
    const w = Math.max(...xs) + NODE_W + 40 - x0, h = Math.max(...ys) + NODE_H + 40 - y0;
    this.k = Math.max(0.2, Math.min(maxK, r.width / w, r.height / h));
    this.tx = (r.width - w * this.k) / 2 - x0 * this.k;
    this.ty = (r.height - h * this.k) / 2 - y0 * this.k;
    this.auto = true;
    this.apply();
  }
}

function zoomBar(bar, vp, fitNames) {
  bar.querySelector("[data-z=in]").addEventListener("click", () => vp.zoomAt(1.2));
  bar.querySelector("[data-z=out]").addEventListener("click", () => vp.zoomAt(1 / 1.2));
  bar.querySelector("[data-z=fit]").addEventListener("click", () => vp.fit(fitNames(), 1.5));
  bar.querySelector("[data-z=reset]").addEventListener("click", () => { vp.zoomAt(1 / vp.k); });
}

const designVP = new Viewport($("#canvas"), $("#vp"), $("#dots"), $("#zoom-design .zl"));
zoomBar($("#zoom-design"), designVP, () => nodeNames());

// ---------------------------------------------------------------- design canvas

S.sel = new Set();     // selected device names
S.selLink = null;      // selected link index
let spaceDown = false;

function drawCanvas() {
  const gl = $("#links"), gn = $("#nodes");
  gl.innerHTML = ""; gn.innerHTML = "";
  $("#empty").hidden = !(S.design && nodeNames().length === 0);
  if (!S.design) return;
  const wrap = $(".canvas-wrap");
  wrap.classList.toggle("connecting", S.connecting);
  wrap.classList.toggle("panning", spaceDown);

  S.design.links.forEach((l, i) => {
    if (!S.design.nodes[l.a.node] || !S.design.nodes[l.b.node]) return;
    const ca = center(l.a.node), cb = center(l.b.node);
    const pa = edgePoint(l.a.node, cb), pb = edgePoint(l.b.node, ca);
    const g = el("g", { class: `link ${linkKind(l)}${S.selLink === i ? " selected" : ""}`, "data-link": i }, gl);
    el("line", { class: "cable", x1: pa.x, y1: pa.y, x2: pb.x, y2: pb.y }, g);
    el("line", { class: "hit", x1: pa.x, y1: pa.y, x2: pb.x, y2: pb.y }, g);
    const lab = (p, q, txt) => {
      const t = el("text", { x: p.x + (q.x - p.x) * 0.16, y: p.y + (q.y - p.y) * 0.16 + 4, "text-anchor": "middle" }, g);
      t.textContent = txt;
    };
    lab(pa, pb, l.a.iface); lab(pb, pa, l.b.iface);
    g.addEventListener("pointerdown", ev => {
      if (spaceDown || ev.button !== 0) return;
      ev.stopPropagation();
      flushInspector();
      S.sel.clear(); S.selLink = i; drawCanvas(); drawInspector();
    });
  });

  nodeNames().forEach(name => {
    const n = S.design.nodes[name];
    const st = (S.status[name] && S.status[name].state) || "stopped";
    const g = el("g", {
      class: `node ${n.platform}${S.sel.has(name) ? " selected" : ""}${S.armed === name ? " armed" : ""}`,
      transform: `translate(${n.ui.x},${n.ui.y})`, "data-node": name, tabindex: 0,
      role: "button", "aria-label": `${name}, ${PLATFORM_LABEL[n.platform]} ${n.role}, ${st}`,
    }, gn);
    faceplate(g, name, n, st);
    g.addEventListener("pointerdown", ev => nodeDown(ev, name));
    g.addEventListener("keydown", ev => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); nodeClick(name, ev.shiftKey); } });
  });
  designVP.apply();
}

let gesture = null;   // {kind: "drag"|"band"|"pan", ...}

function nodeDown(ev, name) {
  if (spaceDown || ev.button === 1) return;          // let the canvas pan
  ev.stopPropagation();
  flushInspector();
  if (!S.design.nodes[name]) return;                 // the flush renamed this very device
  if (S.connecting) { nodeClick(name); return; }
  const additive = ev.shiftKey || ev.ctrlKey || ev.metaKey;
  if (additive) {
    if (S.sel.has(name)) S.sel.delete(name); else S.sel.add(name);
    S.selLink = null; drawCanvas(); drawInspector();
    if (!S.sel.has(name)) return;
  } else if (!S.sel.has(name)) {
    S.sel = new Set([name]); S.selLink = null; drawCanvas(); drawInspector();
  }
  const start = designVP.toWorld(ev.clientX, ev.clientY);
  gesture = {
    kind: "drag", start, moved: false, clicked: name, additive,
    origin: [...S.sel].map(n => [n, { ...S.design.nodes[n].ui }]),
  };
  $("#canvas").setPointerCapture(ev.pointerId);
}

$("#canvas").addEventListener("pointerdown", ev => {
  if (!S.design) return;
  flushInspector();
  if (spaceDown || ev.button === 1) {
    ev.preventDefault();
    gesture = { kind: "pan", x: ev.clientX, y: ev.clientY };
  } else if (ev.button === 0 && !S.connecting) {
    const p = designVP.toWorld(ev.clientX, ev.clientY);
    gesture = { kind: "band", p0: p, p1: p, additive: ev.shiftKey || ev.ctrlKey || ev.metaKey, base: new Set(S.sel) };
  } else return;
  $("#canvas").setPointerCapture(ev.pointerId);
});

$("#canvas").addEventListener("pointermove", ev => {
  if (!gesture) return;
  if (gesture.kind === "pan") {
    designVP.panBy(ev.clientX - gesture.x, ev.clientY - gesture.y);
    gesture.x = ev.clientX; gesture.y = ev.clientY;
  } else if (gesture.kind === "drag") {
    const p = designVP.toWorld(ev.clientX, ev.clientY);
    const dx = p.x - gesture.start.x, dy = p.y - gesture.start.y;
    if (!gesture.moved && Math.abs(dx) + Math.abs(dy) < 3 / designVP.k) return;
    gesture.moved = true;
    for (const [n, o] of gesture.origin) {
      S.design.nodes[n].ui = { x: Math.round((o.x + dx) / 8) * 8, y: Math.round((o.y + dy) / 8) * 8 };
    }
    drawCanvas();
  } else if (gesture.kind === "band") {
    gesture.p1 = designVP.toWorld(ev.clientX, ev.clientY);
    const x0 = Math.min(gesture.p0.x, gesture.p1.x), y0 = Math.min(gesture.p0.y, gesture.p1.y);
    const x1 = Math.max(gesture.p0.x, gesture.p1.x), y1 = Math.max(gesture.p0.y, gesture.p1.y);
    const band = $("#band");
    band.setAttribute("x", x0); band.setAttribute("y", y0);
    band.setAttribute("width", x1 - x0); band.setAttribute("height", y1 - y0);
    band.style.display = "block";
    const hit = nodeNames().filter(n => {
      const u = S.design.nodes[n].ui;
      return u.x < x1 && u.x + NODE_W > x0 && u.y < y1 && u.y + NODE_H > y0;
    });
    S.sel = new Set(gesture.additive ? [...gesture.base, ...hit] : hit);
    S.selLink = null;
    drawCanvas();
  }
});

$("#canvas").addEventListener("pointerup", () => {
  if (!gesture) return;
  const g = gesture; gesture = null;
  if (g.kind === "drag") {
    if (g.moved) markDirty();
    else if (!g.additive && S.sel.size > 1) S.sel = new Set([g.clicked]);   // plain click picks one
  } else if (g.kind === "band") {
    $("#band").style.display = "none";
    const tiny = Math.abs(g.p1.x - g.p0.x) + Math.abs(g.p1.y - g.p0.y) < 4;
    if (tiny && !g.additive) { S.sel.clear(); S.selLink = null; }
  }
  drawCanvas(); drawInspector();
});

function nodeClick(name, additive = false) {
  flushInspector();
  if (!S.design.nodes[name]) return;
  if (!S.connecting) {
    if (additive) { S.sel.has(name) ? S.sel.delete(name) : S.sel.add(name); }
    else S.sel = new Set([name]);
    S.selLink = null; drawCanvas(); drawInspector(); return;
  }
  if (!S.armed) { S.armed = name; drawCanvas(); setHint(`Now click the device to cable ${name} to.`); return; }
  if (S.armed === name) { S.armed = null; drawCanvas(); setHint("Click the first device."); return; }
  const a = S.armed, b = name;
  S.design.links.push({ a: { node: a, iface: nextIface(a) }, b: { node: b, iface: nextIface(b) } });
  S.armed = null;
  markDirty();
  S.sel.clear(); S.selLink = S.design.links.length - 1;
  drawCanvas(); drawInspector();
  setHint("Cabled. Click two more devices, or press Connect again to stop.");
}

function setHint(t) { $("#hint").textContent = t; }

function clearSelection() { S.sel.clear(); S.selLink = null; drawCanvas(); drawInspector(); }

function typing() { return ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName); }

document.addEventListener("keydown", ev => {
  if (S.view !== "design" || typing()) return;
  if (ev.code === "Space" && !spaceDown) { spaceDown = true; $(".canvas-wrap").classList.add("panning"); ev.preventDefault(); }
  if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "a") {
    ev.preventDefault(); S.sel = new Set(nodeNames()); S.selLink = null; drawCanvas(); drawInspector();
  }
  if (ev.key === "Delete" || ev.key === "Backspace") { if (S.sel.size || S.selLink !== null) { ev.preventDefault(); removeSelected(); } }
  if (ev.key === "Escape") clearSelection();
  if (ev.key === "+" || ev.key === "=") designVP.zoomAt(1.2);
  if (ev.key === "-") designVP.zoomAt(1 / 1.2);
});
document.addEventListener("keyup", ev => {
  if (ev.code === "Space") { spaceDown = false; $(".canvas-wrap").classList.remove("panning"); }
});
document.addEventListener("keydown", ev => {
  if ((ev.ctrlKey || ev.metaKey) && ev.key === "s") {
    ev.preventDefault();
    if (S.view === "design" && !$("#save-design").disabled) saveDesign();
    if (S.view === "intent" && !$("#save-intent").disabled) saveIntent();
  }
});

// ---------------------------------------------------------------- inspector

const CUSTOM = "__custom";
const roleHint = r => { const c = catalogRole(r); return c ? `Ansible group ${c.group}` : roleOrder().includes(r) ? "Role from the intent" : "Custom role"; };

// A select with the catalogue roles, the roles the intent uses, and "Custom…", which reveals a
// text box. `current` is the role shown; "" means several devices with different roles.
function rolePicker(current) {
  const known = (S.roles || []).map(r => [r.role, `${r.label}${r.code ? ` (${r.code})` : ""}`]);
  const extra = [...new Set(roleOrder())].filter(r => !catalogRole(r)).map(r => [r, `${r} (from the intent)`]);
  const all = [...known, ...extra];
  const isCustom = current !== "" && !all.some(([v]) => v === current);
  const opts = all.map(([v, t]) => `<option value="${v}" ${v === current ? "selected" : ""}>${t}</option>`);
  if (current === "") opts.unshift(`<option value="" selected disabled>Mixed roles</option>`);
  opts.push(`<option value="${CUSTOM}" ${isCustom ? "selected" : ""}>Custom…</option>`);
  return `<div class="role-pick"><label>Role<select id="i-role">${opts.join("")}</select></label>
    <input id="i-role-custom" placeholder="Type a role" value="${isCustom ? current : ""}" ${isCustom ? "" : "hidden"} aria-label="Custom role"></div>`;
}

// Wire the picker; apply(role) stores the role on the selected devices.
function wireRolePicker(apply) {
  const sel = $("#i-role"), box = $("#i-role-custom");
  sel.addEventListener("change", () => {
    if (sel.value === CUSTOM) { box.hidden = false; box.focus(); if (box.value.trim()) apply(box.value.trim()); return; }
    box.hidden = true; apply(sel.value);
  });
  box.addEventListener("input", () => { const v = box.value.trim(); if (v) apply(v); });
}

// Commit an edit that is still being typed in the side panel. Fields commit when they lose focus,
// so do it before anything redraws the panel (another click, save, tab or lab change).
function flushInspector() {
  const a = document.activeElement;
  if (a && a !== document.body && $("#inspector").contains(a)) a.blur();
}

const INTERNET_HELP = "Lets the device reach public addresses through the management network.";
const MLAG_HELP = "Data center leaf in an MLAG pair: tick both leaves and cable them to each other (the peer-link). Unticked leaves dual-home hosts with EVPN multihoming.";

function drawInspector() {
  const box = $("#inspector");
  box.innerHTML = "";
  if (!S.design) return;
  const names = [...S.sel].filter(n => S.design.nodes[n]);
  if (names.length > 1) {
    const nodes = names.map(n => S.design.nodes[n]);
    const roles = [...new Set(nodes.map(n => n.role))];
    const net = nodes.filter(n => n.internet).length;
    box.innerHTML = `
      <h2>${names.length} devices selected</h2>
      <p class="hint">Drag any of them to move them together.</p>
      ${rolePicker(roles.length === 1 ? roles[0] : "")}
      <label class="check"><input type="checkbox" id="i-net"> Internet access</label>
      ${nodes.every(n => n.platform !== "linux") ? `<label class="check"><input type="checkbox" id="i-mlag"> MLAG leaf</label>` : ""}
      <div class="row"><button id="i-del" class="danger">Remove ${names.length} devices</button></div>`;
    const cb = $("#i-net");
    cb.checked = net === nodes.length; cb.indeterminate = net > 0 && net < nodes.length;
    cb.addEventListener("change", () => { nodes.forEach(n => { n.internet = cb.checked; }); markDirty(); drawCanvas(); });
    const mc = $("#i-mlag");
    if (mc) {
      const ml = nodes.filter(n => n.mlag).length;
      mc.checked = ml === nodes.length; mc.indeterminate = ml > 0 && ml < nodes.length;
      mc.addEventListener("change", () => { nodes.forEach(n => { n.mlag = mc.checked; }); markDirty(); drawCanvas(); });
    }
    wireRolePicker(v => { nodes.forEach(n => { n.role = v; }); markDirty(); drawCanvas(); });
    $("#i-del").addEventListener("click", removeSelected);
    return;
  }
  if (names.length === 1) {
    const name = names[0], n = S.design.nodes[name];
    box.innerHTML = `
      <h2>${PLATFORM_LABEL[n.platform]} device</h2>
      <label>Name<input id="i-name" value="${name}"></label>
      ${rolePicker(n.role)}
      <p class="hint" id="i-role-hint">${roleHint(n.role)}</p>
      <label>Image<input id="i-image" value="${n.image || ""}" placeholder="${(S.design.defaults && S.design.defaults[n.platform] && S.design.defaults[n.platform].image) || S.platforms[n.platform].image}"></label>
      <label class="check"><input type="checkbox" id="i-net" ${n.internet ? "checked" : ""}> Internet access</label>
      <p class="hint">${INTERNET_HELP}</p>
      ${n.platform !== "linux" ? `<label class="check"><input type="checkbox" id="i-mlag" ${n.mlag ? "checked" : ""}> MLAG leaf</label>
      <p class="hint">${MLAG_HELP}</p>` : ""}
      <div class="row"><button id="i-del" class="danger">Remove device</button></div>
      <p class="msg" id="i-msg"></p>`;
    $("#i-name").addEventListener("change", e => renameNode(name, e.target.value.trim()));
    wireRolePicker(v => {
      n.role = v; markDirty(); drawCanvas();
      $("#i-role-hint").textContent = roleHint(v);
    });
    $("#i-image").addEventListener("input", e => { n.image = e.target.value.trim() || null; markDirty(); });
    $("#i-net").addEventListener("change", e => { n.internet = e.target.checked; markDirty(); drawCanvas(); });
    if ($("#i-mlag")) $("#i-mlag").addEventListener("change", e => { n.mlag = e.target.checked; markDirty(); drawCanvas(); });
    $("#i-del").addEventListener("click", removeSelected);
    if (!S.platforms[n.platform].rendered) setMsg($("#i-msg"), `netlab does not generate ${PLATFORM_LABEL[n.platform] || n.platform} configs yet: deploy this lab with Configuration "None: management and SSH only" on the Lab tab.`, "bad");
    return;
  }
  if (S.selLink !== null) {
    const l = S.design.links[S.selLink];
    if (!l) return;
    box.innerHTML = `
      <h2>${{ fabric: "Fabric link", peer: "MLAG peer-link", access: "Host link" }[linkKind(l)]}</h2>
      <div class="ends">
        <label>${l.a.node}<input id="i-a" value="${l.a.iface}"></label>
        <label>${l.b.node}<input id="i-b" value="${l.b.iface}"></label>
      </div>
      <div class="row"><button id="i-del" class="danger">Remove link</button></div>`;
    $("#i-a").addEventListener("input", e => { l.a.iface = e.target.value.trim(); markDirty(); drawCanvas(); });
    $("#i-b").addEventListener("input", e => { l.b.iface = e.target.value.trim(); markDirty(); drawCanvas(); });
    $("#i-del").addEventListener("click", removeSelected);
  }
}

function renameNode(old, name) {
  if (!name || name === old) return;
  if (!/^[a-z][a-z0-9-]*$/.test(name)) { setMsg($("#i-msg"), "Use lowercase letters, digits and '-'.", "bad"); $("#i-name").value = old; return; }
  if (S.design.nodes[name]) { setMsg($("#i-msg"), `${name} already exists.`, "bad"); $("#i-name").value = old; return; }
  const nodes = {};
  for (const [k, v] of Object.entries(S.design.nodes)) nodes[k === old ? name : k] = v;
  S.design.nodes = nodes;
  S.design.links.forEach(l => { if (l.a.node === old) l.a.node = name; if (l.b.node === old) l.b.node = name; });
  const byName = roleForName(name);
  const changedRole = byName && S.design.nodes[name].role !== byName.role;
  if (changedRole) S.design.nodes[name].role = byName.role;
  S.sel = new Set([name]);
  markDirty(); drawCanvas(); drawInspector();
  if (changedRole) setMsg($("#i-msg"), `Role set to ${byName.role} from the name (${byName.code}).`, "good");
  else if (S.design.naming === "series" && S.design.nodes[name].platform !== "linux" && !byName)
    setMsg($("#i-msg"), "The series naming standard is on: use <site>-<code><nn>, such as ieork01-as01.", "bad");
}

function removeSelected() {
  if (S.sel.size) {
    for (const name of S.sel) delete S.design.nodes[name];
    S.design.links = S.design.links.filter(l => S.design.nodes[l.a.node] && S.design.nodes[l.b.node]);
  } else if (S.selLink !== null) {
    S.design.links.splice(S.selLink, 1);
  } else return;
  S.sel.clear(); S.selLink = null;
  markDirty(); drawCanvas(); drawInspector();
}

function addNode(platform) {
  if (!S.design) return;
  flushInspector();
  const role = DEFAULT_ROLE[platform];
  const name = newName(role);
  // drop new devices in the nearest free spot to the middle of what is on screen
  const r = $("#canvas").getBoundingClientRect();
  const c = designVP.toWorld(r.left + r.width / 2, r.top + r.height / 3);
  const snap = v => Math.round(v / 8) * 8;
  const free = (x, y) => nodeNames().every(m => {
    const u = S.design.nodes[m].ui;
    return !u || Math.abs(u.x - x) >= NODE_W + 24 || Math.abs(u.y - y) >= NODE_H + 24;
  });
  let spot = { x: snap(c.x - NODE_W / 2), y: snap(c.y) };
  search: for (let ring = 0; ring < 12; ring++) {
    for (let dy = -ring; dy <= ring; dy++) for (let dx = -ring; dx <= ring; dx++) {
      if (Math.max(Math.abs(dx), Math.abs(dy)) !== ring) continue;
      const x = snap(c.x - NODE_W / 2 + dx * (NODE_W + 32)), y = snap(c.y + dy * (NODE_H + 40));
      if (x >= 0 && y >= 0 && free(x, y)) { spot = { x, y }; break search; }
    }
  }
  S.design.nodes[name] = { platform, role, image: null, internet: false, mlag: false, ui: spot };
  markDirty();
  S.sel = new Set([name]); S.selLink = null;
  drawCanvas(); drawInspector();
}

$$("[data-add]").forEach(b => b.addEventListener("click", () => addNode(b.dataset.add)));
$("#connect").addEventListener("click", () => {
  S.connecting = !S.connecting; S.armed = null;
  $("#connect").setAttribute("aria-pressed", String(S.connecting));
  setHint(S.connecting ? "Click the first device." : DESIGN_HINT);
  drawCanvas();
});
const DESIGN_HINT = "Drag to move. Shift-click or drag a box to select several. Scroll to zoom, hold Space and drag to pan.";
$("#arrange").addEventListener("click", () => { autoPlace(true); markDirty(); drawCanvas(); designVP.fit(nodeNames()); });

async function saveDesign() {
  flushInspector();
  const body = JSON.parse(JSON.stringify(S.design));
  try {
    const r = await api("PUT", `/api/labs/${S.lab}/design`, body);
    S.revision = r.revision; S.designDirty = false;
    updateDesignButtons();
    setMsg($("#design-msg"), `Saved as revision ${r.revision}`, "good");
  } catch (e) {
    setMsg($("#design-msg"), e.details.length ? e.details.map(detailText).join(". ") : e.message, "bad");
  }
}
$("#save-design").addEventListener("click", saveDesign);
$("#naming-series").addEventListener("change", e => {
  if (!S.design) return;
  S.design.naming = e.target.checked ? "series" : "free";
  markDirty(); drawInspector();
  const bad = namingProblems();
  setMsg($("#design-msg"), !e.target.checked ? "" : bad.length
    ? `${bad.length} device${bad.length > 1 ? "s don't" : " doesn't"} follow the standard: ${bad.join(", ")}. Saving will list why.`
    : "All switches and routers follow the standard.", bad.length ? "bad" : "good");
});

// Switches and routers whose name breaks the series standard (the server gives the reasons)
function namingProblems() {
  return nodeNames().filter(n => {
    const nd = S.design.nodes[n];
    if (nd.platform === "linux") return false;
    const c = roleForName(n);
    return !c || c.role !== nd.role;
  });
}

// ---------------------------------------------------------------- intent

function updateIntentButtons() {
  const dirty = $("#intent-text").value !== S.intentSaved;
  $("#save-intent").disabled = !dirty || !S.lab;
  $("#revert-intent").disabled = !dirty;
  if (dirty) setMsg($("#intent-msg"), "Unsaved changes");
}
$("#intent-text").addEventListener("input", updateIntentButtons);
$("#intent-text").addEventListener("keydown", ev => {
  if (ev.key === "Tab") {
    ev.preventDefault();
    const t = ev.target, s = t.selectionStart;
    t.setRangeText("  ", s, t.selectionEnd, "end");
    updateIntentButtons();
  }
});

async function saveIntent() {
  const text = $("#intent-text").value;
  const errs = $("#intent-errors");
  errs.innerHTML = "";
  try {
    const r = await api("PUT", `/api/labs/${S.lab}/intent`, undefined, text);
    S.intentSaved = text; S.revision = r.revision;
    updateIntentButtons();
    setMsg($("#intent-msg"), `Saved as revision ${r.revision}`, "good");
  } catch (e) {
    setMsg($("#intent-msg"), e.message, "bad");
    errs.innerHTML = e.details.map(d => `<li>${d.loc ? `<code>${d.loc}</code> ` : ""}${escapeHtml(d.msg || d)}</li>`).join("");
  }
}
$("#save-intent").addEventListener("click", saveIntent);
$("#revert-intent").addEventListener("click", () => { $("#intent-text").value = S.intentSaved; $("#intent-errors").innerHTML = ""; updateIntentButtons(); setMsg($("#intent-msg"), ""); });

function escapeHtml(s) { return String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

// ---------------------------------------------------------------- render

async function doRender() {
  const lint = $("#lint");
  if (S.designDirty || $("#intent-text").value !== S.intentSaved) {
    lint.innerHTML = `<div class="lintbox">Configs come from the saved design and intent. Save your changes to see them here.</div>`;
  } else lint.innerHTML = "";
  try {
    S.render = await api("POST", `/api/labs/${S.lab}/render`);
  } catch (e) {
    S.render = null;
    lint.innerHTML += `<div class="lintbox"><strong>Can't generate configs.</strong> ${escapeHtml(e.message)}` +
      (e.details.length ? `<ul>${e.details.map(d => `<li>${escapeHtml(detailText(d))}</li>`).join("")}</ul>` : "") + "</div>";
    $("#render-nodes").innerHTML = ""; $("#config").textContent = ""; $("#alloc").innerHTML = "";
    return;
  }
  const r = S.render;
  lint.innerHTML += r.lint.length
    ? `<div class="lintbox"><strong>${r.lint.length} problem${r.lint.length > 1 ? "s" : ""}</strong><ul>${r.lint.map(x => `<li>${escapeHtml(x)}</li>`).join("")}</ul></div>`
    : `<div class="lintbox ok">All checks passed.</div>`;
  const names = Object.keys(r.configs).sort(naturalCmp);
  const items = [...names.map(n => ({ id: n, label: n, note: r.switches[n].role })), { id: "__topo", label: "Lab file", note: "containerlab" }];
  if (!S.renderNode || !items.find(i => i.id === S.renderNode)) S.renderNode = items[0].id;
  $("#render-nodes").innerHTML = items.map(i =>
    `<li><button data-rn="${i.id}" aria-current="${i.id === S.renderNode}">${i.label}<small>${i.note}</small></button></li>`).join("");
  $$("[data-rn]").forEach(b => b.addEventListener("click", () => { S.renderNode = b.dataset.rn; doRenderShow(); }));
  const td = v => `<td class="num">${v ?? ""}</td>`;
  const table = (heads, row) => names.length ? `<table><thead><tr>${heads.map(h => `<th>${h}</th>`).join("")}</tr></thead><tbody>` +
    names.map(n => `<tr><td>${n}</td>${row(r.switches[n])}</tr>`).join("") + "</tbody></table>" : "";
  $("#alloc").innerHTML = r.kind === "campus"
    ? table(["Device", "Role", "Loopback", "BGP AS", "Links and gateways"],
        s => `<td>${s.role}</td>${td(s.loopback)}${td(s.bgp_asn)}${td((s.links || []).join("<br>"))}`)
    : r.kind === "branch"
    ? table(["Device", "Role", "Side", "VRRP priority", "STP priority", "Gateways"],
        s => `<td>${s.role}</td>${td(s.side)}${td(s.vrrp_priority)}${td(s.stp_priority)}${td((s.gateways || []).join("<br>"))}`)
    : table(["Device", "Role", "ASN", "Loopback", "VTEP", "Ethernet segments"],
        s => `<td>${s.role}</td>${td(s.asn)}${td(s.loopback)}${td(s.vtep)}${td((s.segments || []).join("<br>"))}`);
  doRenderShow();
}

function doRenderShow() {
  if (!S.render) return;
  $$("[data-rn]").forEach(b => b.setAttribute("aria-current", String(b.dataset.rn === S.renderNode)));
  $("#config").textContent = S.renderNode === "__topo" ? S.render.topology : (S.render.configs[S.renderNode] || "");
}
$("#do-render").addEventListener("click", doRender);

// ---------------------------------------------------------------- topology + terminals

const topoVP = new Viewport($("#topo"), $("#t-vp"), null, $("#zoom-topo .zl"));
zoomBar($("#zoom-topo"), topoVP, () => nodeNames());
let topoPan = null;

function drawTopology() {
  const gl = $("#t-links"), gn = $("#t-nodes");
  gl.innerHTML = ""; gn.innerHTML = "";
  if (!S.design) return;
  const names = nodeNames();
  S.design.links.forEach(l => {
    if (!S.design.nodes[l.a.node] || !S.design.nodes[l.b.node]) return;
    const ca = center(l.a.node), cb = center(l.b.node);
    const pa = edgePoint(l.a.node, cb), pb = edgePoint(l.b.node, ca);
    const g = el("g", { class: `link ${linkKind(l)}` }, gl);
    el("line", { class: "cable", x1: pa.x, y1: pa.y, x2: pb.x, y2: pb.y }, g);
  });
  names.forEach(name => {
    const n = S.design.nodes[name];
    const st = (S.status[name] && S.status[name].state) || "stopped";
    const live = st === "running";
    const g = el("g", {
      class: `node ${n.platform}${live ? "" : " stopped-node"}`, transform: `translate(${n.ui.x},${n.ui.y})`,
      "data-node": name, tabindex: 0, role: "button",
      "aria-label": live ? `Open a terminal on ${name}` : `${name} is ${st}`,
    }, gn);
    faceplate(g, name, n, st);
    const open = () => live ? openTerminal(name) : flashHint(`${name} is ${st}. Deploy the lab on the Lab tab first.`);
    g.addEventListener("click", ev => { if (topoPan && topoPan.moved) return; open(); });
    g.addEventListener("keydown", ev => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); open(); } });
  });
  if (!topoFitted && $("#topo").getBoundingClientRect().width) { topoVP.fit(names, 1.3); topoFitted = true; }
  topoVP.apply();
}

$("#topo").addEventListener("pointerdown", ev => {
  if (ev.button !== 0 && ev.button !== 1) return;
  topoPan = { x: ev.clientX, y: ev.clientY, moved: false, id: ev.pointerId };
});
$("#topo").addEventListener("pointermove", ev => {
  if (!topoPan) return;
  const dx = ev.clientX - topoPan.x, dy = ev.clientY - topoPan.y;
  if (!topoPan.moved && Math.abs(dx) + Math.abs(dy) < 4) return;
  if (!topoPan.moved) { topoPan.moved = true; $("#topo").setPointerCapture(topoPan.id); $(".topo-canvas").classList.add("panning"); }
  topoVP.panBy(dx, dy); topoPan.x = ev.clientX; topoPan.y = ev.clientY;
});
$("#topo").addEventListener("pointerup", () => {
  $(".topo-canvas").classList.remove("panning");
  setTimeout(() => { topoPan = null; }, 0);   // let the click handler see that this was a pan
});

// terminal dock: right or bottom, with a draggable splitter; remembered in this browser
const dock = { side: storageGet("dock-side", "right"), size: Number(storageGet("dock-size", "0")) || 0 };

function applyDock() {
  const view = $("#view-topology"), panel = $(".term-panel");
  view.classList.toggle("dock-bottom", dock.side === "bottom");
  view.classList.toggle("dock-right", dock.side === "right");
  const r = view.getBoundingClientRect();
  const total = dock.side === "bottom" ? r.height : r.width;
  const def = total * (dock.side === "bottom" ? 0.45 : 0.55);
  const size = Math.min(Math.max(dock.size || def, 160), Math.max(total - 160, 200));
  panel.style.flexBasis = `${Math.round(size)}px`;
  $("#term-dock").textContent = dock.side === "bottom" ? "Dock right" : "Dock bottom";
  if (topoVP.auto && S.design) { cancelAnimationFrame(applyDock.raf); applyDock.raf = requestAnimationFrame(() => topoVP.fit(nodeNames(), 1.3)); }
  $("#term-dock").setAttribute("aria-label", `Move terminals to the ${dock.side === "bottom" ? "right" : "bottom"}`);
}

$("#term-dock").addEventListener("click", () => {
  dock.side = dock.side === "bottom" ? "right" : "bottom"; dock.size = 0;
  storageSet("dock-side", dock.side); storageSet("dock-size", "0");
  applyDock(); topoFitted = false; requestAnimationFrame(drawTopology);
});

let splitDrag = null;
$("#splitter").addEventListener("pointerdown", ev => {
  splitDrag = true; $("#splitter").setPointerCapture(ev.pointerId); document.body.classList.add("resizing");
});
$("#splitter").addEventListener("pointermove", ev => {
  if (!splitDrag) return;
  const r = $("#view-topology").getBoundingClientRect();
  dock.size = dock.side === "bottom" ? r.bottom - ev.clientY : r.right - ev.clientX;
  applyDock();
});
$("#splitter").addEventListener("pointerup", () => {
  if (!splitDrag) return;
  splitDrag = null; document.body.classList.remove("resizing");
  storageSet("dock-size", String(Math.round(dock.size)));
});
$("#splitter").addEventListener("keydown", ev => {
  const step = ev.shiftKey ? 80 : 20, grow = dock.side === "bottom" ? "ArrowUp" : "ArrowLeft", shrink = dock.side === "bottom" ? "ArrowDown" : "ArrowRight";
  if (ev.key !== grow && ev.key !== shrink) return;
  ev.preventDefault();
  dock.size = (parseFloat($(".term-panel").style.flexBasis) || 400) + (ev.key === grow ? step : -step);
  applyDock(); storageSet("dock-size", String(Math.round(dock.size)));
});
window.addEventListener("resize", () => {
  if (S.view === "topology") applyDock();
  if (S.view === "design" && designVP.auto) designVP.fit(nodeNames());
});

function flashHint(text) {
  const h = $(".topo-hint");
  h.textContent = text;
  clearTimeout(flashHint.t);
  flashHint.t = setTimeout(() => { h.textContent = "Click a running device to open a terminal."; }, 4000);
}

S.terms = []; S.activeTerm = null;
let termSeq = 0;

function openTerminal(node) {
  const id = `t${++termSeq}`;
  const same = S.terms.filter(t => t.node === node).length;
  const label = same ? `${node} (${same + 1})` : node;
  const pane = document.createElement("div");
  pane.className = "term-pane"; pane.id = `pane-${id}`; pane.setAttribute("role", "tabpanel");
  $("#term-body").appendChild(pane);
  const tab = document.createElement("div");
  tab.className = "term-tab"; tab.setAttribute("role", "tab"); tab.dataset.term = id; tab.tabIndex = 0;
  tab.innerHTML = `<i></i><span>${escapeHtml(label)}</span><button class="x" aria-label="Close ${escapeHtml(label)}">×</button>`;
  $("#term-tabs").appendChild(tab);
  const t = { id, node, lab: S.lab, label, pane, tab, state: "connecting" };
  t.term = new NodeTerminal(pane, S.lab, node, st => { t.state = st; tab.querySelector("i").className = st; });
  S.terms.push(t);
  tab.addEventListener("click", ev => { if (!ev.target.classList.contains("x")) activateTerm(id); });
  tab.addEventListener("auxclick", ev => { if (ev.button === 1) closeTerm(id); });
  tab.addEventListener("keydown", ev => { if (ev.key === "Enter") activateTerm(id); if (ev.key === "Delete") closeTerm(id); });
  tab.querySelector(".x").addEventListener("click", () => closeTerm(id));
  activateTerm(id);
  t.term.start();
}

function activateTerm(id) {
  S.activeTerm = id;
  S.terms.forEach(t => {
    const on = t.id === id;
    t.pane.hidden = !on;
    t.tab.setAttribute("aria-selected", String(on));
    if (on) setTimeout(() => t.term.focus(), 0);
  });
  $("#term-empty").hidden = S.terms.length > 0;
  $("#term-popout").disabled = $("#term-reconnect").disabled = !id;
}

function closeTerm(id) {
  const i = S.terms.findIndex(t => t.id === id);
  if (i < 0) return;
  const [t] = S.terms.splice(i, 1);
  t.term.dispose(); t.pane.remove(); t.tab.remove();
  const next = S.terms[Math.min(i, S.terms.length - 1)];
  activateTerm(next ? next.id : null);
}

function closeAllTerms() { [...S.terms].forEach(t => closeTerm(t.id)); }

$("#term-reconnect").addEventListener("click", () => {
  const t = S.terms.find(x => x.id === S.activeTerm);
  if (t) { t.term.term && t.term.term.write("\r\n"); t.term.connect(); }
});
$("#term-popout").addEventListener("click", () => {
  const t = S.terms.find(x => x.id === S.activeTerm);
  if (!t) return;
  const url = `term.html?lab=${encodeURIComponent(t.lab)}&node=${encodeURIComponent(t.node)}`;
  const w = window.open(url, `${t.lab}-${t.node}-${t.id}`, "width=960,height=600");
  if (w) closeTerm(t.id);   // the session moves to the new window
  else flashHint("The browser blocked the pop-out window. Allow pop-ups for this page and try again.");
});

// ---------------------------------------------------------------- ssh access

async function refreshSsh(toggle) {
  if (!S.lab) return;
  let r;
  try {
    r = toggle === undefined
      ? await api("GET", `/api/labs/${S.lab}/ssh`)
      : await api("POST", `/api/labs/${S.lab}/ssh`, { enabled: toggle });
  } catch (e) {
    $("#ssh-note").textContent = e.message; $("#ssh-note").className = "note warn";
    return;
  }
  S.ssh = r;
  $("#ssh-toggle").textContent = r.enabled ? "Turn off SSH access" : "Turn on SSH access";
  $("#ssh-toggle").disabled = !S.deployed && !r.enabled;
  const cfg = $("#ssh-cfg");
  cfg.hidden = !r.enabled;
  cfg.href = `/api/labs/${S.lab}/ssh/config`;
  cfg.setAttribute("download", `netlab-${S.lab}.sshconfig`);
  const inv = $("#ansible-inv");
  inv.hidden = !r.enabled;
  inv.href = `/api/labs/${S.lab}/ansible/inventory`;
  inv.setAttribute("download", `${S.lab}-inventory.yml`);
  $("#ssh-table").hidden = !r.enabled;
  $("#ssh-note").className = "note";
  $("#ssh-note").textContent = r.enabled
    ? "Run these from Windows Terminal or PowerShell. With the SSH config added to your .ssh\\config file, ssh " + S.lab + "-<device> also works."
    : (S.deployed ? "Gives every device a port on localhost, so you can connect from Windows Terminal with ssh."
                  : "Deploy the lab to turn on SSH access.");
  $("#ssh-rows").innerHTML = r.forwards.sort((a, b) => a.port - b.port).map(f => {
    const status = f.ssh ? `<span class="ok-text">ready</span>`
      : f.state === "listening" ? `<span class="warn-text">${escapeHtml(f.detail || "port open")}</span>`
      : f.state === "starting" ? `<span class="warn-text">starting${f.detail ? ": " + escapeHtml(f.detail) : ""}</span>`
      : `<span class="bad-text">${escapeHtml(f.detail || f.state)}</span>`;
    return `<tr><td>${f.node}</td><td class="num">${f.port}</td><td><code>${escapeHtml(f.command)}</code> ` +
      `<button class="copy" data-cmd="${escapeHtml(f.command)}">Copy</button></td><td>${status}</td></tr>`;
  }).join("");
  $$("#ssh-rows [data-cmd]").forEach(b => b.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(b.dataset.cmd); b.textContent = "Copied"; } catch { prompt("Copy this command:", b.dataset.cmd); }
  }));
}
$("#ssh-toggle").addEventListener("click", async () => {
  $("#ssh-toggle").disabled = true;
  $("#ssh-note").textContent = "Working...";
  await refreshSsh(!(S.ssh && S.ssh.enabled));
});

// ---------------------------------------------------------------- lab

async function act(verb) {
  if (verb === "destroy" && !confirm(`Destroy lab ${S.lab}? Running devices and their state are removed.`)) return;
  if (verb === "deploy" && S.deployed &&
      !confirm(`Lab ${S.lab} is already deployed. Deploying again rebuilds and restarts every device. Continue?`)) return;
  if (verb === "deploy" && (S.designDirty || $("#intent-text").value !== S.intentSaved)) {
    if (!confirm("You have unsaved changes. Deploy the last saved version?")) return;
  }
  const images = { ceos: $("#img-ceos").value.trim() };
  const config = $("#config-mode").value;
  storageSet("runtime", $("#runtime").value); storageSet("img-ceos", images.ceos); storageSet("config-mode", config);
  try {
    S.job = await api("POST", `/api/labs/${S.lab}/${verb}`, { runtime: $("#runtime").value, images, config });
    drawJob();
  } catch (e) {
    $("#joblog").textContent = [e.message, ...e.details.map(detailText)].join("\n");
  }
  poll();
}
$("#deploy").addEventListener("click", () => act("deploy"));
$("#destroy").addEventListener("click", () => act("destroy"));

// containerlab colours its summary table; the log is plain text
const ANSI = /\x1b\[[0-9;?]*[A-Za-z]|\[[0-9;]*m(?=[\[\u2500-\u257f│ ]|$)/g;

function drawJob() {
  const j = S.job;
  if (!j) return;
  const head = `${j.verb} on ${j.runtime}: ${j.state}${j.rc !== null && j.rc !== undefined ? ` (exit ${j.rc})` : ""}`;
  const pre = $("#joblog");
  const atBottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 8;
  pre.textContent = head + "\n\n" + j.log.join("\n").replace(ANSI, "");
  if (atBottom) pre.scrollTop = pre.scrollHeight;
}

async function poll() {
  if (!S.lab) return;
  const lab = S.lab;
  try {
    const [st, job] = await Promise.all([api("GET", `/api/labs/${lab}/status`), api("GET", `/api/labs/${lab}/job`)]);
    if (lab !== S.lab) return;
    S.status = st.nodes; S.deployed = st.deployed; S.exec = st.exec || {};
    if (job) { S.job = job; drawJob(); }
  } catch { return; }
  if (S.view === "design" && !gesture) {
    $$("#nodes .node").forEach(g => {
      const st = (S.status[g.dataset.node] || {}).state || "stopped";
      const led = g.querySelector(".led"); if (led) led.setAttribute("class", `led ${st}`);
    });
  }
  drawLab();
  if (S.view === "topology") drawTopology();
  if (S.view === "lab" && (++pollCount % 3 === 0)) refreshSsh();
}
let pollCount = 0;

function drawLab() {
  const running = S.job && S.job.state === "running";
  $("#deploy").disabled = running || !S.lab;
  $("#deploy").textContent = S.deployed ? "Redeploy" : "Deploy";
  $("#destroy").disabled = running || !S.deployed;
  const note = $("#deploy-note");
  if (S.deployed) {
    const stale = S.deployed.revision < S.revision;
    const how = S.deployed.config === "bare" ? " with no configuration (management and SSH only)" : "";
    note.textContent = `Deployed revision ${S.deployed.revision} on ${S.deployed.runtime}${how}.` +
      (stale ? ` Saved revision ${S.revision} has changes that are not deployed yet.` : "");
    note.className = "note" + (stale ? " warn" : "");
  } else {
    note.textContent = "Not deployed."; note.className = "note";
  }
  const names = nodeNames().sort(naturalCmp);
  $("#node-rows").innerHTML = names.map(n => {
    const s = S.status[n] || { state: "stopped", detail: "" };
    const cmd = S.exec && S.exec[n];
    return `<tr><td>${n}</td><td><span class="state"><i class="${s.state}"></i>${s.state}</span></td><td>${escapeHtml(s.detail || "")}</td>` +
      `<td>${cmd && s.state === "running" ? `<button class="copy" data-cmd="${escapeHtml(cmd)}">Copy command</button>` : ""}</td></tr>`;
  }).join("");
  $$("[data-cmd]").forEach(b => b.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(b.dataset.cmd); b.textContent = "Copied"; } catch { prompt("Copy this command:", b.dataset.cmd); }
  }));
  const pill = $("#lab-state");
  const states = Object.values(S.status).map(s => s.state);
  if (running) { pill.hidden = false; pill.className = "pill starting"; pill.textContent = `${S.job.verb === "deploy" ? "Deploying" : "Destroying"}`; }
  else if (S.deployed && states.length) {
    const up = states.filter(s => s === "running").length;
    pill.hidden = false;
    pill.className = "pill " + (up === states.length ? "running" : "starting");
    pill.textContent = `${up} of ${states.length} running`;
  } else if (S.job && S.job.state === "failed") { pill.hidden = false; pill.className = "pill failed"; pill.textContent = `${S.job.verb} failed`; }
  else pill.hidden = true;
}

// ---------------------------------------------------------------- new lab

function openNew() { $("#new-msg").textContent = ""; $("#new-name").value = ""; $("#new-dialog").showModal(); }
$("#new-lab").addEventListener("click", openNew);
$("#new-form").addEventListener("submit", async ev => {
  if (ev.submitter && ev.submitter.value === "cancel") return;
  ev.preventDefault();
  const name = $("#new-name").value.trim(), example = $("#new-example").value || null;
  try {
    await api("POST", "/api/labs", { name, example });
    $("#new-dialog").close();
    S.designDirty = false;
    await loadLabs(name);
  } catch (e) { setMsg($("#new-msg"), e.message, "bad"); }
});
$("#lab-select").addEventListener("change", e => e.target.value && openLab(e.target.value));

// Delete the lab in view. A deployed lab must be destroyed first, or its devices would keep
// running with nothing left in netlab to destroy them; the server refuses it too.
$("#delete-lab").addEventListener("click", async () => {
  if (!S.lab) return;
  const name = S.lab;
  if (S.deployed) {
    alert(`Lab ${name} is deployed. Destroy it on the Lab tab first, then delete it.`);
    return;
  }
  if (!confirm(`Delete lab ${name}? Its design, intent and every revision are removed. This cannot be undone.`)) return;
  try {
    await api("DELETE", `/api/labs/${name}`);
  } catch (e) {
    alert(`Could not delete ${name}: ${e.message}`);
    return;
  }
  closeAllTerms();
  S.designDirty = false; S.lab = null;
  storageSet("lab", "");
  await loadLabs(null);
});
$$(".tabs button").forEach(b => b.addEventListener("click", () => showView(b.dataset.view)));
window.addEventListener("beforeunload", ev => { if (S.designDirty) { ev.preventDefault(); ev.returnValue = ""; } });

// ---------------------------------------------------------------- theme

$("#theme").value = document.documentElement.dataset.theme || "light";
$("#theme").addEventListener("change", e => {
  document.documentElement.dataset.theme = e.target.value;
  storageSet("theme", e.target.value);
  S.terms.forEach(t => t.term.applyTheme());
});

boot().catch(e => { const b = $("#banner"); b.hidden = false; b.textContent = `Can't reach the netlab API: ${e.message}`; });


// ---------------------------------------------------------------- guides
// One dialog; each tab's guide lives in help/<tab>.html. Examples get a Copy button that fills
// in this lab's name. F1 or the Guide button opens the guide for the tab in view.
const GUIDES = { design: "Design guide", intent: "Intent guide", render: "Configs guide",
                 lab: "Lab guide", topology: "Topology guide" };
const guideCache = {};
let guideShown = null;

function intentKind() {
  const t = $("#intent-text").value;
  if (/^\s{2,}branch:/m.test(t)) return "h-branch";
  if (/^\s{2,}campus:/m.test(t)) return "h-campus";
  if (/^\s{2,}pools:/m.test(t)) return "h-fabric";
  return "h-basics";
}

async function openHelp(tab = S.view, section) {
  if (!GUIDES[tab]) tab = "design";
  const dlg = $("#help"), box = $("#help-content");
  $("#help-title").textContent = GUIDES[tab];
  if (!dlg.open) dlg.showModal();
  if (guideShown !== tab) {
    try {
      if (!guideCache[tab]) {
        const r = await fetch(`help/${tab}.html`, { cache: "no-cache" });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        guideCache[tab] = await r.text();
      }
      box.innerHTML = guideCache[tab];
      guideShown = tab;
      box.querySelectorAll("pre[data-example]").forEach(pre => {
        const b = document.createElement("button");
        b.className = "copy ghost"; b.textContent = "Copy";
        b.title = "Copy this example, with design set to this lab";
        b.addEventListener("click", async () => {
          const text = pre.firstChild.textContent.replace(/\bmylab\b/g, S.lab || "mylab");
          try { await navigator.clipboard.writeText(text); b.textContent = "Copied"; }
          catch { b.textContent = "Select and copy"; }
          setTimeout(() => { b.textContent = "Copy"; }, 1600);
        });
        pre.append(b);
      });
      box.querySelectorAll(".help-nav a").forEach(a => a.addEventListener("click", e => {
        e.preventDefault(); showHelpSection(a.getAttribute("href").slice(1));
      }));
    } catch (err) {
      guideShown = null;
      box.innerHTML = `<p class="hint">The guide could not be loaded (${err.message}). docs/USER-GUIDE.md covers the same ground.</p>`;
      return;
    }
  }
  const first = box.querySelector(".help-nav a");
  showHelpSection(section || (tab === "intent" ? intentKind() : first && first.getAttribute("href").slice(1)));
}

function showHelpSection(id) {
  const box = $("#help-content"), el = id && box.querySelector(`#${id}`);
  if (el) el.scrollIntoView({ block: "start" });
  box.querySelectorAll(".help-nav a").forEach(a => a.classList.toggle("on", a.getAttribute("href") === `#${id}`));
}

$("#help-btn").addEventListener("click", () => openHelp());
$("#intent-help-btn").addEventListener("click", () => openHelp("intent"));
$("#intent-help-side").addEventListener("click", () => openHelp("intent"));
$("#help-close").addEventListener("click", () => $("#help").close());
$("#help").addEventListener("click", e => { if (e.target.id === "help") e.target.close(); });
document.addEventListener("keydown", e => {
  if (e.key === "F1") { e.preventDefault(); openHelp(); }
});
