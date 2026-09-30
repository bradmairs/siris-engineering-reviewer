"use strict";

const SEVS = [
  ["critical", "Critical"], ["major", "Major"], ["check", "Check"],
  ["optimisation", "Optimisation"], ["info", "Information"],
];
const LOCATIONS = ["road", "nature_strip", "easement", "open_space"];
const $ = (sel, el = document) => el.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (v, nd = 3) => (v === null || v === undefined ? "—" : typeof v === "number" ? v.toFixed(nd) : esc(v));

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch (_) { /* not json */ }
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return res.headers.get("content-type")?.includes("json") ? res.json() : res;
}

const state = { profiles: [], review: null, selected: null, filter: new Set(SEVS.map((s) => s[0])), tab: "findings", poll: null, evIndex: 0 };

// ---------------------------------------------------------------- sidebar
async function loadHealth() {
  try {
    const h = await api("/api/health");
    $("#health").textContent = h.llm_provider === "none"
      ? "AI review off (deterministic checks only)"
      : `AI: ${h.llm_provider} ${h.llm_model || ""} ${h.llm_available ? "✓" : "— not configured"}`;
  } catch (e) { $("#health").textContent = "server unreachable"; }
}

async function loadList() {
  const list = await api("/api/reviews");
  const current = state.review?.id;
  $("#review-list").innerHTML = list.map((r) => `
    <li><a href="#/review/${r.id}" class="${r.id === current ? "active" : ""}">
      ${esc(r.name)}
      <div class="meta">${esc(r.created.slice(0, 16).replace("T", " "))} · ${r.status === "done"
        ? SEVS.slice(0, 3).map(([k]) => `<span class="sev ${k}">${r.counts[k]}</span>`).join(" ")
        : esc(r.status)}</div>
    </a></li>`).join("") || `<li class="muted small">No reviews yet</li>`;
}

// ---------------------------------------------------------------- new review
async function showNew() {
  stopPoll();
  state.review = null;
  const view = $("#view");
  view.replaceChildren($("#tpl-new").content.cloneNode(true));
  if (!state.profiles.length) state.profiles = await api("/api/profiles");
  const sel = $("#profile-select");
  sel.innerHTML = state.profiles.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}${p.source === "archive" ? " (Archive)" : ""}</option>`).join("");
  const desc = () => { $("#profile-desc").textContent = state.profiles.find((p) => p.id === sel.value)?.description || ""; };
  sel.onchange = desc; desc();
  const done = (await api("/api/reviews")).filter((r) => r.status === "done");
  $("#compare-select").innerHTML += done.map((r) => `<option value="${esc(r.id)}">${esc(r.name)} · ${esc(r.created.slice(0, 10))}</option>`).join("");

  const drop = $("#drop"), input = drop.querySelector("input");
  const showFiles = () => { $("#file-names").innerHTML = [...input.files].map((f) => `<li>${esc(f.name)}</li>`).join(""); };
  input.onchange = showFiles;
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); input.files = e.dataTransfer.files; showFiles(); };

  $("#new-form").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target, fd = new FormData();
    fd.append("name", f.name.value);
    fd.append("profile", f.profile.value);
    fd.append("notes", f.notes.value);
    fd.append("use_ai", f.use_ai.checked);
    fd.append("use_vision", f.use_vision.checked);
    fd.append("compare_to", f.compare_to.value);
    for (const file of input.files) fd.append("files", file);
    const btn = f.querySelector("button"); btn.disabled = true; btn.textContent = "Uploading…";
    try {
      const { id } = await api("/api/reviews", { method: "POST", body: fd });
      location.hash = `#/review/${id}`;
    } catch (err) { $("#new-error").textContent = err.message; btn.disabled = false; btn.textContent = "Start review"; }
  };
}

// ---------------------------------------------------------------- review
function stopPoll() { if (state.poll) { clearTimeout(state.poll); state.poll = null; } }

async function showReview(id) {
  stopPoll();
  let r;
  try { r = await api(`/api/reviews/${id}`); } catch (e) { $("#view").innerHTML = `<p class="error">${esc(e.message)}</p>`; return; }
  const changed = state.review?.id !== id;
  state.review = r;
  if (changed) { state.selected = null; state.tab = "findings"; }
  if (!state.profiles.length) state.profiles = await api("/api/profiles");
  renderReview();
  loadList();
  if (r.status === "queued" || r.status === "running") state.poll = setTimeout(() => showReview(id), 2000);
}

function renderReview() {
  const r = state.review;
  const busy = r.status === "queued" || r.status === "running";
  const statusLine = busy ? `⏳ ${esc(r.progress || r.status)}…`
    : r.status === "error" ? `<span class="error">Review failed: ${esc(r.error)}</span>`
    : `${r.findings.length} findings · ${r.project.sheets.length} sheets · profile <b>${esc(profileName(r.settings.profile))}</b>${r.has_manual_model ? " · <b>using corrected model</b>" : ""}`;
  $("#view").innerHTML = `
    <div class="review-head">
      <div><h2>${esc(r.project.name)}</h2><div class="status muted">${statusLine}</div></div>
      <div class="toolbar">
        <a class="btn" href="/api/reviews/${r.id}/report.html" target="_blank">Report</a>
        <a class="btn" href="/api/reviews/${r.id}/markup.pdf" target="_blank">Marked-up PDF</a>
        <button class="btn" id="rerun" ${busy ? "disabled" : ""}>Re-run</button>
        <button class="btn" id="delete">Delete</button>
      </div>
    </div>
    ${r.status === "done" ? `
      <div class="chips">${SEVS.map(([k, label]) => `
        <div class="chip ${state.filter.has(k) ? "" : "off"}" data-sev="${k}"><b>${r.counts[k]}</b><span class="sev ${k}">${label}</span></div>`).join("")}
      </div>
      ${r.summary ? `<div class="summary">${esc(r.summary)}</div>` : ""}
      ${r.ai_status ? `<p class="muted small">${esc(r.ai_status)}</p>` : ""}` : ""}
    <div class="tabs">
      ${[["findings", "Findings"], ...(r.comparison ? [["changes", "Changes"]] : []), ["model", "Design model"], ["settings", "Settings & context"]].map(([k, l]) =>
        `<button data-tab="${k}" class="${state.tab === k ? "active" : ""}">${l}</button>`).join("")}
    </div>
    <div id="tab"></div>`;
  $("#rerun").onclick = () => rerun({});
  $("#delete").onclick = async () => {
    if (!confirm("Delete this review and its uploaded drawings?")) return;
    await api(`/api/reviews/${r.id}`, { method: "DELETE" });
    location.hash = "#/new"; loadList();
  };
  document.querySelectorAll(".chip[data-sev]").forEach((c) => c.onclick = () => {
    const k = c.dataset.sev; state.filter.has(k) ? state.filter.delete(k) : state.filter.add(k); renderReview();
  });
  document.querySelectorAll(".tabs button").forEach((b) => b.onclick = () => { state.tab = b.dataset.tab; renderReview(); });
  if (state.tab === "changes" && !r.comparison) state.tab = "findings";
  ({ findings: renderFindings, changes: renderChanges, model: renderModel, settings: renderSettings })[state.tab]();
}

function profileName(id) { return state.profiles.find((p) => p.id === id)?.name || id; }

async function rerun(update) {
  try {
    await api(`/api/reviews/${state.review.id}/rerun`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(update) });
    showReview(state.review.id);
  } catch (e) { alert(e.message); }
}

// ---------------------------------------------------------------- findings tab
function renderFindings() {
  const r = state.review;
  const list = r.findings.filter((f) => state.filter.has(f.severity));
  if (!state.selected && list.length) state.selected = list[0].id;
  $("#tab").innerHTML = `
    <div class="split">
      <div class="findings">${list.map((f) => `
        <div class="finding ${f.id === state.selected ? "active" : ""} ${f.disposition}" data-id="${esc(f.id)}">
          <div><span class="sev ${f.severity}">${f.severity}</span> <span class="fid">${esc(f.id)}</span>
            ${f.origin === "ai" ? '<span class="badge">AI</span>' : ""}
            ${f.disposition !== "open" ? `<span class="badge">${f.disposition}</span>` : ""}</div>
          <div class="t">${esc(f.title)}</div>
          <div class="s">${esc(f.subject)}</div>
        </div>`).join("") || `<p class="muted">${r.status === "done" ? "No findings in the selected categories." : ""}</p>`}
      </div>
      <div class="detail card" id="detail"></div>
    </div>`;
  document.querySelectorAll(".finding").forEach((el) => el.onclick = () => { state.selected = el.dataset.id; state.evIndex = 0; renderFindings(); });
  renderDetail();
}

function renderDetail() {
  const r = state.review;
  const f = r.findings.find((x) => x.id === state.selected);
  const el = $("#detail");
  if (!f) { el.innerHTML = `<p class="muted">Select a finding.</p>`; return; }
  const req = f.requirement;
  el.innerHTML = `
    <div><span class="sev ${f.severity}">${f.severity}</span> <span class="fid">${esc(f.id)}</span> · confidence ${esc(f.confidence)}
      ${f.origin === "ai" ? '<span class="badge">AI finding</span>' : '<span class="badge">calculated</span>'}</div>
    <h2 style="margin-top:6px">${esc(f.title)}</h2>
    <p>${esc(f.summary)}</p>
    <dl class="why">
      ${f.evidence.length ? `<dt>Drawing evidence</dt><dd>${f.evidence.map((e, i) => `<div><span class="ev" data-ev="${i}">${esc(evLabel(e))}</span>${e.text ? `: “${esc(e.text)}”` : ""}</div>`).join("")}</dd>` : ""}
      ${Object.keys(f.values || {}).length ? `<dt>Extracted values</dt><dd>${Object.entries(f.values).map(([k, v]) => `${esc(k)} = <b>${esc(v)}</b>`).join(" · ")}</dd>` : ""}
      ${f.calculation ? `<dt>Calculation</dt><dd><pre>${esc(f.calculation)}</pre></dd>` : ""}
      ${req ? `<dt>Requirement</dt><dd>${esc(req.description)}${req.value !== null && req.value !== undefined && typeof req.value !== "object" ? `: <b>${esc(req.value)}</b>` : ""}
        ${req.document ? `<div class="muted small">${esc(req.document)}${req.clause ? `, clause ${esc(req.clause)}` : ""}</div>` : ""}
        ${req.verified ? "" : '<span class="badge warn">rule value unverified</span>'}</dd>` : ""}
      ${f.reasoning ? `<dt>Reasoning</dt><dd>${esc(f.reasoning)}</dd>` : ""}
      ${f.action ? `<dt>Recommended action</dt><dd>${esc(f.action)}</dd>` : ""}
      ${f.disposition_note ? `<dt>Your note</dt><dd>${esc(f.disposition_note)}</dd>` : ""}
    </dl>
    <div class="toolbar" style="margin-top:12px">
      <button class="btn small" data-disp="accepted">Accept (will fix)</button>
      <button class="btn small" data-disp="dismissed">Dismiss…</button>
      ${f.disposition !== "open" ? '<button class="btn small" data-disp="open">Reopen</button>' : ""}
      <button class="btn small" id="add-context">Add context & re-run…</button>
    </div>
    <div class="viewer" id="viewer"></div>`;
  el.querySelectorAll("[data-disp]").forEach((b) => b.onclick = () => setDisposition(f, b.dataset.disp));
  el.querySelectorAll("[data-ev]").forEach((s) => s.onclick = () => { state.evIndex = +s.dataset.ev; showEvidence(f); });
  $("#add-context").onclick = () => {
    const note = prompt(`Context for the reviewer about ${f.subject} (e.g. "that rule does not apply because…"). It is saved with the review and used on re-run.`);
    if (note) rerun({ context_notes: [...state.review.settings.context_notes, `${f.subject}: ${note}`] });
  };
  showEvidence(f);
}

function evLabel(e) {
  const where = e.sheet || e.file || "?";
  return `${where}${e.page !== null && e.page !== undefined ? ` p${e.page + 1}` : ""} (${(e.source || "").replace("_", " ")})`;
}

function showEvidence(f) {
  const viewer = $("#viewer");
  const withPage = f.evidence.filter((e) => e.file_index !== null && e.page !== null && e.file_index !== undefined);
  if (!withPage.length) { viewer.style.display = "none"; return; }
  const ev = f.evidence[state.evIndex]?.file_index !== null && f.evidence[state.evIndex]?.file_index !== undefined ? f.evidence[state.evIndex] : withPage[0];
  const dpi = 100;
  const scale = dpi / 72;
  viewer.style.display = "block";
  viewer.innerHTML = `<img src="/api/reviews/${state.review.id}/page/${ev.file_index}/${ev.page}.png?dpi=${dpi}" alt="sheet">`;
  const boxes = f.evidence.filter((e) => e.bbox && e.file_index === ev.file_index && e.page === ev.page);
  const img = viewer.querySelector("img");
  img.onload = () => {
    for (const e of boxes) {
      const [x0, y0, x1, y1] = e.bbox;
      const b = document.createElement("div");
      b.className = "box";
      Object.assign(b.style, { left: `${(x0 - 4) * scale}px`, top: `${(y0 - 4) * scale}px`, width: `${(x1 - x0 + 8) * scale}px`, height: `${(y1 - y0 + 8) * scale}px` });
      viewer.appendChild(b);
    }
    const target = ev.bbox ? ev : boxes[0];
    if (target?.bbox) {
      viewer.scrollLeft = Math.max(0, target.bbox[0] * scale - viewer.clientWidth / 2);
      viewer.scrollTop = Math.max(0, target.bbox[1] * scale - viewer.clientHeight / 2);
    }
  };
}

async function setDisposition(f, status) {
  let note = null;
  if (status === "dismissed") {
    note = prompt("Why is this not an issue? (saved with the review, and remembered on re-run)");
    if (note === null) return;
  }
  await api(`/api/reviews/${state.review.id}/findings/${encodeURIComponent(f.id)}/disposition`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status, note }),
  });
  showReview(state.review.id);
}

// ---------------------------------------------------------------- model tab
function renderModel() {
  const r = state.review, net = r.project.network, ov = r.settings.pipe_overrides || {};
  const structs = Object.values(net.structures);
  $("#tab").innerHTML = `
    <div class="card">
      <p class="muted small">This is what the reviewer read from the drawings. Set each pipe's location (drives the cover rule) and design flow (enables capacity checks), then re-run.
        For anything else that is wrong, download the model JSON, correct it and upload it.</p>
      <div class="toolbar">
        <a class="btn small" href="/api/reviews/${r.id}/model">Download model JSON</a>
        <label class="btn small" style="margin:0">Upload corrected model<input type="file" id="model-upload" accept="application/json" hidden></label>
        ${r.has_manual_model ? '<button class="btn small" id="model-reset">Discard corrected model</button>' : ""}
        <button class="btn small primary" id="save-overrides">Save pipe settings & re-run</button>
      </div>
    </div>
    <div class="card table-wrap"><h2>Pipes</h2><table>
      <tr><th>Pipe</th><th>DN</th><th>Mat.</th><th>Cl.</th><th>Grade stated</th><th>Grade levels</th><th>Length</th><th>US IL</th><th>DS IL</th><th>Location</th><th>Q design (L/s)</th></tr>
      ${net.pipes.map((p) => {
        const o = ov[p.id] || {};
        const loc = o.location || p.location;
        const q = o.design_flow_m3s ?? p.design_flow_m3s;
        const calc = p.us_invert !== null && p.ds_invert !== null && p.length_m ? (p.us_invert - p.ds_invert) / p.length_m * 100 : null;
        return `<tr data-pipe="${esc(p.id)}"><td>${esc(p.id)}</td><td>${p.diameter_mm ?? "—"}</td><td>${esc(p.material ?? "—")}</td><td>${esc(p.pipe_class ?? "—")}</td>
          <td>${fmt(p.grade_pct, 2)}</td><td>${fmt(calc, 2)}</td><td>${fmt(p.length_m, 2)}</td><td>${fmt(p.us_invert)}</td><td>${fmt(p.ds_invert)}</td>
          <td><select data-k="location">${LOCATIONS.map((l) => `<option ${l === loc ? "selected" : ""}>${l}</option>`).join("")}</select></td>
          <td><input type="number" step="1" min="0" data-k="q" value="${q ? Math.round(q * 1000) : ""}"></td></tr>`;
      }).join("")}
    </table></div>
    <div class="card table-wrap"><h2>Structures</h2><table>
      <tr><th>Structure</th><th>Type</th><th>Status</th><th>Surface</th><th>IL in</th><th>IL out</th><th>Depth stated</th><th>Chainage</th><th>HGL</th></tr>
      ${structs.map((s) => `<tr><td>${esc(s.label)}</td><td>${esc(s.kind)}</td><td>${esc(s.status)}</td><td>${fmt(s.surface_level)}</td><td>${fmt(s.invert_in)}</td><td>${fmt(s.invert_out)}</td><td>${fmt(s.depth, 2)}</td><td>${fmt(s.chainage, 2)}</td><td>${fmt(s.hgl)}</td></tr>`).join("")}
    </table></div>
    ${r.project.extraction_warnings.length ? `<div class="card"><h2>Extraction warnings</h2><ul>${r.project.extraction_warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></div>` : ""}
    <div class="card table-wrap"><h2>Sheets</h2><table><tr><th>Drawing</th><th>Title</th><th>Rev</th><th>Type</th><th>File</th></tr>
      ${r.project.sheets.map((s) => `<tr><td>${esc(s.number ?? "—")}</td><td>${esc(s.title ?? "—")}</td><td>${esc(s.revision ?? "—")}</td><td>${esc(s.kind)}</td><td>${esc(s.file)} p${s.page + 1}</td></tr>`).join("")}
    </table></div>`;
  $("#save-overrides").onclick = () => {
    const out = {};
    document.querySelectorAll("tr[data-pipe]").forEach((tr) => {
      const loc = tr.querySelector('[data-k="location"]').value;
      const q = tr.querySelector('[data-k="q"]').value;
      out[tr.dataset.pipe] = { location: loc, ...(q !== "" ? { design_flow_m3s: +q / 1000 } : {}) };
    });
    rerun({ pipe_overrides: out });
  };
  $("#model-upload").onchange = async (e) => {
    const file = e.target.files[0]; if (!file) return;
    try {
      await api(`/api/reviews/${r.id}/model`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: await file.text() });
      showReview(r.id);
    } catch (err) { alert(`Model rejected: ${err.message}`); }
  };
  const reset = $("#model-reset");
  if (reset) reset.onclick = async () => { await api(`/api/reviews/${r.id}/model`, { method: "DELETE" }); showReview(r.id); };
}

// ---------------------------------------------------------------- settings tab
// ---------------------------------------------------------------- changes tab
function renderChanges() {
  const c = state.review.comparison;
  const list = (items, empty) => items.length
    ? `<ul class="plain">${items.map((f) => `<li><span class="sev ${f.severity}">${f.severity}</span> <b>${esc(f.title)}</b> <span class="muted">— ${esc(f.subject)}</span><div class="small muted">${esc(f.summary)}</div></li>`).join("")}</ul>`
    : `<p class="muted small">${empty}</p>`;
  const fmtv = (v) => (v === null || v === undefined ? "—" : typeof v === "number" ? String(Math.round(v * 1000) / 1000) : esc(v));
  $("#tab").innerHTML = `
    <div class="card"><p>Compared with <a href="#/review/${esc(c.previous_id)}">${esc(c.previous_name)}</a>
      <span class="muted small">(${esc(c.previous_created.slice(0, 16).replace("T", " "))})</span>.
      Findings are matched by check and subject, so IDs may differ between the two reviews.</p>
      ${c.revisions.length ? `<p class="small">${c.revisions.map((x) => `${esc(x.item)}: rev ${esc(x.before ?? "?")} → <b>${esc(x.after ?? "?")}</b>`).join(" · ")}</p>` : ""}</div>
    <div class="card"><h2>Resolved (${c.resolved.length})</h2>${list(c.resolved, "Nothing from the earlier review has been resolved.")}</div>
    <div class="card"><h2>New (${c.new.length})</h2>${list(c.new, "No new findings.")}</div>
    <div class="card"><h2>Still open (${c.persisting.length})</h2>${list(c.persisting, "None.")}</div>
    <div class="card table-wrap"><h2>Design values changed (${c.value_changes.length})</h2>
      ${c.value_changes.length ? `<table><tr><th>Item</th><th>Value</th><th>Before</th><th>After</th></tr>
        ${c.value_changes.map((v) => `<tr><td>${esc(v.item)}</td><td>${esc(v.field)}</td><td>${fmtv(v.before)}</td><td>${fmtv(v.after)}</td></tr>`).join("")}</table>`
        : `<p class="muted small">No extracted design values changed.</p>`}
      ${c.added.length ? `<p class="small">Added: ${c.added.map(esc).join(", ")}</p>` : ""}
      ${c.removed.length ? `<p class="small">Removed: ${c.removed.map(esc).join(", ")}</p>` : ""}
    </div>`;
}

function renderSettings() {
  const s = state.review.settings;
  $("#tab").innerHTML = `
    <div class="card narrow">
      <label>Standards profile <select id="s-profile">${state.profiles.map((p) => `<option value="${esc(p.id)}" ${p.id === s.profile ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></label>
      <label>Context notes for the reviewer <span class="muted small">(one per line — e.g. why a rule does not apply)</span>
        <textarea id="s-notes" rows="6">${esc(s.context_notes.join("\n"))}</textarea></label>
      <div class="row">
        <label class="check"><input type="checkbox" id="s-ai" ${s.use_ai ? "checked" : ""}> AI review</label>
        <label class="check"><input type="checkbox" id="s-vision" ${s.use_vision_extraction ? "checked" : ""}> Vision extraction on every sheet</label>
      </div>
      <label>Compare with an earlier review <select id="s-compare"><option value="">— none —</option></select></label>
      <p class="muted small">${Object.keys(s.dispositions).length} saved finding disposition(s) will be re-applied on re-run.</p>
      <button class="btn primary" id="s-save">Save & re-run</button>
    </div>`;
  $("#s-save").onclick = () => rerun({
    profile: $("#s-profile").value,
    context_notes: $("#s-notes").value.split("\n").map((x) => x.trim()).filter(Boolean),
    use_ai: $("#s-ai").checked,
    use_vision_extraction: $("#s-vision").checked,
    // only once the list has loaded, so saving early doesn't clear an existing comparison
    ...($("#s-compare").dataset.loaded ? { compare_to: $("#s-compare").value } : {}),
  });
  api("/api/reviews").then((all) => {
    $("#s-compare").dataset.loaded = "1";
    $("#s-compare").innerHTML += all.filter((r) => r.status === "done" && r.id !== state.review.id)
      .map((r) => `<option value="${esc(r.id)}" ${r.id === s.compare_to ? "selected" : ""}>${esc(r.name)} · ${esc(r.created.slice(0, 10))}</option>`).join("");
  });
}

// ---------------------------------------------------------------- routing
function route() {
  const m = location.hash.match(/^#\/review\/([0-9a-f]{12})/);
  if (m) showReview(m[1]); else showNew();
  loadList();
}
window.addEventListener("hashchange", route);
loadHealth();
route();
