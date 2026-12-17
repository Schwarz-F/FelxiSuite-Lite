/* =========================================================================
   ReportLab Document Designer – Oberfläche (Vanilla JS, kein Build)
   Alles hängt am JSON-Spec: Palette/Inspektor kommen dynamisch aus
   GET /api/registry, Rendering/Code/Doku laufen über die API.
   ========================================================================= */
"use strict";

/* ------------------------------------------------------------ Zustand */

const S = {
  spec: null,          // Dokument-Spezifikation (JSON)
  registry: null,      // Katalog Elemente/Stile/Icons
  sel: null,           // ausgewählte Node-ID ("deco:…", "d1:…" für Deko)
  selKind: null,       // story | deco | page | style
  selDecoGroup: null,  // all | first | later
  styleName: null,     // aktiver Stil im Stil-Reiter
  history: [],
  future: [],
  zoom: 0.92,
  showDeco: true,
  showBounds: true,
  dirty: false,
  previewURL: null,
  sortware: null,
  sortwareDemo: null,
  sortwareFields: [],
  documentMode: false,
  pdfExact: false,
  documentRevision: 0,
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/* ------------------------------------------------------------- Hilfen */

function clone(v) { return JSON.parse(JSON.stringify(v)); }
function uid(prefix = "n") {
  return prefix + Math.random().toString(36).slice(2, 8) + Date.now().toString(36).slice(-3);
}
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function icon(name, cls = "ico") {
  return `<svg class="${cls}"><use href="#${name}"></use></svg>`;
}
function elIcon(desc) {
  // Icon-Pfad aus dem Registry-Katalog (24×24, Linien-Set)
  const path = (S.registry?.icons || {})[desc?.icon] || '<rect x="4" y="6" width="16" height="12"/>';
  return `<svg class="ico" viewBox="0 0 24 24">${path}</svg>`;
}
function typeDesc(type) {
  const r = S.registry;
  if (!r) return null;
  return r.elements.find(e => e.type === type) ||
         r.decorations.find(e => e.type === type) || null;
}
let livePdfTimer = null;
function scheduleLivePdf() {
  // Schnelle ReportLab-Vorschau nur bei sichtbarem Vorschau-Reiter.
  if (!S.sortware || $("#pane-preview")?.hidden) return;
  clearTimeout(livePdfTimer);
  // Nur im eigenständigen Designer-Prozess, nicht beim Sortware-Start.
  livePdfTimer = setTimeout(() => buildPreview(false), 90);
}
function setDirty(v = true) {
  S.dirty = v;
  if (v) scheduleLivePdf();
  $("#statSave").textContent = v ? "ungespeicherte Änderungen" : "bereit";
  syncTitle();
}

/**
 * Fenstertitel: Dokumentname plus Änderungsmarkierung.
 * Die Desktop-Shell (PySide6) übernimmt ``document.title`` als Fenstertitel
 * und liest die Marke „●“ als Hinweis auf ungespeicherte Änderungen.
 */
function syncTitle() {
  const name = (S.spec && S.spec.name) || "Ohne Namen";
  document.title = `${name}${S.documentNumber ? " · " + S.documentNumber : ""}${S.dirty ? " ●" : ""} – ${S.documentMode ? "Sortware Dokumenteditor" : "ReportLab Document Designer"}`;
}

let toastTimer = null;
function toast(msg, kind = "ok") {
  const t = $("#toast");
  t.className = "toast" + (kind === "ok" ? "" : " " + kind);
  t.innerHTML = icon(kind === "err" ? "i-warn" : kind === "warn" ? "i-warn" : "i-check") +
                `<span>${esc(msg)}</span>`;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 4200);
}

function busy(state) {
  document.body.style.cursor = state ? "progress" : "";
  $("#statSave").textContent = state ? "arbeitet …" : ($("#statSave").textContent === "arbeitet …" ? "bereit" : $("#statSave").textContent);
}

/* -------------------------------------------------------------- History */

function snapshot() {
  S.history.push(JSON.stringify(S.spec));
  if (S.history.length > 80) S.history.shift();
  S.future.length = 0;
  setDirty(true);
}
function undo() {
  if (!S.history.length) return;
  S.future.push(JSON.stringify(S.spec));
  S.spec = JSON.parse(S.history.pop());
  S.sel = null;
  renderAll();
}
function redo() {
  if (!S.future.length) return;
  S.history.push(JSON.stringify(S.spec));
  S.spec = JSON.parse(S.future.pop());
  S.sel = null;
  renderAll();
}

/* ---------------------------------------------------------------- API */

async function api(path, body) {
  const token = new URLSearchParams(location.search).get("sortware_token");
  const headers = token ? { "X-Sortware-Token": token } : {};
  const opt = body ? { method: "POST", headers: { ...headers, "Content-Type": "application/json" },
                       body: JSON.stringify(body) } : { headers };
  const res = await fetch(path, opt);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch (e) { /* egal */ }
    throw new Error(detail);
  }
  return res;
}

async function apiJson(path, body) { return (await api(path, body)).json(); }

async function postBlob(path, body) {
  const res = await api(path, body);
  return { blob: await res.blob(), pages: res.headers.get("x-page-count") };
}

function download(filename, data, mime) {
  const url = URL.createObjectURL(data instanceof Blob ? data : new Blob([data], { type: mime }));
  const a = document.createElement("a");
  a.href = url; a.download = filename;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast("In die Zwischenablage kopiert."); }
  catch (e) {
    const ta = document.createElement("textarea");
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand("copy"); ta.remove();
    toast("In die Zwischenablage kopiert.");
  }
}

/* --------------------------------------------------------- Baumzugriff */

function findNode(id, nodes = S.spec.story) {
  for (const n of nodes) {
    if (n.id === id) return { node: n, list: nodes, index: nodes.indexOf(n), parent: null };
    const hit = findIn(n, id);
    if (hit) return hit;
  }
  return null;
}
function findIn(node, id, parent = null) {
  for (const n of node.children || []) {
    if (n.id === id) return { node: n, list: node.children, index: node.children.indexOf(n), parent: node };
    const hit = findIn(n, id, n);
    if (hit) return hit;
  }
  return null;
}
function findDeco(id) {
  for (const [group, list] of S.spec.decorations ? Object.entries(S.spec.decorations) : []) {
    const hit = findNodeInList(list, id);
    if (hit) return { ...hit, group, list };
  }
  return null;
}
function findNodeInList(list, id) {
  for (const n of list) {
    if (n.id === id) return { node: n, list, index: list.indexOf(n) };
    const hit = findNodeInList(n.children || [], id);
    if (hit) return hit;
  }
  return null;
}
function walkNodes(nodes, fn, depth = 0, parent = null) {
  nodes.forEach((n, i) => { fn(n, depth, parent, i); walkNodes(n.children || [], fn, depth + 1, n); });
}
function countNodes() { let c = 0; walkNodes(S.spec.story, () => c++); return c; }

function selection() {
  if (!S.sel) return null;
  if (S.selKind === "deco") {
    const hit = findDeco(S.sel);
    if (!hit) return null;
    return { kind: "deco", group: hit.group, ...hit };
  }
  const hit = findNode(S.sel);
  return hit ? { kind: "story", ...hit } : null;
}

/* ------------------------------------------------- Formular-Fabrik
   Baut Eingabefelder aus den Prop-Deskriptoren des Katalogs.
   type: text textarea number bool select color length font style file
         json items tabledata commands code lengthlist shapes
   ------------------------------------------------------------ */

function propField(p, value, onChange, opts = {}) {
  const wrap = document.createElement("div");
  wrap.className = "field";
  wrap.dataset.propKey=p.key;
  const id = "f_" + Math.random().toString(36).slice(2, 8);

  const label = document.createElement("label");
  label.setAttribute("for", id);
  label.textContent = p.label || p.key;
  wrap.appendChild(label);

  const commit = (v, immediate = false) => { onChange(p.key, v, immediate); };

  let input = null;
  switch (p.type) {
    case "bool": {
      const lab = document.createElement("label");
      lab.className = "check";
      input = document.createElement("input");
      input.type = "checkbox";
      input.checked = value === true || value === "true";
      input.id = id;
      input.addEventListener("change", () => commit(input.checked, true));
      const span = document.createElement("span");
      span.textContent = input.checked ? "ja" : "nein";
      input.addEventListener("change", () => { span.textContent = input.checked ? "ja" : "nein"; });
      lab.append(input, span);
      wrap.appendChild(lab);
      return wrap;
    }
    case "select": {
      input = document.createElement("select");
      input.className = "select"; input.id = id;
      (p.options || []).forEach(o => {
        const opt = document.createElement("option");
        opt.value = String(o.value);
        opt.textContent = o.label ?? o.value;
        if (String(o.value) === String(value ?? p.default ?? "")) opt.selected = true;
        input.appendChild(opt);
      });
      if (value === undefined || value === null || value === "") {
        const def = (p.options || []).find(o => String(o.value) === String(p.default ?? ""));
        if (def) input.value = String(def.value);
      }
      input.addEventListener("change", () => {
        let v = input.value;
        const orig = (p.options || []).find(o => String(o.value) === v);
        if (orig && typeof orig.value === "number") v = Number(v);
        if (orig && typeof orig.value === "boolean") v = orig.value;
        if (orig && orig.value === -1) v = -1;
        commit(v, true);
      });
      break;
    }
    case "number": {
      input = document.createElement("input");
      input.type = "number"; input.className = "input"; input.id = id;
      input.value = value ?? "";
      if (p.min !== undefined) input.min = p.min;
      if (p.max !== undefined) input.max = p.max;
      if (p.step !== undefined) input.step = p.step;
      input.addEventListener("input", () => commit(input.value === "" ? "" : Number(input.value)));
      input.addEventListener("change", () => commit(input.value === "" ? "" : Number(input.value), true));
      break;
    }
    case "color": {
      const row = document.createElement("div");
      row.className = "row gap";
      input = document.createElement("input");
      input.type = "color"; input.className = "input"; input.id = id;
      const hex = /^#[0-9a-fA-F]{6}$/.test(value || "") ? value : "#000000";
      input.value = hex;
      const txt = document.createElement("input");
      txt.type = "text"; txt.className = "input mono";
      txt.value = value ?? "";
      txt.placeholder = p.default || "leer";
      input.addEventListener("input", () => { txt.value = input.value; commit(input.value, true); });
      txt.addEventListener("input", () => commit(txt.value));
      txt.addEventListener("change", () => commit(txt.value, true));
      row.append(input, txt);
      wrap.appendChild(row);
      if (p.help) wrap.appendChild(helpNode(p));
      return wrap;
    }
    case "boolx": break;
    case "code": case "textarea": {
      input = document.createElement("textarea");
      input.className = "textarea" + (p.type === "code" ? " code" : "");
      input.id = id;
      input.rows = p.rows || 5;
      input.value = value ?? "";
      input.spellcheck = false;
      input.addEventListener("input", () => commit(input.value));
      input.addEventListener("change", () => commit(input.value, true));
      break;
    }
    case "items": {
      const box = document.createElement("div");
      box.className = "list-editor";
      const arr = Array.isArray(value) ? value.slice() : (Array.isArray(p.default) ? p.default.slice() : []);
      const redraw = () => {
        box.innerHTML = "";
        arr.forEach((item, i) => {
          const row = document.createElement("div");
          row.className = "list-item";
          const inp = document.createElement("input");
          inp.className = "input"; inp.value = item; inp.placeholder = "Eintrag " + (i + 1);
          inp.addEventListener("input", () => { arr[i] = inp.value; commit(arr.slice()); });
          inp.addEventListener("change", () => commit(arr.slice(), true));
          const del = document.createElement("button");
          del.className = "btn ghost icon"; del.type = "button";
          del.innerHTML = icon("i-trash");
          del.title = "Punkt entfernen";
          del.addEventListener("click", () => { arr.splice(i, 1); commit(arr.slice(), true); redraw(); });
          row.append(inp, del);
          box.appendChild(row);
        });
      };
      redraw();
      const add = document.createElement("button");
      add.className = "btn ghost small"; add.type = "button";
      add.innerHTML = icon("i-plus") + "Punkt";
      add.addEventListener("click", () => { arr.push(""); commit(arr.slice(), true); redraw(); });
      wrap.appendChild(box); wrap.appendChild(add);
      if (p.help) wrap.appendChild(helpNode(p));
      return wrap;
    }
    case "lengthlist": {
      input = document.createElement("input");
      input.className = "input mono"; input.id = id;
      input.value = Array.isArray(value) ? value.join("; ") : (value ?? "");
      input.placeholder = p.default || "80mm; 30mm; 40mm";
      input.addEventListener("input", () => commit(input.value));
      input.addEventListener("change", () => commit(input.value, true));
      break;
    }
    case "tabledata": return tableField(p, value, commit, p);
    case "commands": return commandField(p, value, commit);
    case "shapes": return jsonField(p, value, commit, "Formen (JSON-Array)");
    case "json": return jsonField(p, value, commit);
    case "style": {
      input = document.createElement("select");
      input.className = "select"; input.id = id;
      const names = S.registry.style_names || [];
      const cur = value ?? p.default ?? "";
      if (p.key === "style" && !names.includes(cur) && cur) {
        const o = document.createElement("option"); o.value = cur; o.textContent = cur;
        input.appendChild(o);
      }
      names.forEach(n => {
        const o = document.createElement("option");
        o.value = n; o.textContent = n;
        if (n === cur) o.selected = true;
        input.appendChild(o);
      });
      if (!input.value && names.length) input.value = cur || "Normal";
      input.addEventListener("change", () => commit(input.value, true));
      break;
    }
    case "font": {
      input = document.createElement("select");
      input.className = "select"; input.id = id;
      const fonts = [...(S.registry.fonts || [])];
      const cur = value ?? p.default ?? "";
      if (cur && !fonts.includes(cur)) fonts.unshift(cur);
      fonts.forEach(f => {
        const o = document.createElement("option");
        o.value = f; o.textContent = f;
        if (f === cur) o.selected = true;
        input.appendChild(o);
      });
      input.addEventListener("change", () => commit(input.value, true));
      break;
    }
    case "file": {
      const row = document.createElement("div");
      row.className = "row gap";
      input = document.createElement("input");
      input.type = "text"; input.className = "input mono"; input.id = id;
      input.value = value ?? ""; input.placeholder = "datei.png, URL oder base64";
      input.addEventListener("input", () => commit(input.value));
      input.addEventListener("change", () => commit(input.value, true));
      const pick = document.createElement("input");
      pick.type = "file"; pick.hidden = true;
      pick.addEventListener("change", () => {
        const f = pick.files[0]; if (!f) return;
        const r = new FileReader();
        r.onload = () => { input.value = String(r.result).slice(0, 64) + " …"; commit(r.result, true); };
        r.readAsDataURL(f);
      });
      const btn = document.createElement("button");
      btn.className = "btn ghost icon"; btn.type = "button";
      btn.title = "Datei wählen (als data: URL einbetten)";
      btn.innerHTML = icon("i-folder");
      btn.addEventListener("click", () => pick.click());
      row.append(input, btn, pick);
      wrap.appendChild(row);
      if (p.help) wrap.appendChild(helpNode(p));
      return wrap;
    }
    case "length": {
      const row = document.createElement("div");
      row.className = "row gap";
      input = document.createElement("input");
      input.type = "text"; input.className = "input mono"; input.id = id;
      input.value = value ?? "";
      input.placeholder = String(p.default ?? "0") + " / {page_h} - 12mm";
      input.addEventListener("input", () => commit(input.value));
      input.addEventListener("change", () => commit(input.value, true));
      const chips = document.createElement("div");
      chips.className = "chip-row";
      ["mm", "cm", "in", "pt"].forEach(u => {
        const c = document.createElement("button");
        c.className = "btn ghost"; c.type = "button"; c.textContent = u;
        c.addEventListener("click", () => {
          const v = (input.value || "0") + u;
          input.value = v; commit(v, true);
        });
        chips.appendChild(c);
      });
      row.appendChild(input);
      wrap.appendChild(row); wrap.appendChild(chips);
      if (p.help) wrap.appendChild(helpNode(p));
      return wrap;
    }
    default: { // text
      input = document.createElement("input");
      input.type = "text"; input.className = "input"; input.id = id;
      if (p.key === "import" || p.key === "expression" || p.key === "code") input.classList.add("mono");
      input.value = value ?? "";
      if (p.rows) { input.classList.add("mono"); }
      input.addEventListener("input", () => commit(input.value));
      input.addEventListener("change", () => commit(input.value, true));
    }
  }

  if (input) wrap.appendChild(input);
  if (p.help) wrap.appendChild(helpNode(p));
  return wrap;
}

function helpNode(p) {
  const h = document.createElement("div");
  h.className = "help";
  h.textContent = p.help;
  return h;
}

function jsonField(p, value, commit, title = "") {
  const wrap = document.createElement("div");
  wrap.className = "field";
  const lab = document.createElement("label");
  lab.textContent = title || p.label;
  wrap.appendChild(lab);
  const ta = document.createElement("textarea");
  ta.className = "textarea code"; ta.rows = p.rows || 4;
  ta.spellcheck = false;
  ta.value = JSON.stringify(value ?? p.default ?? null, null, 1);
  let ok = true;
  const check = () => {
    try { JSON.parse(ta.value); ok = true; ta.classList.remove("bad"); }
    catch (e) { ok = false; ta.classList.add("bad"); }
    return ok;
  };
  ta.addEventListener("input", () => { if (check()) commit(JSON.parse(ta.value)); });
  ta.addEventListener("change", () => { if (check()) commit(JSON.parse(ta.value), true); });
  wrap.appendChild(ta);
  if (p.help) wrap.appendChild(helpNode(p));
  return wrap;
}

function tableField(p, value, commit, desc) {
  const wrap = document.createElement("div");
  wrap.className = "field";
  const lab = document.createElement("label");
  lab.textContent = desc.label;
  wrap.appendChild(lab);
  const box = document.createElement("div");
  box.className = "grid-editor";

  const selected = selection();
  const owner = selected?.node;
  const rich = Array.isArray(value) && value.some(row => Array.isArray(row) && row.some(cell => cell?.nodes));
  const data = Array.isArray(value) && value.length
    ? value.map(r => (Array.isArray(r) ? r : [r]).map(c => c?.nodes ? clone(c) : String(c ?? "")))
    : (Array.isArray(p.default) ? clone(p.default) : [[""]]);

  const redraw = () => {
    const cols = Math.max(1, ...data.map(r => r.length));
    let html = '<table><thead><tr><th class="corner">#</th>';
    for (let c = 0; c < cols; c++) html += `<th><div class="th">${c + 1}</div></th>`;
    html += '<th class="corner">+</th></tr></thead><tbody>';
    data.forEach((row, r) => {
      html += `<tr><td class="corner">${r + 1}</td>`;
      for (let c = 0; c < cols; c++) {
        const cell = row[c];
        if (cell?.nodes) {
          const child = (owner?.children || []).find(n => cell.nodes.includes(n.id) && n.type !== "spacer");
          html += `<td><button class="btn ghost small" data-child="${esc(child?.id || "")}">Formatierte Zelle bearbeiten</button></td>`;
        } else {
          html += `<td><input class="input" data-r="${r}" data-c="${c}" value="${esc(cell ?? "")}"></td>`;
        }
      }
      html += rich ? "<td></td></tr>" : `<td class="corner"><button class="btn ghost icon" data-delrow="${r}" title="Zeile löschen">${icon("i-trash")}</button></td></tr>`;
    });
    html += "</tbody></table>";
    box.innerHTML = html;
    $$("[data-child]", box).forEach(button => button.addEventListener("click", () => {
      if (button.dataset.child) select(button.dataset.child, selected.kind, selected.group);
    }));
    $$("input", box).forEach(inp => inp.addEventListener("input", () => {
      const r = +inp.dataset.r, c = +inp.dataset.c;
      data[r] = data[r] || []; data[r][c] = inp.value;
      commit(clone(data));
    }));
    $$("[data-delrow]", box).forEach(b => b.addEventListener("click", () => {
      data.splice(+b.dataset.delrow, 1);
      if (!data.length) data.push([""]);
      commit(clone(data), true); redraw();
    }));
  };
  redraw();
  const add = document.createElement("button");
  add.className = "btn ghost small"; add.type = "button";
  add.innerHTML = icon("i-plus") + "Zeile";
  add.addEventListener("click", () => {
    const cols = Math.max(1, ...data.map(r => r.length));
    data.push(new Array(cols).fill(""));
    commit(clone(data), true); redraw();
  });
  const toolRow = document.createElement("div");
  toolRow.className = "row gap table-edit-actions";
  toolRow.hidden = rich;
  toolRow.appendChild(add);
  const addCol = document.createElement("button");
  addCol.type = "button"; addCol.className = "btn ghost small";
  addCol.textContent = "+ Spalte";
  addCol.addEventListener("click", () => {
    const cols = Math.max(1, ...data.map(row => row.length));
    if (cols >= 24) return toast("Maximal 24 Spalten möglich", "warn");
    data.forEach(row => row.push(""));
    commit(clone(data), true); redraw();
  });
  const delCol = document.createElement("button");
  delCol.type = "button"; delCol.className = "btn ghost small";
  delCol.textContent = "− letzte Spalte";
  delCol.addEventListener("click", () => {
    if (Math.max(1, ...data.map(row => row.length)) <= 1) return;
    data.forEach(row => row.pop());
    commit(clone(data), true); redraw();
  });
  toolRow.append(addCol, delCol);
  wrap.append(box, toolRow);
  if (p.help) wrap.appendChild(helpNode(p));
  return wrap;
}

const COMMAND_HELP = {}; // wird aus dem Registry gefüllt

function commandField(p, value, commit) {
  const wrap = document.createElement("div");
  wrap.className = "field";
  const lab = document.createElement("label");
  lab.textContent = p.label;
  wrap.appendChild(lab);
  const box = document.createElement("div");
  box.className = "list-editor";
  const arr = Array.isArray(value) ? clone(value) : [];

  const redraw = () => {
    box.innerHTML = "";
    arr.forEach((cmd, i) => {
      const card = document.createElement("div");
      card.className = "form-section";
      card.style.marginBottom = "6px";
      const head = document.createElement("div");
      head.className = "row gap";
      const sel = document.createElement("select");
      sel.className = "select";
      (S.registry.table_commands || []).forEach(t => {
        const o = document.createElement("option");
        o.value = t.value; o.textContent = t.value;
        if (t.value === cmd[0]) o.selected = true;
        sel.appendChild(o);
      });
      sel.addEventListener("change", () => { cmd[0] = sel.value; commit(clone(arr), true); renderProps(); });
      const del = document.createElement("button");
      del.className = "btn ghost icon"; del.type = "button";
      del.innerHTML = icon("i-trash"); del.title = "Befehl entfernen";
      del.addEventListener("click", () => { arr.splice(i, 1); commit(clone(arr), true); redraw(); });
      head.append(sel, document.createElement("span"), del);
      head.lastChild.className = "flex";
      card.appendChild(head);

      const help = document.createElement("div");
      help.className = "help";
      const found = (S.registry.table_commands || []).find(t => t.value === cmd[0]);
      help.textContent = found ? found.help : "";
      card.appendChild(help);

      // Argumente: [zeile, spalte] bis [zeile, spalte], dann Werte
      const argRow = document.createElement("div");
      argRow.className = "row2";
      const mk = (idx, title) => {
        const f = document.createElement("div");
        f.className = "field";
        f.innerHTML = `<label>${title}</label>`;
        const inp = document.createElement("input");
        inp.className = "input mono";
        inp.value = JSON.stringify(cmd[idx] ?? [0, 0]);
        inp.addEventListener("change", () => {
          try { cmd[idx] = JSON.parse(inp.value); commit(clone(arr), true); inp.classList.remove("bad"); }
          catch (e) { inp.classList.add("bad"); }
        });
        f.appendChild(inp);
        return f;
      };
      argRow.append(mk(1, "von [zeile, spalte]"), mk(2, "bis [zeile, spalte]"));
      card.appendChild(argRow);

      const vf = document.createElement("div");
      vf.className = "field";
      vf.innerHTML = "<label>Werte (Python-Listen/Farben)</label>";
      const vinp = document.createElement("textarea");
      vinp.className = "textarea code"; vinp.rows = 2; vinp.spellcheck = false;
      vinp.value = JSON.stringify(cmd.slice(3));
      vinp.addEventListener("change", () => {
        try { cmd.splice(3, ...JSON.parse(vinp.value)); commit(clone(arr), true); vinp.classList.remove("bad"); }
        catch (e) { vinp.classList.add("bad"); }
      });
      vf.appendChild(vinp);
      card.appendChild(vf);
      box.appendChild(card);
    });
  };
  redraw();
  const add = document.createElement("button");
  add.className = "btn ghost small"; add.type = "button";
  add.innerHTML = icon("i-plus") + "Stilbefehl";
  add.addEventListener("click", () => {
    arr.push(["GRID", [0, 0], [-1, -1], 0.5, "#c9c9c9"]);
    commit(clone(arr), true); redraw();
  });
  wrap.appendChild(box);
  if (p.help) wrap.appendChild(helpNode(p));
  return wrap;
}

/* ------------------------------------------------------------- Palette */

function renderPalette() {
  const root = $("#palette");
  root.innerHTML = "";
  if(S.outputMode){
    const button=document.createElement('button');button.type='button';button.className='btn secondary';button.textContent='Ausgabe und Positionen';
    button.onclick=()=>{S.sel=null;renderProps();openRightTab('props');};root.appendChild(button);
    root.appendChild(paletteGroup('Briefkopf und Seitendekoration',S.registry.decorations.filter(e=>!['code','word_band','din_address'].includes(e.type)),true));return;
  }
  const groups = S.registry.groups;
  const descFor = type => typeDesc(type) || {};

  groups.forEach(g => {
    const items = S.registry.elements.filter(e => e.group === g.key && !(S.documentMode && ["python","code","raw_flowable"].includes(e.type)));
    if (!items.length) return;
    root.appendChild(paletteGroup(g.label, items));
  });

  if (S.sortware) {
    // Ein nebeneinanderliegender Text-/Adressblock wird als echte,
    // randlose ReportLab-Tabelle gespeichert und später genauso gedruckt.
    const layout = document.createElement("div");
    layout.className = "palette-group";
    layout.innerHTML = '<div class="palette-head"><span>Mehrspaltige Layouts</span></div>';
    const grid = document.createElement("div");
    grid.className = "palette-grid";
    const tile = document.createElement("div");
    tile.className = "palette-item";
    tile.draggable = true;
    tile.title = "Zwei editierbare Bereiche nebeneinander – ohne sichtbare Tabellenlinien";
    tile.innerHTML = elIcon(typeDesc("table")) + '<span class="lbl">2-Spalten-Bereich</span>';
    tile.addEventListener("dblclick", addTwoColumns);
    tile.addEventListener("dragstart", ev => {
      ev.dataTransfer.setData("text/plain", JSON.stringify({type:"sortwareTwoColumns"}));
      ev.dataTransfer.effectAllowed = "copy";
    });
    grid.appendChild(tile);
    layout.appendChild(grid);
    root.appendChild(layout);
  }
  // Dekorationen in eigener Gruppe
  root.appendChild(paletteGroup("Seitendekoration", S.registry.decorations, true));
}

function paletteGroup(label, items, isDeco = false) {
  const sec = document.createElement("div");
  sec.className = "palette-group";
  sec.innerHTML = `<div class="palette-head"><span>${esc(label)}</span></div>`;
  const grid = document.createElement("div");
  grid.className = "palette-grid";
  items.forEach(e => {
    const it = document.createElement("div");
    it.className = "palette-item";
    it.draggable = true;
    it.title = e.doc;
    it.innerHTML = elIcon(e) + `<span class="lbl">${esc(e.label)}</span>`;
    it.addEventListener("dragstart", ev => {
      ev.dataTransfer.setData("text/plain", JSON.stringify({ type: e.type, deco: isDeco }));
      ev.dataTransfer.effectAllowed = "copy";
    });
    it.addEventListener("dblclick", () => addElement(e.type, isDeco));
    grid.appendChild(it);
  });
  sec.appendChild(grid);
  return sec;
}

/* ------------------------------------------------------- Sortware-Feldpalette */
async function renderSortwareFields() {
  if (!S.sortware) return;
  const root = $("#sortwareFields");
  if (!root) return;
  const data = await apiJson("/api/sortware/fields");
  S.sortwareDemo = data.preview || null;
  S.sortwareFields = data.groups || [];
  const fld = $("#swFieldId");
  const create = type => {
    const key = (fld.value || "").trim();
    if (!/^[A-Za-z_][A-Za-z0-9_]{0,79}$/.test(key)) {
      toast("Bild- und Feld-IDs brauchen Buchstaben, Ziffern oder _ (beginnend mit Buchstaben).", "warn");
      fld.focus(); return;
    }
    if(S.outputMode)return insertOutputField('custom.'+key,type==='Bild'?'bild.'+key:null);
    addElement(type === "Bild" ? "image" : "paragraph");
    const hit = selection();
    if (!hit || !hit.node) return;
    if (type === "Bild") {
      hit.node.props.file = "";
      hit.node.props.sortwareImageId = "bild." + key;
    } else {
      hit.node.props.text = "{{custom." + key + "}}";
    }
    if (S.sortwareDemo) {
      if (!S.sortwareDemo.custom) S.sortwareDemo.custom = {};
      S.sortwareDemo.custom[key] = "Demo " + key.replace(/_/g, " ");
    }
    renderAll(); setDirty(true);
    toast((type === "Bild" ? "Bild-ID" : "Textvariable") + " angelegt: " + key);
  };
  $("#swAddText").onclick = () => create("Text");
  $("#swAddImage").onclick = () => create("Bild");
  root.replaceChildren();
  const groups=variableGroups();
  const filters=document.createElement('div');filters.className='variable-picker';
  const category=document.createElement('select');category.className='select';category.setAttribute('aria-label','Feldkategorie');category.add(new Option('Alle Kategorien','*'));
  groups.forEach(g=>category.add(new Option(g.label,g.key)));
  const search=document.createElement('input');search.className='input';search.type='search';search.placeholder='Felder suchen …';search.setAttribute('aria-label','Felder suchen');
  filters.append(category,search);root.appendChild(filters);
  const filter=()=>root.querySelectorAll('.palette-group').forEach(section=>{
    let shown=0;section.querySelectorAll('.palette-item').forEach(item=>{item.hidden=Boolean(search.value.trim())&&!item.dataset.search.includes(search.value.toLocaleLowerCase('de').trim());if(!item.hidden)shown++;});
    section.hidden=!shown||(category.value!=='*'&&section.dataset.category!==category.value);
  });
  category.onchange=filter;search.oninput=filter;
  for (const group of groups) {
    const sec = document.createElement("section");
    sec.className = "palette-group";
    sec.dataset.category=group.key;
    const title = document.createElement("div");
    title.className = "palette-head";
    title.textContent = group.label;
    sec.appendChild(title);
    const grid = document.createElement("div");
    grid.className = "palette-grid";
    for (const fld of group.fields || []) {
      const item = document.createElement("div");
      item.className = "palette-item";
      item.draggable = true;
      item.textContent = fld.label;
      item.dataset.search=`${fld.label} ${fld.key} ${group.label}`.toLocaleLowerCase('de');
      const isImage = fld.typ === "Bild" && fld.key.startsWith("custom.bild.");
      item.title = isImage ? `Bild-ID ${fld.key.slice(7)}` : `{{${fld.key}}} – ${fld.label}`;
      const add = () => {
        if(S.outputMode)return insertOutputField(fld.key,isImage?fld.key.slice(7):null);
        addElement(isImage ? "image" : "paragraph");
        const hit = selection();
        if (hit && hit.node) {
          if (isImage) {
            hit.node.props.file = "";
            hit.node.props.sortwareImageId = fld.key.slice(7);
          } else {
            hit.node.props.text = `{{${fld.key}}}`;
          }
          renderAll();
          setDirty();
        }
      };
      {
        item.addEventListener("dblclick", add);
        item.addEventListener("dragstart", ev => {
          if (!isImage) ev.dataTransfer.setData(SORTWARE_TEXT_DRAG, fld.key);
          ev.dataTransfer.setData("text/plain", JSON.stringify(isImage
            ? {type:"image", deco:false, sortwareImageId:fld.key.slice(7)}
            : {type:"paragraph", deco:false, sortwareField:fld.key}));
          ev.dataTransfer.effectAllowed = "copy";
        });
      }
      grid.appendChild(item);
    }
    sec.appendChild(grid);
    root.appendChild(sec);
  }
  if (S.spec) renderCanvas();
}

/* --------------------------------------------------- Seiten-/System-Reiter */

function field(p, value, commit) { return propField(p, value, commit); }

function section(title) {
  const s = document.createElement("div");
  s.className = "form-section";
  s.innerHTML = `<h3>${esc(title)}</h3>`;
  return s;
}

function renderSettings() {
  const spec = S.spec;
  const reg = S.registry;

  // ------------------------------------------------------------- Meta
  const meta = section("PDF-Eigenschaften");
  const metaFields = [
    { key: "title", label: "Titel", type: "text", help: "PDF-Dokumenttitel und {title}-Platzhalter." },
    { key: "author", label: "Autor", type: "text", help: "{author} in Texten und Dekorationen." },
    { key: "subject", label: "Betreff", type: "text", help: "" },
    { key: "keywords", label: "Schlüsselwörter", type: "text", help: "Kommagetrennt." },
    { key: "creator", label: "Ersteller", type: "text", help: "" },
  ];
  metaFields.forEach(p => meta.appendChild(propField(p, spec.meta[p.key], (k, v) => {
    spec.meta[k] = v;
    if (["title", "author", "subject"].includes(k)) { markDecoDirty(); }
    setDirty(true);
  })));
  $("#formMeta").replaceChildren(meta);

  // ------------------------------------------------------------- Seite
  const page = section("Seite");
  page.appendChild(propField(
    { key: "size", label: "Format", type: "select",
      options: [...new Set([...(reg.page_sizes || []), spec.page.size])].map(s => ({ value: s, label: s })) },
    spec.page.size, (k, v) => { spec.page.size = v; markPageDirty(); renderAll(); }));
  page.appendChild(propField(
    { key: "orientation", label: "Ausrichtung", type: "select",
      options: [{ value: "portrait", label: "Hochformat" },
                { value: "landscape", label: "Querformat" }] },
    spec.page.orientation, (k, v) => { spec.page.orientation = v; renderAll(); }));

  const margins = document.createElement("div");
  margins.className = "row2";
  ["top", "right", "bottom", "left"].forEach(side => {
    const labels = { top: "oben", right: "rechts", bottom: "unten", left: "links" };
    margins.appendChild(propField(
      { key: side, label: "Rand " + labels[side], type: "length", default: spec.page.margins[side],
        help: "" },
      spec.page.margins[side], (k, v) => { spec.page.margins[k] = v; renderAll(); }));
  });
  page.appendChild(margins);

  const cols = document.createElement("div");
  cols.className = "row2";
  cols.appendChild(propField(
    { key: "columns", label: "Spalten", type: "number", min: 1, max: 6, step: 1, help: "Spaltenraster des Satzspiegels." },
    spec.page.columns, (k, v) => { spec.page.columns = Math.max(1, v | 0); renderAll(); }));
  cols.appendChild(propField(
    { key: "gutter", label: "Spaltenabstand", type: "length", help: "Abstand zwischen den Spalten." },
    spec.page.gutter, (k, v) => { spec.page.gutter = v; renderAll(); }));
  page.appendChild(cols);
  $("#formPage").replaceChildren(page);

  // ---------------------------------------------------------- Baueinstellungen
  const build = section("Baueinstellungen");
  const b = spec.build;
  const boolRow = document.createElement("div");
  [["compression", "Seiten komprimieren (FlateDecode)"],
   ["toc", "Inhaltsverzeichnis (Mehrfachdurchlauf)"],
   ["show_boundaries", "Rahmengrenzen anzeigen"],
   ["invariant", "Invariante Ausgabe (Testdifferenzen)"],
   ["can_print", "Drucken erlauben"],
   ["can_modify", "Ändern erlauben"],
   ["can_copy", "Kopieren erlauben"],
   ["can_annotate", "Anmerkungen erlauben"]].forEach(([k, label]) => {
    const w = propField({ key: k, label, type: "bool" }, b[k], (key, v) => {
      S.spec.build[key] = v;
      if (key === "show_boundaries") { S.showBounds = v; renderCanvas(); }
      if (key === "toc") validateNow(true);
      setDirty(true);
    });
    boolRow.appendChild(w);
  });
  build.appendChild(boolRow);
  build.appendChild(propField(
    { key: "pdf_version", label: "PDF-Version", type: "select",
      options: [{ value: "1.3", label: "1.3" }, { value: "1.4", label: "1.4" },
                { value: "1.5", label: "1.5" }, { value: "1.6", label: "1.6" },
                { value: "1.7", label: "1.7" }] },
    b.pdf_version, (k, v) => { S.spec.build.pdf_version = v; setDirty(true); }));
  const pw = document.createElement("div");
  pw.className = "row2";
  pw.appendChild(propField({ key: "user_password", label: "Benutzerpasswort", type: "text",
    help: "Leer = unverschlüsselt." }, b.user_password, (k, v) => { S.spec.build[k] = v; setDirty(true); }));
  pw.appendChild(propField({ key: "owner_password", label: "Besitzerpasswort", type: "text",
    help: "" }, b.owner_password, (k, v) => { S.spec.build[k] = v; setDirty(true); }));
  build.appendChild(pw);
  $("#formBuild").replaceChildren(build);

  // ------------------------------------------------------------- Schriften
  const fonts = section("Schriftregistrierung (TTF/OTF)");
  const list = document.createElement("div");
  list.className = "list-editor";
  spec.fonts.forEach((f, i) => {
    const card = document.createElement("div");
    card.className = "form-section";
    card.style.marginBottom = "6px";
    const row = document.createElement("div");
    row.className = "row gap";
    [["name", "Name"], ["file", "Datei"]].forEach(([k, label]) => {
      const w = document.createElement("div");
      w.className = "field"; w.style.flex = "1";
      w.innerHTML = `<label>${label}</label>`;
      const inp = document.createElement("input");
      inp.className = "input mono"; inp.value = f[k] || "";
      inp.addEventListener("change", () => { f[k] = inp.value; setDirty(true); });
      w.appendChild(inp);
      row.appendChild(w);
    });
    const del = document.createElement("button");
    del.className = "btn ghost icon"; del.type = "button";
    del.innerHTML = icon("i-trash"); del.title = "Registrierung entfernen";
    del.addEventListener("click", () => { snapshot(); spec.fonts.splice(i, 1); renderSettings(); setDirty(true); });
    row.appendChild(del);
    card.appendChild(row);
    list.appendChild(card);
  });
  const addFont = document.createElement("button");
  addFont.className = "btn ghost small"; addFont.type = "button";
  addFont.innerHTML = icon("i-plus") + "Schrift hinzufügen";
  addFont.addEventListener("click", () => {
    snapshot();
    spec.fonts.push({ name: "MeineSchrift", file: "fonts/MeineSchrift.ttf", bold: "", italic: "", bold_italic: "" });
    renderSettings(); setDirty(true);
  });
  fonts.appendChild(list);
  fonts.appendChild(addFont);
  fonts.appendChild(hint("Benannte Schriften stehen in allen Stilen und Elementen zur Verfügung "
    + "(z. B. „MeineSchrift“, „MeineSchrift-Bold“)."));
  $("#formFonts").replaceChildren(fonts);

  renderDecoTabs();
}

function hint(text) {
  const h = document.createElement("div");
  h.className = "pane-hint";
  h.style.marginTop = "8px"; h.style.marginBottom = "0";
  h.textContent = text;
  return h;
}

function renderDecoTabs() {
  const box = section("Seitendekoration – Gruppe wählen");
  const row = document.createElement("div");
  row.className = "chip-row";
  const groups = [
    ["all", "Jede Seite"], ["first", "Erste Seite"], ["later", "Folgeseiten"],
  ];
  groups.forEach(([key, label]) => {
    const b = document.createElement("button");
    b.className = "btn small" + (S.selDecoGroup === key ? " active" : "");
    b.type = "button";
    const n = (S.spec.decorations[key] || []).length;
    b.innerHTML = `${esc(label)} <span class="badge ${n ? "" : "dim"}">${n}</span>`;
    b.addEventListener("click", () => {
      S.selDecoGroup = S.selDecoGroup === key ? null : key;
      renderDecoTabs();
      if (S.selDecoGroup) addElement(lastDecoType(), true);
    });
    row.appendChild(b);
  });
  box.appendChild(row);
  box.appendChild(hint("Wird eine Dekoration aus der Palette in den Satzspiegel gezogen, "
    + "landet sie in der markierten Gruppe. Gruppe „Jede Seite“ = Kopf/Fuß jeder Seite."));
  $("#formDecoTabs").replaceChildren(box);
}

function lastDecoType() { return "text"; }

/* --------------------------------------------------------------- Stile */

function renderStyles() {
  const spec = S.spec;
  const picker = $("#stylePicker");
  const names = Object.keys(spec.styles);
  picker.innerHTML = "";
  if (!names.length) {
    const o = document.createElement("option");
    o.value = ""; o.textContent = "keine eigenen Stile";
    picker.appendChild(o);
  }
  names.forEach(n => {
    const o = document.createElement("option");
    o.value = n; o.textContent = n;
    if (n === S.styleName) o.selected = true;
    picker.appendChild(o);
  });
  if (!S.styleName || !spec.styles[S.styleName]) S.styleName = names[0] || null;

  const box = $("#styleEditor");
  box.innerHTML = "";
  if (!S.styleName) {
    box.appendChild(hint("Noch keine eigenen Stile. Mit „Neuer Stil“ anlegen – "
      + "dann in Elementen unter „Stil“ wählen."));
    return;
  }

  const def = spec.styles[S.styleName];

  const head = document.createElement("div");
  head.className = "row gap";
  head.style.marginBottom = "10px";
  const nm = document.createElement("input");
  nm.className = "input"; nm.value = S.styleName; nm.style.maxWidth = "150px";
  nm.title = "Stilname";
  nm.addEventListener("change", () => {
    const nn = nm.value.trim();
    if (!nn || nn === S.styleName || spec.styles[nn]) { nm.value = S.styleName; return; }
    snapshot();
    spec.styles[nn] = def;
    delete spec.styles[S.styleName];
    // Verweise in Elementen umschreiben
    walkNodes(spec.story, n => { if (n.style === S.styleName) n.style = nn; });
    S.styleName = nn;
    renderAll();
  });
  const del = document.createElement("button");
  del.className = "btn danger small"; del.type = "button";
  del.innerHTML = icon("i-trash") + "Löschen";
  del.addEventListener("click", () => {
    snapshot();
    delete spec.styles[S.styleName];
    walkNodes(spec.story, n => { if (n.style === S.styleName) n.style = ""; });
    S.styleName = Object.keys(spec.styles)[0] || null;
    renderAll();
  });
  head.append(nm, document.createElement("span"), del);
  head.lastChild.className = "flex";
  box.appendChild(head);

  const card = document.createElement("div");
  card.className = "form-section";
  card.innerHTML = "<h3>Werte</h3>";
  let lastGroup = null;
  S.registry.style_props.forEach(p => {
    if (p.group !== lastGroup) {
      lastGroup = p.group;
      const g = document.createElement("div");
      g.className = "group-label";
      g.textContent = p.group;
      card.appendChild(g);
    }
    card.appendChild(propField(p, def[p.key] !== undefined ? def[p.key] : p.default, (k, v, im) => {
      if (im) snapshot();
      def[k] = v;
      setDirty(true);
      if (!im) renderCanvas();
    }));
  });
  box.appendChild(card);
  box.appendChild(hint("Stile erben über „Über-Stil“ aus dem ReportLab-Grundstock: "
    + "Normal, Heading1…Heading6, Code, Quote, TableHeader … – leer = Normal."));
}

/* --------------------------------------------------------------- Canvas */

let pagePoints = [595, 842];
let pageCount = 0;
let marginsPt = { top: 56, right: 42, bottom: 56, left: 42 };

function markPageDirty() { }
function markDecoDirty() { }

/** Story in Seitenblätter zerlegen – jeder page_break eröffnet ein neues Blatt. */
function splitPages(story) {
  const pages = [{ start: 0, nodes: [] }];
  story.forEach((n, i) => {
    if (n.type === "page_break") { pages.push({ start: i + 1, nodes: [] }); return; }
    pages[pages.length - 1].nodes.push(n);
  });
  return pages;
}

/** Index, an dem das Ende von Seite `seg` im Story-Array liegt. */
function segmentEnd(seg, story = S.spec.story) {
  const pages = splitPages(story);
  if (seg + 1 < pages.length) return Math.max(0, pages[seg + 1].start - 1);
  return story.length;
}

let activeCanvasSpec = null;
const canvasHeaders = new Map();
let headerReflowPending = false;
function renderCanvas() {
  headerReflowPending = false;
  // Output-format previews are *ephemeral*. Editing the live preview must not
  // inject generated page content or runtime header geometry into the format.
  const spec = S.outputMode ? outputLiveSpec() : S.spec;
  activeCanvasSpec = spec;
  // Seitengröße in Punkten (feste ReportLab-Werte)
  const sizes = { A0: [2384, 3370], A1: [1684, 2384], A2: [1191, 1684], A3: [842, 1191],
                  A4: [595, 842], A5: [419, 595], A6: [298, 420], B4: [709, 1001],
                  B5: [499, 709], letter: [612, 792], legal: [612, 1008],
                  tabloid: [792, 1224], ledger: [1224, 792], halfletter: [396, 612],
                  elevenseventeen: [792, 1224] };
  let [pw, ph] = sizes[spec.page.size] || sizes.A4;
  if (String(spec.page.orientation).startsWith("land")) [pw, ph] = [ph, pw];
  pagePoints = [pw, ph];
  marginsPt = {
    top: toPt(spec.page.margins.top), right: toPt(spec.page.margins.right),
    bottom: toPt(spec.page.margins.bottom), left: toPt(spec.page.margins.left),
  };

  const scale = S.zoom;
  canvasHeaders.clear();
  for (const group of ['all','first','later']) {
    for (const node of spec.decorations[group] || []) {
      if (node.type !== 'document_header') continue;
      canvasHeaders.set(node.id, [headerPreviewGeometry(node.props, pw, true),
                                  headerPreviewGeometry(node.props, pw, false)]);
      if (node.props._base_top != null) marginsPt.top = Number(node.props._base_top);
    }
  }
  const paperW = Math.round(pw * scale);
  const paperH = Math.round(ph * scale);
  const topForPage = pageIdx => Math.max(baseTop, ...decosForPage(pageIdx).map(([node]) =>
    canvasHeaders.get(node.id)?.[pageIdx === 0 ? 0 : 1].bottom || 0));
  const baseTop = marginsPt.top;
  marginsPt.top = topForPage(0);
  const pages = splitPages(spec.story);
  pageCount = pages.length;
  const emptyDoc = !spec.story.length;

  const stack = $("#stack");
  const canvas = $("#canvas");
  // Scrollposition sichern: leert der Stack den Scrollbereich, kollabiert
  // dessen Höhe auf 0 und der Zeiger rutscht sofort auf die erste Seite zurück.
  // Ohne diese Sicherung würde schon ein Klick auf ein Element das Blatt
  // von der gerade betrachteten Stelle nach oben werfen.
  const keep = { top: canvas.scrollTop, left: canvas.scrollLeft };

  stack.innerHTML = "";
  stack.appendChild(buildRuler(paperW, pw, scale));

  pages.forEach((segment, pageIdx) => {
    const top = topForPage(pageIdx);
    const sheet = document.createElement("div");
    sheet.className = "sheet";
    sheet.dataset.seg = String(pageIdx);

    const frame = document.createElement("div");
    frame.className = "frame"
      + (spec.word_import ? " word-layout" : "")
      + (S.showDeco ? " show-deco" : "")
      + (S.showBounds ? " show-boundaries" : "");
    if(Object.values(spec.decorations).some(nodes=>nodes.some(n=>n.type==='document_header')))
      frame.classList.add('has-auto-header');
    frame.style.width = paperW + "px";
    frame.style.minHeight = paperH + "px";
    // Anzeigemaßstab für die Miniatur-Vorschau (100 % = Originalgröße)
    frame.style.setProperty("--z", String(scale));

    const decoLayer = document.createElement("div");
    decoLayer.className = "deco-layer";
    decoLayer.style.height = paperH + "px";   // Dekos immer am echten Blatt
    frame.appendChild(decoLayer);

    const flow = document.createElement("div");
    flow.className = "flow";
    flow.dataset.seg = String(pageIdx);
    flow.style.position = "absolute";
    flow.style.left = Math.round(marginsPt.left * scale) + "px";
    flow.style.top = Math.round(top * scale) + "px";
    flow.style.width = Math.round((pw - marginsPt.left - marginsPt.right) * scale) + "px";
    flow.style.overflow = "visible";
    // Satzspiegelhöhe statt "min-height:100%" – die Vorschau-Rahmenlinie
    // endet damit exakt am unteren Blattrand.
    flow.style.minHeight = Math.max(1, Math.round((ph - top - marginsPt.bottom) * scale)) + "px";

    if (emptyDoc) {
      flow.classList.add("drop-empty");
      flow.innerHTML = '<div class="empty"><svg class="ico big"><use href="#i-layers"></use></svg>'
        + '<p>Leeres Dokument –<br>Elemente aus der Palette ziehen.</p></div>';
    } else if (!segment.nodes.length) {
      flow.classList.add("drop-empty");
      flow.innerHTML = '<div class="empty"><p>Diese Seite ist noch leer –<br>'
        + 'Elemente hierher ziehen.</p></div>';
    } else {
      segment.nodes.forEach(n => flow.appendChild(storyCard(n, scale, pageIdx)));
    }
    frame.appendChild(flow);

    // Satzspiegel-Markierung: feste Geometrie, endet immer am Blattrand
    const bounds = document.createElement("div");
    bounds.className = "bounds";
    bounds.style.left = Math.round(marginsPt.left * scale) + "px";
    bounds.style.top = Math.round(top * scale) + "px";
    bounds.style.width = Math.round((pw - marginsPt.left - marginsPt.right) * scale) + "px";
    bounds.style.height = Math.max(1, Math.round((ph - top - marginsPt.bottom) * scale)) + "px";
    frame.appendChild(bounds);

    const label = sheetLabel(pageIdx, pages.length);
    decosForPage(pageIdx)
      .filter(([n]) => n.type === "code")
      .forEach(([n, group]) => {
        const flag = codeFlag(n, group);
        const del = label.querySelector("button");
        if (del) label.insertBefore(flag, del); else label.appendChild(flag);
      });

    sheet.appendChild(frame);
    sheet.appendChild(label);
    stack.appendChild(sheet);

    // Erst nach dem Einfügen messen: solange das Blatt noch lose im Raum
    // steht, liefert scrollHeight 0 und der Satzspiegel wächst nie mit.
    const flowBottom = top * scale + flow.scrollHeight;
    const needed = Math.max(paperH, flowBottom + marginsPt.bottom * scale);
    frame.style.height = needed + "px";
    if (needed > paperH + 2) {
      const end = document.createElement("div");
      end.className = "page-end";
      end.style.top = paperH + "px";
      end.innerHTML = '<span>Seitenende</span>';
      frame.appendChild(end);
    }

    renderDecoLayer(decoLayer, scale, pageIdx, pages.length);
    attachFlowDrop(flow, pageIdx);
  });

  const mm = pt => Math.round(pt * 25.4 / 72);
  $("#chipPage").textContent =
    `${spec.page.size} · ${mm(pw)} × ${mm(ph)} mm · ${pw} × ${ph} pt · ${pages.length} Blatt`;

  const zChip = $("#chipZoom");
  const atOriginal = Math.abs(scale - 1) < 0.001;
  zChip.textContent = Math.round(scale * 100) + " %";
  zChip.classList.toggle("zoomed", !atOriginal);
  zChip.title = atOriginal
    ? "Anzeige 100 % – Originalgröße: 1 px entspricht 1 pt."
    : `Anzeige ${Math.round(scale * 100)} % – Schrift und Abstände skalieren mit. `
      + "Klick setzt 100 % (Originalgröße).";
  $("#btnDecoToggle").classList.toggle("active", S.showDeco);
  $("#btnBoundToggle").classList.toggle("active", S.showBounds);

  // Scrollposition wiederherstellen – erst nach dem Aufbau, damit die Höhe
  // des Stapels stimmt und der Wert nicht wieder auf 0 begrenzt wird.
  canvas.scrollTop = keep.top;
  canvas.scrollLeft = keep.left;
  if (S.documentMode) scheduleExactDocumentPdf();
}

/* ------------------------------------------------------- Dokument Editor:
 * Eine wirkliche ReportLab-PDF-Seite statt einer zweiten, approximativen
 * HTML-Darstellung. PDF.js verwendet die exakt gleichen PDF-Bytes wie
 * der Export. Texte lassen sich anklicken oder über den Inhaltsnavigator
 * rechts auswählen; zum Schreiben wechselt man kurz in die Layoutansicht.
 */
let exactPdfTimer = null;
let exactPdfSerial = 0;
let exactPdfLastKey = null;
let exactPdfDocument = null;

function exactDocumentHost() {
  let host = document.getElementById("pdfExactStack");
  if (!host) {
    host = document.createElement("div");
    host.id = "pdfExactStack";
    host.className = "document-pdf-stack";
    $("#canvas").appendChild(host);
  }
  return host;
}
function updateDocumentView() {
  const stack = $("#stack");
  const exact = exactDocumentHost();
  stack.hidden = S.documentMode && S.pdfExact;
  exact.hidden = !(S.documentMode && S.pdfExact);
  const btn = $("#btnExactPdf");
  if (btn) {
    btn.classList.toggle("active", !!S.pdfExact);
    btn.textContent = S.pdfExact ? "Direkt bearbeiten" : "PDF-Originalansicht";
    btn.title = S.pdfExact
      ? "Bearbeitungsansicht aktivieren; die PDF-Seite bleibt über diesen Schalter erreichbar"
      : "Exakt gerenderte ReportLab-Seite ansehen und Text zum Bearbeiten auswählen";
  }
}
function scheduleExactDocumentPdf() {
  if (!S.documentMode) return;
  updateDocumentView();
  if (!S.pdfExact) return;
  clearTimeout(exactPdfTimer);
  exactPdfTimer = setTimeout(renderExactDocumentPdf, 90);
}
function pdfNodes() {
  const nodes = [];
  const scan = list => {
    for (const node of list || []) {
      if (["heading","paragraph","table","image","chart_bar","chart_line","chart_pie"].includes(node.type)) nodes.push(node);
      scan(node.children);
    }
  };
  scan(S.spec?.story);
  return nodes;
}
function pdfNormalize(value) {
  return String(value || "").replace(/<br\s*\/?\s*>/gi," ")
    .replace(/<[^>]*>/g," ").replace(/&nbsp;/g," ").replace(/&amp;/g,"&")
    .replace(/\s+/g," ").trim().toLowerCase();
}
function buildPdfSourceIndex(nodes) {
  const byText=new Map(), fragments=[];
  for (const node of nodes) {
    const p=node.props||{};
    const candidates=node.type === "table"
      ? (p.data||[]).flatMap(row=>Array.isArray(row)?row:[])
      : [p.text,p.title];
    for (const original of candidates) {
      const value=pdfNormalize(original);
      if (value.length<4) continue;
      // Direktvergleich deckt den Großteil aller PDF-Textspans ab.
      if (!byText.has(value)) byText.set(value,node);
      // Teilausdrücke nur für wenige echte Textblöcke durchgehen.
      if (fragments.length<400 && node.type!=="table") fragments.push([value,node]);
    }
  }
  return {byText, fragments};
}
function pdfSourceNode(text, index) {
  const needle=pdfNormalize(text);
  if (needle.length<4) return null;
  const exact=index.byText.get(needle);
  if (exact) return exact;
  return index.fragments.find(([candidate])=>candidate.includes(needle))?.[1]||null;
}
function renderDocumentBlockNavigator() {
  const root = $("#documentBlockNav");
  if (!root || !S.documentMode) return;
  const nodes = pdfNodes();
  root.replaceChildren();
  const title = document.createElement("div");
  title.className="group-label";
  title.textContent="Dokumentinhalt · zum Bearbeiten auswählen";
  root.appendChild(title);
  const list = document.createElement("div");
  list.className="document-block-list";
  for (const group of ['all','first','later']) {
    for (const node of S.spec.decorations[group] || []) {
      if (node.type !== 'document_header') continue;
      const button=document.createElement('button');button.type='button';
      button.className='document-block-item'+(S.sel===node.id?' active':'');
      button.textContent='Briefkopf bearbeiten';button.onclick=()=>selectHeader(node,group);
      list.appendChild(button);
    }
  }
  for (let n = 0; n < nodes.length; n++) {
    const node=nodes[n], button=document.createElement("button");
    button.type="button";
    button.className="document-block-item" + (S.sel === node.id ? " active" : "");
    const value = String(node.props?.text || node.props?.title || "").replace(/<[^>]*>/g," ").trim();
    button.textContent = `${n+1}. ${value.slice(0,65) || ({table:"Tabelle",image:"Bild"}[node.type] || node.type)}`;
    button.onclick=()=>select(node.id,"story");
    list.appendChild(button);
  }
  root.appendChild(list);
}
async function renderExactDocumentPdf() {
  if (!S.documentMode || !S.pdfExact || !S.spec) return;
  const key = JSON.stringify(S.spec) + String(S.zoom);
  if (exactPdfLastKey === key && exactDocumentHost().children.length) return;
  const seq = ++exactPdfSerial;
  const host = exactDocumentHost();
  try {
    if (typeof pdfjsLib === "undefined") throw new Error("PDF.js nicht geladen");
    // Gleiches API und exakt dieselben ReportLab-Bytes wie der finale Export.
    const {blob} = await postBlob("/api/render", {spec:S.spec});
    pdfjsLib.GlobalWorkerOptions.workerSrc = "/static/vendor/pdfjs/pdf.worker.min.js";
    const doc = await pdfjsLib.getDocument({data:await blob.arrayBuffer()}).promise;
    if (seq !== exactPdfSerial || !S.pdfExact) { doc.destroy(); return; }
    const pages=[];
    const sourceIndex=buildPdfSourceIndex(pdfNodes());
    const dpr=Math.min(2,window.devicePixelRatio||1);
    for (let i=1;i<=doc.numPages;i++) {
      const page=await doc.getPage(i);
      const vp=page.getViewport({scale:S.zoom});
      const sheet=document.createElement("div");
      sheet.className="document-pdf-sheet";
      sheet.style.width=vp.width+"px";
      sheet.style.height=vp.height+"px";
      const layer=document.createElement("canvas");
      layer.className="document-pdf-paper";
      layer.width=Math.round(vp.width*dpr);
      layer.height=Math.round(vp.height*dpr);
      layer.style.width=vp.width+"px";
      layer.style.height=vp.height+"px";
      await page.render({canvasContext:layer.getContext("2d"),viewport:page.getViewport({scale:S.zoom*dpr})}).promise;
      sheet.appendChild(layer);
      const overlays=document.createElement("div");
      overlays.className="document-pdf-overlays";
      const contents=await page.getTextContent();
      for (const item of contents.items || []) {
        const node=pdfSourceNode(item.str,sourceIndex);
        if (!node) continue;
        const tx=pdfjsLib.Util.transform(vp.transform,item.transform);
        const h=Math.max(9,Math.hypot(tx[2],tx[3]));
        const hit=document.createElement("button");
        hit.type="button";hit.className="document-pdf-hit";
        hit.style.left=Math.max(0,tx[4])+"px";
        hit.style.top=Math.max(0,tx[5]-h)+"px";
        hit.style.width=Math.max(12,(item.width||10)*S.zoom)+"px";
        hit.style.height=(h+3)+"px";
        hit.title="Text auswählen: " + item.str + " · Doppelklick: bearbeiten";
        hit.onclick=ev=>{ ev.stopPropagation();select(node.id,"story"); };
        hit.ondblclick=ev=>{ ev.stopPropagation(); select(node.id,"story");
          document.querySelector('#propsForm textarea, #propsForm input')?.focus();
        };
        overlays.appendChild(hit);
      }
      sheet.appendChild(overlays);
      const footer=document.createElement("div");
      footer.className="document-pdf-label";
      footer.textContent=`Seite ${i} von ${doc.numPages} · verbindliche PDF-Ausgabe`;
      const wrap=document.createElement("div");wrap.className="document-pdf-wrap";
      wrap.append(sheet,footer);pages.push(wrap);
    }
    if (seq!==exactPdfSerial || !S.pdfExact) { doc.destroy(); return; }
    host.replaceChildren(...pages);
    if (exactPdfDocument) { try { await exactPdfDocument.destroy(); } catch(_e) {} }
    exactPdfDocument=doc;
    exactPdfLastKey=key;
    $("#chipPage").textContent = `${doc.numPages} PDF-Seite(n) · Originaldarstellung`;
    renderDocumentBlockNavigator();
  } catch(err) {
    if(seq===exactPdfSerial) {
      const error=document.createElement("div");error.className="document-pdf-error";
      error.textContent="PDF-Ansicht nicht verfügbar: " + err.message + ". Über „Direkt bearbeiten“ bleibt die Bearbeitung möglich.";
      host.replaceChildren(error);
      exactPdfLastKey=null;
    }
  }
}

/**
 * Marker für freien Canvas-Code: Die Zeichenposition ist im Vorschaublatt
 * nicht darstellbar, deshalb steht der Hinweis als Klick-Marke im Blattfuß –
 * nicht mittig über dem Text.
 */
function codeFlag(node, group) {
  const code = String(node.props?.python ?? node.props?.code ?? "");
  const lines = code.split("\n").map(s => s.trim()).filter(Boolean);
  const flag = document.createElement("button");
  flag.type = "button";
  flag.className = "code-flag" + (S.sel === node.id ? " active" : "");
  flag.textContent = "⟨Canvas-Code⟩";
  flag.title = "Freier Canvas-Code auf dieser Seite – die gezeichneten Inhalte "
    + "lassen sich in der Vorschau nicht abbilden.\nKlick öffnet die Eigenschaften."
    + (lines.length ? "\n\n" + lines.slice(0, 8).join("\n") : "");
  flag.addEventListener("click", ev => {
    ev.stopPropagation();
    select(node.id, "deco", group);
  });
  return flag;
}

/** Zentimeter-Lineal über dem Blatt – eine Teilung = 1 cm in Originalgröße. */
function buildRuler(paperW, pw, scale) {
  const ruler = document.createElement("div");
  ruler.className = "ruler";
  ruler.style.width = paperW + "px";

  const cmPx = 28.346456693 * scale;
  const totalCm = Math.floor(pw / 28.346456693);
  const labelEvery = cmPx >= 26 ? 1 : 5;
  for (let cm = 0; cm <= totalCm; cm++) {
    const left = cm * cmPx;
    if (left > paperW - 1) break;
    const tick = document.createElement("i");
    tick.style.left = left.toFixed(1) + "px";
    if (cm % 5 === 0) tick.className = "big";
    if (cm % labelEvery === 0 && left <= paperW - 16) {
      const lab = document.createElement("em");
      lab.textContent = String(cm);
      tick.appendChild(lab);
    }
    ruler.appendChild(tick);
  }
  ruler.title = `Lineal · Anzeige ${Math.round(scale * 100)} % · eine Teilung = 1 cm`
    + (Math.abs(scale - 1) < 0.001 ? "" : " (Klick auf die Prozentanzeige = 100 %)");
  return ruler;
}

/** Beschriftung unter jedem Blatt: Seitenzahl + Blattwechsel entfernen. */
function sheetLabel(pageIdx, total) {
  const label = document.createElement("div");
  label.className = "sheet-label";
  label.innerHTML = `<span class="badge">${pageIdx + 1}</span>`
    + `<span>Seite ${pageIdx + 1} von ${total}</span>`;

  if (pageIdx > 0) {
    const del = document.createElement("button");
    del.className = "btn ghost icon";
    del.type = "button";
    del.style.width = "22px"; del.style.height = "22px";
    del.title = "Blattwechsel (Seitenumbruch) entfernen";
    del.innerHTML = icon("i-trash");
    del.addEventListener("click", ev => {
      ev.stopPropagation();
      const idx = splitPages(S.spec.story)[pageIdx].start - 1;
      if (S.spec.story[idx] && S.spec.story[idx].type === "page_break") {
        snapshot();
        S.spec.story.splice(idx, 1);
        renderAll();
        scheduleValidate();
        toast("Blattwechsel entfernt – die Seiten sind wieder verbunden.");
      }
    });
    label.appendChild(del);
  }
  return label;
}

function toPt(v) {
  if (typeof v === "number") return v;
  if (v === null || v === undefined || v === "") return 0;
  if (typeof v === "boolean") return 0;

  const [pw, ph] = pagePoints || [595, 842];
  let text = String(v).trim();

  // Positionsausdrücke: "center"/"links" etc. besitzt die Ausrichtung selbst
  if (/^(left|right|center|centre|top|bottom|middle)$/i.test(text)) return 0;

  // Platzhalter durch Seitenwerte ersetzen
  text = text
    .replace(/\{(page_w|pw)\}/g, String(pw))
    .replace(/\{(page_h|ph)\}/g, String(ph))
    .replace(/\{margin_left\}/g, String(marginsPt.left))
    .replace(/\{margin_right\}/g, String(marginsPt.right))
    .replace(/\{margin_top\}/g, String(marginsPt.top))
    .replace(/\{margin_bottom\}/g, String(marginsPt.bottom));

  const m = text.match(/^\s*(-?\d+(?:[.,]\d+)?)\s*(pt|mm|cm|in)?\s*$/i);
  if (m) {
    const n = parseFloat(m[1].replace(",", "."));
    const u = (m[2] || "pt").toLowerCase();
    return n * ({ pt: 1, mm: 2.8346456693, cm: 28.346456693, in: 72 }[u] || 1);
  }

  // Rechenausdrücke: Einheiten in Zahlen umwandeln und auswerten
  const factor = { mm: 2.8346456693, cm: 28.346456693, in: 72, pt: 1, px: 1 };
  let expr = text.replace(/(\d+(?:\.\d+)?)\s*(mm|cm|in|pt|px)\b/gi,
                          (all, n, u) => `(${n}*${factor[u.toLowerCase()]})`)
                 .replace(/(\d+(?:\.\d+)?)%/g, "($1/100)");
  if (/[^\d+\-*/().,\s]/.test(expr)) return 0; // Fremdwörter/Platzhalter übrig
  expr = expr.replace(/,/g, ".");
  try {
    const r = Function(`"use strict";return (${expr})`)();
    return typeof r === "number" && isFinite(r) ? r : 0;
  } catch (e) { return 0; }
}

/* -------------------------------------------------- Story-Karten (Mini) */

function storyCard(node, scale, pageIdx = 0) {
  const desc = typeDesc(node.type) || { label: node.type, icon: "i_paragraph" };
  const el = document.createElement("div");
  el.className = "el" + (S.sel === node.id ? " selected" : "");
  el.dataset.id = node.id;
  el.innerHTML = `<span class="el-badge"><span class="move-handle" draggable="true"
      title="An diesem Griff ziehen, um den Baustein zu verschieben" aria-label="Baustein verschieben">${icon("i-grip")}</span>${elIcon(desc)}${esc(desc.label)}`
    + `<span class="del" data-del="1" title="Element löschen">${icon("i-trash")}</span></span>`;
  el.appendChild(miniPreview(node, desc, pageIdx));

  if (node.type === "columns_row") {
    el.classList.add("columns-container");
    const row = document.createElement("div");
    row.className = "columns-layout";
    const ratio = Math.max(15, Math.min(85, Number(node.props.leftPercent || 50)));
    row.style.gridTemplateColumns = `${ratio}fr ${100-ratio}fr`;
    row.style.columnGap = `calc(${toPt(node.props.gutter || "5mm") * scale}px)`;
    [0,1].forEach(slot => {
      const column = document.createElement("div");
      column.className = "columns-drop";
      column.dataset.column = String(slot);
      node.children.filter(ch => Number(ch.props?.layoutColumn || 0) === slot)
        .forEach(ch => column.appendChild(storyCard(ch, scale, pageIdx)));
      if (!column.children.length) {
        const hint = document.createElement("div");
        hint.className = "column-empty";
        hint.textContent = slot === 0 ? "Links: Element hier ablegen" : "Rechts: Element hier ablegen";
        column.appendChild(hint);
      }
      attachColumnDrop(column, node.id, slot);
      row.appendChild(column);
    });
    el.appendChild(row);
  } else if (node.type !== "table" && node.children && node.children.length) {
    el.classList.add("has-children");
    node.children.forEach(c => el.appendChild(storyCard(c, scale, pageIdx)));
  }

  el.addEventListener("click", ev => {
    if (ev.target.closest('[contenteditable="true"]')) return;
    if (ev.target.closest("[data-del]")) { ev.stopPropagation(); if (!S.documentMode) removeNode(node.id); return; }
    ev.stopPropagation();
    // Ein Klick auf den bislang fest eingebauten Girocode löst ihn aus
    // dem Spaltenlayout. Danach kann er sofort frei gezogen werden.
    if (node.type === 'image' && node.props?.sortwareImageId === 'zahlung.qr'
        && !S.outputMode) { floatGirocode(node); return; }
    if (S.documentMode) {
      // No DOM replacement between first click and double click: essential
      // for real inline writing rather than an unreliable selection widget.
      S.sel = node.id; S.selKind = "story";
      document.querySelectorAll(".el.selected").forEach(x=>x.classList.remove("selected"));
      el.classList.add("selected");
      renderProps();
    } else select(node.id, "story");
  });
  if (typeof installNativeEditing === "function") installNativeEditing(el, node);
  if (S.documentMode && node.type === "image"
      && node.props?.sortwareImageId !== 'zahlung.qr') installDocumentInteractions(el, node);
  attachDrop(el, node.id, false);
  return el;
}

/** Replace images on a document instance; text and cells use native_editor.js. */
function installDocumentInteractions(el, node) {
  if (node.type === "image") {
    const img = el.querySelector(".mini-img");
    if (!img) return;
    img.title="Doppelklick: Bild durch lokale PNG/JPG-Datei ersetzen · Ziehgriff: verschieben";
    img.addEventListener("dblclick", ev => {
      ev.stopPropagation();
      const input=document.createElement("input");input.type="file";input.accept="image/png,image/jpeg";
      input.onchange = () => {
        const file=input.files?.[0]; if(!file) return;
        if (file.size > 5_000_000) return toast("Bild größer als 5 MB", "warn");
        const reader=new FileReader();
        reader.onload=()=>{
          snapshot(); node.props.file=reader.result;
          delete node.props.sortwareImageId;
          setDirty(true);renderCanvas();renderProps();scheduleValidate();
        };
        reader.readAsDataURL(file);
      };
      input.click();
    });
  }
}
function documentNodeToReportlab(node) {
  if (typeof nativeMarkup === "function") return nativeMarkup(node);
  if (node.nodeType === Node.TEXT_NODE) return esc(node.textContent || "");
  if (node.nodeType !== Node.ELEMENT_NODE) return "";
  const tag = node.tagName.toLowerCase();
  const inner = Array.from(node.childNodes).map(documentNodeToReportlab).join("");
  if (["b","strong"].includes(tag)) return `<b>${inner}</b>`;
  if (["i","em"].includes(tag)) return `<i>${inner}</i>`;
  if (tag === "u") return `<u>${inner}</u>`;
  if (tag === "br") return "<br/>";
  return inner + (["div","p"].includes(tag) ? "<br/>" : "");
}

/** Reine Anzeige von Demowerten. Die gespeicherte Vorlage behält stets
 * ihre {{...}}-Platzhalter; nur der Blatt-Canvas wird damit gefüllt. */
function demoText(value, row = null) {
  if (!S.sortware || !S.sortwareDemo || typeof value !== "string") return value;
  if (S.spec?.word_import) {
    const aliases = {titel:"beleg.titel", typ:"beleg.typ", nummer:"beleg.nummer",
      nummer_label:"beleg.nummer_label", datum:"beleg.datum", bearbeiter:"beleg.bearbeiter", faellig:"beleg.faellig",
      bestellnr:"beleg.bestellnr", summe_brutto:"beleg.gesamt", bemerkung:"beleg.bemerkung",
      intro_text:"beleg.intro_text", footer_notes:"beleg.footer_notes", zahlung_zeilen:"beleg.zahlung_info"};
    const wordValues=S.sortwareDemo.word_values || {};
    const wordRow=row || S.sortwareDemo.word_rows?.[0] || {};
    const resolve=key=>{
      if (Object.prototype.hasOwnProperty.call(wordRow,key)) return wordRow[key];
      if (key.startsWith('item.')) return wordRow[key.slice(5)] ?? '';
      if (Object.prototype.hasOwnProperty.call(wordValues,key)) return wordValues[key];
      if (S.sortwareDemo.custom?.[key] !== undefined) return S.sortwareDemo.custom[key];
      const path=aliases[key] || (key.startsWith('empfaenger.') ? key.replace('empfaenger.','kunde.') : key);
      return path.split('.').reduce((data,part)=>data && typeof data==='object'?data[part]:undefined,S.sortwareDemo) ?? '';
    };
    const condition=/\{\{\s*#([\w.]+)\s*\}\}([\s\S]*?)\{\{\s*\/\1\s*\}\}/g;
    for(let i=0;i<20;i++) { const next=value.replace(condition,(_all,key,body)=>resolve(key)?body:'');if(next===value)break;value=next; }
    value=value.replace(/\{\{\s*([\w.]+)\s*\}\}/g,(_all,key)=>String(resolve(key)));

  }
  return value.replace(/\{\{\s*([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*){1,3})\s*\}\}/g, (all, path) => {
    const segs = path.split(".");
    if (!["firma", "kunde", "beleg", "position", "custom", "formular"].includes(segs[0])) return all;
    let data = segs[0] === "position" ? row : S.sortwareDemo[segs[0]];
    if (segs[0] === "custom" || segs[0] === "formular") {
      return String(S.sortwareDemo.custom?.[segs.slice(1).join(".")] ?? "Demo " + segs.slice(1).join(" "));
    }
    for (const seg of segs.slice(1)) {
      if (!data || typeof data !== "object" || seg.startsWith("_")) return "";
      data = data[seg];
    }
    return (typeof data === "string" || typeof data === "number") ? String(data) : "";
  });
}

function sortwareColumnList(raw) {
  const fallback = "nr:Pos;name:Artikel;menge:Menge;preis_fmt:Einzelpreis;gesamt_fmt:Gesamt";
  return String(raw || fallback).split(";").slice(0, 24).map(part => {
    const idx = part.indexOf(":");
    const key = (idx < 0 ? part : part.slice(0, idx)).trim().replace(/^position\./, "");
    const title = (idx < 0 ? key : part.slice(idx + 1).trim()) || key;
    return { key, title };
  }).filter(col => /^[a-zA-Z_]\w*$/.test(col.key));
}

function canvasTableData(props) {
  if (S.sortware && S.sortwareDemo && props.sortwareRows) {
    const columns = sortwareColumnList(props.sortwareColumns);
    const source = String(props.sortwareRows);
    const rows = source === "positionen" ? (S.sortwareDemo.positionen || []).slice(0,5)
      : source.startsWith("formular.")
        ? (S.sortwareDemo.formular?.[source.slice(8)] || []) : [];
    const examples = rows.length ? rows : (source !== "positionen"
      ? [Object.fromEntries(columns.map(c=>[c.key,"Demo " + c.title]))] : []);
    return [[...columns.map(c=>c.title)], ...examples.map(row =>
      columns.map(c => source === "positionen" ? demoText(`{{position.${c.key}}}`,row)
        : String(row[c.key] ?? "")))];
  }
  return (Array.isArray(props.data) ? props.data : []).map(row =>
    (Array.isArray(row) ? row : []).map(cell => demoText(cell)));
}

function tableLengthList(value) {
  if (Array.isArray(value)) return value;
  if (typeof value !== "string") return [];
  return value.split(value.includes(";") ? ";" : ",").map(item => item.trim()).filter(Boolean);
}

/** Use the same point units and (column,row) commands as the PDF renderer.
 * Keep a matrix before merging cells so later commands retain their indices. */
function applyMiniTableGeometry(table, props) {
  const px = value => `calc(${toPt(value)}px * var(--z,1))`;
  const rows = Array.from(table.rows);
  const cells = rows.map(row => Array.from(row.cells));
  const widths = tableLengthList(props.colWidths).map(toPt);
  const heights = tableLengthList(props.rowHeights);
  if (widths.length && widths.every(w => w > 0)) {
    const group = document.createElement("colgroup");
    widths.forEach(width => {
      const col = document.createElement("col"); col.style.width = px(width); group.appendChild(col);
    });
    table.prepend(group);
    table.style.width = px(widths.reduce((sum, width) => sum + width, 0));
    table.style.tableLayout = "fixed";
  }
  if (props.wordIndent !== undefined) table.style.marginLeft = px(props.wordIndent);
  rows.forEach((row, index) => {
    const height = heights[index];
    if (height !== null && height !== undefined) row.style.height = px(height);
  });
  const colCount = Math.max(0, ...cells.map(row => row.length));
  const index = (value, length) => Number(value) < 0 ? length + Number(value) : Number(value);
  for (const [rawName, start, end, value, color] of props.commands || []) {
    if (!Array.isArray(start) || !Array.isArray(end)) continue;
    const name = String(rawName).toUpperCase();
    const c1 = index(start[0], colCount), r1 = index(start[1], rows.length);
    const c2 = index(end[0], colCount), r2 = index(end[1], rows.length);
    if (name === "SPAN") {
      const origin = cells[r1]?.[c1];
      if (!origin) continue;
      origin.colSpan = c2 - c1 + 1; origin.rowSpan = r2 - r1 + 1;
      for (let r = r1; r <= r2; r++) for (let c = c1; c <= c2; c++) {
        if (r !== r1 || c !== c1) { const cell = cells[r]?.[c]; if (cell) cell.style.display = "none"; }
      }
      continue;
    }
    for (let r = r1; r <= r2; r++) for (let c = c1; c <= c2; c++) {
      const cell = cells[r]?.[c]; if (!cell) continue;
      const padding = {LEFTPADDING:"paddingLeft", RIGHTPADDING:"paddingRight", TOPPADDING:"paddingTop", BOTTOMPADDING:"paddingBottom"}[name];
      if (padding) cell.style[padding] = px(value);
      if (name === "BACKGROUND") cell.style.backgroundColor = String(value);
      if (name === "TEXTCOLOR") cell.style.color = String(value);
      if (name === "VALIGN") cell.style.verticalAlign = ({MIDDLE:"middle",BOTTOM:"bottom"})[value] || "top";
      if (name === "ALIGN") cell.style.textAlign = String(value).toLowerCase();
      const edges = {GRID:["Top","Right","Bottom","Left"], BOX:[...(r===r1?["Top"]:[]),...(r===r2?["Bottom"]:[]),...(c===c1?["Left"]:[]),...(c===c2?["Right"]:[])],
        LINEABOVE:["Top"],LINEBELOW:["Bottom"],LINEBEFORE:["Left"],LINEAFTER:["Right"]}[name];
      for (const edge of edges || []) {
        cell.style.setProperty(`border-${edge.toLowerCase()}-width`, px(value), "important");
        cell.style.setProperty(`border-${edge.toLowerCase()}-style`, "solid", "important");
        cell.style.setProperty(`border-${edge.toLowerCase()}-color`, String(color || "#000"), "important");
      }
    }
  }
}

function applyMiniTextStyle(box, node) {
  const p = node.props || {};
  const base = (S.spec?.styles || {})[p.style || ""] || {};
  const fallback = node.type === "heading" ? {fontSize:18, fontName:"Helvetica-Bold"} : {fontSize:10};
  const normAlign = a => ({0:"left",1:"center",2:"right",4:"justify"}[a] || String(a || "").toLowerCase());
  const alignment = normAlign(p.align || p.alignment || base.alignment || "left");
  box.style.textAlign = ["left","right","center","justify"].includes(alignment) ? alignment : "left";
  const pts = Number(p.fontSize || p.size || base.fontSize || fallback.fontSize);
  if (Number.isFinite(pts) && pts > 0) box.style.fontSize = `calc(${pts}px * var(--z,1))`;
  const leading = Number(p.leading || base.leading);
  if (Number.isFinite(leading) && leading > 0 && pts > 0) box.style.lineHeight = String(leading / pts);
  const color = p.textColor || p.color || base.textColor;
  if (color && /^(#[0-9a-f]{3,8}|rgb\()/i.test(String(color))) box.style.color = color;
  const font = String(p.fontName || p.font || base.fontName || fallback.fontName || "");
  if (/Courier/i.test(font)) box.style.fontFamily = "Courier New, monospace";
  else if (/Times/i.test(font)) box.style.fontFamily = "Times New Roman, serif";
  else box.style.fontFamily = "Helvetica, Arial, sans-serif";
  if (/Bold/i.test(font) || node.type === "heading") box.style.fontWeight = "700";
  if (/Italic|Oblique/i.test(font)) box.style.fontStyle = "italic";
  const above = Number(p.spaceBefore ?? base.spaceBefore ?? 0);
  const below = Number(p.spaceAfter ?? base.spaceAfter ?? 0);
  box.style.marginTop = `calc(${Math.max(0,above)}px * var(--z,1))`;
  box.style.marginBottom = `calc(${Math.max(0,below)}px * var(--z,1))`;
}

function miniPreview(node, desc, pageIdx = 0) {
  const p = node.props || {};
  const box = document.createElement("div");
  box.className = "mini";

  const set = html => { box.innerHTML = html; return box; };
  const text = v => esc(String(v ?? "")).replace(/\n/g, "<br>");

  switch (node.type) {
    case "heading": {
      const lvl = +(p.level ?? 0);
      box.classList.add("mini-h" + Math.min(3, lvl + 1));
      box.innerHTML = markup(demoText(p.text || "Überschrift"));
      applyMiniTextStyle(box, node);
      return box;
    }
    case "paragraph":
      box.className = "mini mini-p";
      box.innerHTML = markup(demoText(p.text ?? ""));
      applyMiniTextStyle(box, node);
      return box;
    case "spacer":
      box.className = "mini-spacer";
      box.title = "Abstand " + (p.height ?? "");
      box.style.height = `calc(${Math.max(0, toPt(p.height ?? 14))}px * var(--z,1))`;
      box.style.marginTop = `calc(${toPt(p.spaceBefore)}px * var(--z,1))`;
      box.style.marginBottom = `calc(${toPt(p.spaceAfter)}px * var(--z,1))`;
      return box;
    case "hr":
      box.className = "mini-hr" + (p.dash ? " dashed" : "");
      return box;
    case "list": {
      const items = Array.isArray(p.items) ? p.items : [];
      const tag = ["1", "a", "A", "i", "I"].includes(p.bulletType) ? "ol" : "ul";
      box.className = "mini-list";
      box.innerHTML = `<${tag}>` + items.map(i => `<li>${markup(demoText(i))}</li>`).join("") + `</${tag}>`;
      return box;
    }
    case "preformatted":
      box.className = "mini-block";
      box.textContent = String(demoText(p.text || "")).slice(0, 300);
      return box;
    case "cond_page_break":
      box.className = "mini-cond";
      box.textContent = "Umblättern, wenn < " + (p.height || "40mm") + " übrig";
      return box;
    case "frame_break":
      box.className = "mini-cond";
      box.textContent = "→ nächste Spalte";
      return box;
    case "next_page_template":
      box.className = "mini-cond";
      box.textContent = "Seitenvorlage: " + (p.name || "main");
      return box;
    case "toc":
      box.className = "mini-toc";
      box.innerHTML = `<div style="font-weight:600">${text(p.title || "Inhalt")}</div>`
        + '<div class="row"><span>1 Einführung</span><span>1</span></div>'
        + '<div class="row"><span>1.1 Details</span><span>2</span></div>'
        + '<div class="row"><span>2 Anhang</span><span>5</span></div>';
      return box;
    case "page_number":
      box.className = "mini-page-no";
      box.textContent = (p.text || "Seite {page} von {pages}")
        .replace(/\{page\}/g, String(pageIdx + 1))
        .replace(/\{pages\}/g, String(pageCount || "?"));
      return box;
    case "table": {
      const data = canvasTableData(p);
      const cols = Math.max(1, ...data.map(r => (r || []).length));
      let html = '<table>';
      data.forEach((row, r) => {
        html += "<tr" + (p.altRow && r % 2 ? ' class="alt"' : "") + ">";
        for (let c = 0; c < cols; c++) {
          const source = (row || [])[c];
          const cell = source?.nodes
            ? (node.children || []).filter(child => source.nodes.includes(child.id))
                .map(child => miniPreview(child, typeDesc(child.type), pageIdx).outerHTML).join("")
            : markup(source ?? "");
          html += (r === 0 && p.headerRow !== false) ? `<th>${cell}</th>` : `<td>${cell}</td>`;
        }
        html += "</tr>";
      });
      box.className = "mini-table";
      const result = set(html + "</table>");
      const tab = result.querySelector("table");
      tab.style.setProperty("--sortware-header-color", p.headerColor || "#4a145f");
      tab.style.setProperty("--sortware-header-text", p.headerTextColor || "#ffffff");
      tab.style.setProperty("--sortware-border", p.borderColor || "#c9c9c9");
      tab.style.setProperty("--sortware-alt", p.altColor || "#f2f2f2");
      tab.classList.toggle("no-grid", p.borders === "none");
      tab.classList.toggle("only-rows", p.borders === "horizontal");
      tab.classList.toggle("only-cols", p.borders === "vertical");
      applyMiniTableGeometry(tab, p);
      return result;
    }
    case "columns_row": {
      box.className = "mini-columns-preview";
      const ratio = Math.max(15, Math.min(85, Number(p.leftPercent || 50)));
      box.style.gridTemplateColumns = `${ratio}fr ${100-ratio}fr`;
      box.innerHTML = `<span>Spalte links</span><span>Spalte rechts</span>`;
      return box;
    }
    case "image": {
      box.className = "mini-img";
      let src = String(p.file || "");
      const imageId = String(p.sortwareImageId || "");
      if (S.sortwareDemo && imageId === "firma.logo" && S.sortwareDemo.firma?.logo_b64) {
        src = "data:image/png;base64," + S.sortwareDemo.firma.logo_b64;
      } else if (S.sortwareDemo && imageId.startsWith("bild.")) {
        src = S.sortwareDemo.custom?.[imageId] || src;
      }
      const imageWidth = toPt(p.width || "80mm");
      const imageHeight = toPt(p.height || "");
      if (imageWidth > 0) box.style.width = `min(100%,calc(${imageWidth}px * var(--z,1)))`;
      if (imageHeight > 0) box.style.height = `calc(${imageHeight}px * var(--z,1))`;
      box.style.backgroundSize = "contain";
      box.style.marginLeft = p.hAlign === "right" ? "auto" : p.hAlign === "center" ? "auto" : "0";
      box.style.marginRight = p.hAlign === "left" || p.hAlign === "center" ? "auto" : "0";
      if (/^data:image\//.test(src)) box.style.backgroundImage = `url(${src})`;
      box.innerHTML = /^data:image\//.test(src) ? "" : icon("i-image") +
        `<span class="logo-placeholder">${S.documentMode ? "Kein Bild ausgewählt" : imageId ? "Bild-ID: " + esc(imageId) : "Hier Bild einfügen"}</span>`;
      return box;
    }
    case "drawing": {
      box.className = "mini-svg";
      box.innerHTML = drawingSvg(p);
      return box;
    }
    case "chart_line": case "chart_bar": {
      box.className = "mini-chart";
      const dynamic = String(p.sortwareChartSource || "");
      const metric = dynamic.startsWith("positionen.") ? dynamic.split(".")[1] : null;
      const series = metric && S.sortwareDemo ? [(S.sortwareDemo.positionen || []).slice(0,12).map(v => Number(v[metric]) || 0)] : (Array.isArray(p.data) ? p.data : []);
      const cols = Math.max(...series.map(s => (s || []).length), 1);
      const flat = new Array(cols).fill(0);
      series.forEach(s => (s || []).forEach((v, i) => { flat[i] = Math.max(flat[i], +v || 0); }));
      const max = Math.max(...flat, 1);
      box.innerHTML = flat.map(v => `<i style="height:${Math.round((v / max) * 44) + 4}px"></i>`).join("");
      return box;
    }
    case "chart_pie": {
      box.className = "mini-pie";
      const field = String(p.sortwareChartSource || "").split(".")[1];
      const values = p.sortwareChartSource && S.sortwareDemo
        ? (S.sortwareDemo.positionen || []).slice(0,12).map(item => Number(item[field]) || 0)
        : (Array.isArray(p.data) ? p.data : []);
      const total = values.reduce((sum,val) => sum+Math.max(0,Number(val)||0),0) || 1;
      let start = 0;
      const colors = ["#4a145f", "#7a349b", "#ae95b7", "#d7a94f", "#a4b5ac"];
      const stops = values.map((val,i) => {
        const end = start + Math.max(0,Number(val)||0)/total*100;
        const entry = `${colors[i%colors.length]} ${start.toFixed(2)}% ${end.toFixed(2)}%`;
        start = end;
        return entry;
      });
      if (stops.length) box.style.background = `conic-gradient(${stops.join(",")})`;
      return box;
    }
    case "keep_together":
      box.className = "mini-keep";
      box.innerHTML = '<div class="mini-cond" style="padding-top:2px">wenn möglich auf einer Seite halten</div>';
      return box;
    case "python": case "raw_flowable":
      box.className = "mini-block";
      box.textContent = (p.code || p.expression || "").slice(0, 260);
      return box;
    default:
      box.className = "mini-p";
      box.innerHTML = markup(demoText(p.text || desc.label));
      return box;
  }
}

function markup(s, literal = false) {
  // Erlaubtes ReportLab-Markup grob als HTML zeigen
  const html = esc(s)
    .replace(/&amp;#160;/g, "&#160;")
    .replace(/&lt;b&gt;/g, "<b>").replace(/&lt;\/b&gt;/g, "</b>")
    .replace(/&lt;i&gt;/g, "<i>").replace(/&lt;\/i&gt;/g, "</i>")
    .replace(/&lt;u&gt;/g, "<u>").replace(/&lt;\/u&gt;/g, "</u>")
    .replace(/&lt;br\s*\/?&gt;/g, "<br>")
    .replace(/&lt;font\b(.*?)&gt;/gi, (_all, encoded) => {
      const attrs = encoded.replace(/&quot;/g, '"').replace(/&#39;/g, "'");
      const styles = [];
      const size = attrs.match(/\bsize=["']([\d.]+)["']/i);
      const color = attrs.match(/\bcolor=["'](#[0-9a-f]{3,8})["']/i);
      const font = attrs.match(/\bname=["']([A-Za-z_ -]+)["']/i);
      if (size) styles.push(`font-size:calc(${Math.max(1, Math.min(200, Number(size[1]) || 10))}px * var(--z,1))`);
      if (color) styles.push(`color:${color[1]}`);
      if (font) styles.push(`font-family:${font[1].replace(/^Word_/, "").replace(/_/g," ")},sans-serif`);
      return `<span${font ? ` data-rl-font="${esc(font[1])}"` : ""}${size ? ` data-rl-size="${esc(size[1])}"` : ""} style="${styles.join(";")}">`;
    })
    .replace(/&lt;\/font&gt;/g, "</span>")
    .replace(/&lt;(\/?)(strong|em)&gt;/gi, "<$1$2>")
    .replace(/&amp;(amp|lt|gt|quot|apos|nbsp|#\d+|#x[\da-f]+);/gi, "&$1;");
  if (literal) return html;
  return html
    .replace(/\{page\}/g, "1").replace(/\{pages\}/g, "?")
    .replace(/\{(title|author|subject)\}/gi, (m, k) => esc(S.spec.meta[k] || m))
    .replace(/\{date\}/g, new Date().toLocaleDateString("de-DE"));
}

function drawingSvg(p) {
  const w = +(p.width || 400), h = +(p.height || 200);
  const shapes = Array.isArray(p.shapes) ? p.shapes : [];
  let inner = "";
  shapes.forEach(s => {
    if (s.type === "rect")
      inner += `<rect x="${s.x}" y="${s.y}" width="${s.width}" height="${s.height}" fill="${s.fill || "none"}" stroke="${s.stroke || "none"}"/>`;
    else if (s.type === "line")
      inner += `<line x1="${s.x1}" y1="${s.y1}" x2="${s.x2}" y2="${s.y2}" stroke="${s.stroke || "#000"}" stroke-width="${s.width || 1}"/>`;
    else if (s.type === "circle")
      inner += `<circle cx="${s.cx}" cy="${s.cy}" r="${s.r}" fill="${s.fill || "none"}" stroke="${s.stroke || "none"}"/>`;
    else if (s.type === "string")
      inner += `<text x="${s.x}" y="${s.y}" font-size="${s.size || 10}" fill="${s.fill || "#000"}">${esc(s.text || "")}</text>`;
    else if (s.type === "polyline" && Array.isArray(s.points))
      inner += `<polyline points="${s.points.map(pt => pt.join(",")).join(" ")}" fill="none" stroke="${s.stroke || "#000"}"/>`;
    else if (s.type === "polygon" && Array.isArray(s.points))
      inner += `<polygon points="${s.points.map(pt => pt.join(",")).join(" ")}" fill="${s.fill || "none"}" stroke="${s.stroke || "none"}"/>`;
  });
  return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="xMidYMid meet" style="height:56px;width:100%">${inner}</svg>`;
}

/* ------------------------------------------------- Dekorationsebene */

function headerPositions(p) {
  const output = p._output || {};
  const positions = {...p._positions};
  // Ignore the previous compact system defaults, like the PDF renderer.
  const company = positions.company_text;
  const logo = positions.logo;
  if (company?.x === 131 && company.width === 54 && Object.keys(company).length === 2 &&
      logo?.x === 85 && (Object.keys(logo).length === 1 ||
      (Object.keys(logo).length === 4 && logo.top === 12 && logo.width === 40 && logo.height === 22))) {
    delete positions.logo;
    delete positions.company_text;
  }
  for (const layer of [output.format_spec?.output_format?.positions || output.format_positions,
                       p._instance_positions]) {
    for (const [field, changes] of Object.entries(layer || {}))
      positions[field] = {...positions[field], ...changes};
  }
  return positions;
}


function headerAlignmentX(align, x, width, pageWidth) {
  const edge = Math.min(25 * 72 / 25.4, pageWidth * .12);
  return ({left: edge, center: (pageWidth - width) / 2, right: pageWidth - edge - width})[align] ?? x;
}

function headerText(props, field) {
  return demoText(String(props[field] || '')).split(/<br\s*\/?>|\n/i).filter(line => {
    const plain = line.replace(/<[^>]*>/g, '').replace(/&nbsp;/g, ' ').trim();
    return plain && !(field === 'details_text' && ['Referenz:', 'Fällig am:', 'Kundennummer:', 'Bearbeiter:'].includes(plain));
  }).join('<br/>');
}
function headerLogo(p) {
  if (p.sortwareImageId === 'firma.logo' && S.sortwareDemo?.firma?.logo_b64)
    return 'data:image/png;base64,' + S.sortwareDemo.firma.logo_b64;
  return /^data:image\/(png|jpeg);base64,/.test(p.file || '') ? p.file : '';
}

function headerPreviewGeometry(p, width, first) {
  const mm=72/25.4, left=Math.min(25*mm,width*.12), right=width-left;
  const output=p._output || {};
  const positions=headerPositions(p);
  const styles=output.format_spec?.output_format?.styles || output.format_styles || {};
  const half=Math.max(80,(right-left-24)/2), regions=[];
  const measure=document.createElement('div');
  Object.assign(measure.style,{position:'absolute',visibility:'hidden',fontFamily:'Helvetica,Arial,sans-serif',left:'-10000px'});
  document.body.appendChild(measure);
  const text=(field,x,top,w,align=0,size=10)=>{
    const custom=positions[field] || {};
    x=(custom.x ?? x/mm)*mm;top=(custom.top ?? top/mm)*mm;w=(custom.width ?? w/mm)*mm;
    x=headerAlignmentX(custom.align,x,w,width);
    const style=styles[field] || {};size=Number(style.fontSize || size);
    align=({left:0,center:1,right:2})[custom.align || style.align] ?? align;
    const font=({Helvetica:'Helvetica,Arial,sans-serif','Times-Roman':'Times New Roman,serif',Courier:'Courier New,monospace'})[style.fontName] || 'Helvetica,Arial,sans-serif';
    measure.style.fontFamily=font;
    measure.style.width=w+'px';measure.style.fontSize=size+'px';measure.style.lineHeight='1.25';
    const value=headerText(p,field);
    measure.innerHTML=markup(value);
    const height = value ? measure.getBoundingClientRect().height : 0;
    if (height || S.outputMode)
      regions.push({field,x,top,width:w,height,size,align,font,color:style.color || '#333333'});
    return height ? top + height : 0;
  };
  const gap = 4 * mm;
  const logoEnd = p.show_logo !== false && headerLogo(p)
    ? ((positions.logo?.top ?? 12) + (positions.logo?.height ?? 22)) * mm : 0;
  const companyEnd=text('company_text',right-half,12*mm,half,2);
  const compactTop = Math.max(12 * mm, Math.max(companyEnd, logoEnd) + gap);
  let detailsTop = compactTop, windowEnd = 0;
  if (first && output.art === 'brief' && output.umschlag !== 'ohne-fenster') {
    const envelopes={'din-lang':[45,40],'c6-5':[50,40],c5:[55,45],c4:[55,45]};
    const [top,h] = output.brief_form === 'A' ? [27,45] : envelopes[output.umschlag] || [45,45];
    const geometry = p._address_geometry;
    const addressX = (geometry?.text_x_mm ?? 25) * mm;
    const addressTop = (geometry?.address_top_mm ?? top + Math.max(8, h - 27.3)) * mm;
    const senderEnd = text('sender_text',addressX,addressTop-9*mm,80*mm,0,7);
    const recipientEnd = text('recipient_text',addressX,addressTop,77*mm);
    if (senderEnd || recipientEnd) detailsTop = addressTop;
    if (recipientEnd) windowEnd = ((geometry?.body_top_mm ?? top + Math.max(45, h) + 10) - 10) * mm;
  } else if (first) text('recipient_text',left,compactTop,half);
  text('details_text',right-half,detailsTop,half,2);
  measure.remove();
  const end = Math.max(logoEnd, windowEnd, ...regions.map(r => r.height ? r.top + r.height : 0));
  return {regions, bottom: end ? end + gap : 0};
}

/** Dekorationen, die auf einer bestimmten Seite gelten. */
function decosForPage(pageIdx) {
  const decorations = (activeCanvasSpec || S.spec).decorations;
  const picks = (decorations.all || []).map(n => [n, "all"]);
  if (pageIdx === 0) {
    (decorations.first || []).forEach(n => picks.push([n, "first"]));
  } else {
    (decorations.later || []).forEach(n => picks.push([n, "later"]));
  }
  return picks;
}

function renderDecoLayer(layer, scale, pageIdx, total = 0) {
  layer.innerHTML = "";
  const [, ph] = pagePoints;
  // Freier Canvas-Code wird nicht auf dem Blatt nachgebildet (Position und
  // Inhalt sind nicht vorhersagbar) – er steht als Marker im Blattfuß.
  decosForPage(pageIdx)
    .filter(([node]) => node.type !== "code")
    .forEach(([node, group]) => {
      layer.appendChild(decoBox(node, group, scale, ph, pageIdx, total));
    });
}

function decoBox(node, group, scale, pageH, pageIdx = 0, total = 0) {
  const p = node.props || {};
  const desc = typeDesc(node.type) || { label: node.type, icon: "i_text" };
  const box = document.createElement("div");
  box.className = "deco" + (S.sel === node.id ? " selected" : "");
  box.dataset.id = node.id;
  const groupLabel = { all: "jede Seite", first: "erste Seite", later: "Folgeseiten" }[group];
  box.title = `${desc.label} · ${groupLabel} · Seite ${pageIdx + 1}`;

  // y ist der Abstand vom Blattfuß (ReportLab-Koordinaten). Die Deko-Ebene
  // ist exakt so hoch wie das Blatt, deshalb gilt durchgehend:
  //   Abstand von oben = Blatthöhe − y − Höhe der Deko.
  // Damit sitzen Fuß- und Kopfzeilen auch dann korrekt, wenn der Satzspiegel
  // beim Überlauf mitwächst.
  const topFor = (py, h) => (pageH - py - h) * scale + "px";

  const x = toPt(p.x ?? p.x1 ?? 0);
  const y = toPt(p.y ?? p.y1 ?? 0);

  if (node.type === 'document_header') {
    box.classList.add('document-header');box.style.whiteSpace='normal';
    box.style.left='0';box.style.top='0';box.style.width=pagePoints[0]*scale+'px';
    const {regions, bottom} = canvasHeaders.get(node.id)[pageIdx === 0 ? 0 : 1];
    box.style.height=bottom*scale+'px';
    for (const region of regions) {
      const text=document.createElement('div');text.style.position='absolute';
      text.style.left=region.x*scale+'px';text.style.top=region.top*scale+'px';
      text.style.width=region.width*scale+'px';text.style.fontSize=region.size*scale+'px';
      text.style.lineHeight='1.25';text.style.textAlign=region.align===2?'right':(region.align===1?'center':'left');
      text.style.fontFamily=region.font || 'Helvetica,Arial,sans-serif';text.style.color=region.color || '#333';
      text.innerHTML=markup(headerText(p,region.field));
      if(S.outputMode){
        text.classList.add('output-region');text.dataset.field=region.field;
        text.title='Bereich auswählen / verschieben · '+(OUTPUT_HEADER_FIELDS.find(f=>f[0]===region.field)?.[1] || region.field);
        if(S.outputField===region.field)text.classList.add('active');
        outputAttachRegion(text,node,group,region.field,region,scale,pageIdx);
      } else if ((S.documentMode || S.sortware) && typeof nativeEditable === 'function') {
        text.classList.add('header-edit-target', 'header-inline-editor');
        headerEditor(text, node, region.field, {
          keepDisplay: S.documentMode,
          commit: () => { headerReflowPending = true; },
          afterBlur: () => setTimeout(() => {
            if (headerReflowPending && !document.activeElement?.closest('.header-inline-editor'))
              renderCanvas();
          }, 0)
        });
      }
      box.appendChild(text);
    }
    const logo = headerLogo(p);
    if(p.show_logo!==false && (logo || S.outputMode)){
      const positions=headerPositions(p);
      const r={x:25,top:12,width:40,height:22,...positions.logo};
      const logoX=headerAlignmentX(r.align,toPt(r.x+'mm'),toPt(r.width+'mm'),pagePoints[0]);
      const holder=document.createElement('div');holder.className='output-logo-holder';
      Object.assign(holder.style,{position:'absolute',left:logoX*scale+'px',top:toPt(r.top+'mm')*scale+'px',
        width:toPt(r.width+'mm')*scale+'px',height:toPt(r.height+'mm')*scale+'px'});
      if(logo){const img=document.createElement('img');img.src=logo;img.draggable=false;
        Object.assign(img.style,{width:'100%',height:'100%',objectFit:'contain',objectPosition:(r.align || 'left')+' center'});holder.appendChild(img);}
      else holder.textContent='Firmenlogo';
      if(S.outputMode){
        holder.classList.add('output-region');holder.dataset.field='logo';
        if(S.outputField==='logo')holder.classList.add('active');
        holder.title='Firmenlogo auswählen / verschieben';
        outputAttachRegion(holder,node,group,'logo',{
          x:toPt(r.x+'mm'),top:toPt(r.top+'mm'),width:toPt(r.width+'mm'),height:toPt(r.height+'mm')},scale,pageIdx);
      } else if (S.documentMode) headerEditTarget(holder,node,group,'logo');
      box.appendChild(holder);
    }
  } else if (node.type === "word_band") {
    box.style.left = x * scale + "px";
    box.style.top = (pageH - y) * scale + "px";
    box.style.width = toPt(p.width || "170mm") * scale + "px";
    if (p.footerAnchor) box.style.transform = "translateY(-100%)";
    for (const child of node.children || []) {
      const mini=miniPreview(child,typeDesc(child.type),pageIdx);box.appendChild(mini);
      if(typeof nativeEditable==='function'&&['paragraph','heading'].includes(child.type))nativeEditable(mini,child);
      if(typeof installNativeEditing==='function'&&child.type==='table')installNativeEditing(mini,child);
    }
  } else if (node.type === "line") {
    const x2 = toPt(p.x2 ?? 0), y2 = toPt(p.y2 ?? 0);
    box.style.left = Math.min(x, x2) * scale + "px";
    box.style.top = topFor(y, 0);
    box.style.width = Math.max(2, Math.abs(x2 - x) * scale) + "px";
    box.style.height = Math.max(1, toPt(p.thickness ?? 1) * scale) + "px";
    if (p.dash) {
      box.style.background = "none";
      box.style.borderTop = `1px dashed ${p.color || "#3c3c3c"}`;
    } else {
      box.style.background = p.color || "#3c3c3c";
    }
  } else if (node.type === "rect" || node.type === "image") {
    const w = toPt(p.width ?? 0), h = toPt(p.height ?? 0);
    box.style.left = x * scale + "px";
    box.style.top = topFor(y, h);
    box.style.width = w * scale + "px";
    box.style.height = h * scale + "px";
    if (node.type === "rect") {
      box.style.background = p.fill || "transparent";
      box.style.border = p.stroke
        ? `${Math.max(1, (p.thickness || .5) * scale)}px solid ${p.stroke}` : "none";
      box.style.borderRadius = (p.radius || 0) * scale + "px";
    } else {
      box.className += " img";
      if (/^data:image\//.test(String(p.file || ""))) box.style.backgroundImage = `url(${p.file})`;
    }
  } else { // text / page_number
    const size = toPt(p.size ?? 9) || 9;
    box.style.left = x * scale + "px";
    box.style.top = topFor(y, size);
    box.style.font = `${Math.max(7, size * scale)}px ${p.font || "Helvetica"}, sans-serif`;
    box.style.color = p.color || "#555";
    box.style.transformOrigin = "left bottom";
    if (p.rotation) box.style.transform = `rotate(${-p.rotation}deg)`;
    const align = p.align || "left";
    let txt = String(p.text ?? "");
    txt = txt.replace(/\{page\}/g, String(pageIdx + 1))
      .replace(/\{pages\}/g, String(total || "?"))
      .replace(/\{(title|author|subject)\}/gi, (m, k) => S.spec.meta[k] || m)
      .replace(/\{date\}/g, new Date().toLocaleDateString("de-DE"));
    if (align === "right") {
      // ReportLab zeichnet rechtsbündig bei "page_w − x", x ist also der
      // Abstand vom rechten Blattrand.
      box.style.left = ""; box.style.right = x * scale + "px";
      box.style.transformOrigin = "right bottom";
    }
    if (align === "center") {
      // ReportLab zentriert bei "page_w/2 + x".
      box.style.left = ((pagePoints[0] / 2 + x) * scale - 70) + "px";
      box.style.width = "140px";
      box.style.textAlign = "center"; box.style.transformOrigin = "center bottom";
    }
    box.textContent = demoText(txt);
    if (node.type === 'text' && S.sortware && typeof nativeEditable === 'function') {
      box.classList.add('header-edit-target');
      nativeEditable(box, node, null, null, null, null,
        {serialize: element => element.innerText});
    }
  }

  if (node.type === "image" && p.sortwareFloating && p.sortwareImageId === "zahlung.qr") {
    box.classList.add("sortware-floating-girocode");
    box.title = "Girocode frei verschieben · per Maus ziehen · Position in Eigenschaften ändern";
    if (!/^data:image\//.test(String(p.file || '')) && !p.file)
      box.textContent = 'Girocode';
    attachFloatingGirocodeDrag(box, node, group, scale);
  }
  box.addEventListener("click", ev => {
    if(ev.target.closest('[contenteditable="true"]'))return;
    ev.stopPropagation();
    select(node.id, "deco", group);
  });
  return box;
}

/** Eine echte Seiten-Dekoration, ohne Layout-Raster und mit Vordergrundebene. */
function attachFloatingGirocodeDrag(box, node, group, scale) {
  box.addEventListener('pointerdown', ev => {
    if (ev.button !== 0 || S.outputMode) return;
    ev.preventDefault();ev.stopPropagation();
    const p=node.props;
    const startX=toPt(p.x), startY=toPt(p.y);
    const width=toPt(p.width || '28mm'), height=toPt(p.height || '28mm');
    const firstX=ev.clientX, firstY=ev.clientY;
    let moved=false;
    box.setPointerCapture(ev.pointerId);
    const move=e=>{
      const dx=(e.clientX-firstX)/scale, dy=(e.clientY-firstY)/scale;
      if(!moved && Math.hypot(dx,dy)<2)return;
      if(!moved){snapshot();moved=true;box.classList.add('moving');}
      const x=Math.max(0,Math.min(pagePoints[0]-width,startX+dx));
      const y=Math.max(0,Math.min(pagePoints[1]-height,startY-dy));
      p.x=x.toFixed(2)+'pt';p.y=y.toFixed(2)+'pt';
      box.style.left=x*scale+'px';
      box.style.top=(pagePoints[1]-y-height)*scale+'px';
    };
    const stop=e=>{
      box.removeEventListener('pointermove',move);
      box.removeEventListener('pointerup',stop);
      box.removeEventListener('pointercancel',stop);
      box.classList.remove('moving');
      try{box.releasePointerCapture(ev.pointerId);}catch(_){}
      if(moved){setDirty(true);scheduleValidate();}
      // Nach der Änderung Renderer und Inspektor synchronisieren.
      select(node.id,'deco',group);
    };
    box.addEventListener('pointermove',move);
    box.addEventListener('pointerup',stop);
    box.addEventListener('pointercancel',stop);
  });
}

/** Girocode aus dem starren Zahlungsblock lösen, Position des Elements übernehmen. */
function floatGirocode(node) {
  if (node.type !== 'image' || node.props?.sortwareImageId !== 'zahlung.qr') return;
  const source=findNode(node.id);
  if (!source) return;
  const dom=Array.from(document.querySelectorAll('.el[data-id]')).find(el=>el.dataset.id===node.id);
  const frame=dom?.closest('.frame');
  const rect=dom?.querySelector('.mini-img')?.getBoundingClientRect() || dom?.getBoundingClientRect();
  const paper=frame?.getBoundingClientRect();
  const w=toPt(node.props.width || '28mm'), h=toPt(node.props.height || '28mm');
  const x=rect && paper ? Math.max(0,Math.min(pagePoints[0]-w,(rect.left-paper.left)/S.zoom)) : pagePoints[0]-w-toPt('15mm');
  const y=rect && paper ? Math.max(0,Math.min(pagePoints[1]-h,pagePoints[1]-(rect.top-paper.top)/S.zoom-h)) : toPt('100mm');
  snapshot();
  source.list.splice(source.index,1);
  // Wird die 2-Spalten-Zeile nach Herauslösen zum reinen Zahlungsabsatz,
  // das Raster entfernen, damit keine leere Spalte verbleibt.
  // Den ursprünglichen Elternblock auflösen, wenn er sonst leer wäre.
  const holder=findContainerByChildren(S.spec.story,source.list);
  if(holder && holder.type==='columns_row' && holder.props?.sortwarePaymentBlock && holder.children.length===1){
    const location=findNode(holder.id);
    if(location)location.list.splice(location.index,1,holder.children[0]);
    delete holder.children[0].props.layoutColumn;
  }
  const image={...node,props:{...node.props,x:x.toFixed(2)+'pt',y:y.toFixed(2)+'pt',
    sortwareFloating:true,width:node.props.width||'28mm',height:node.props.height||'28mm'}};
  delete image.props.layoutColumn;
  S.spec.decorations.first.push(image);
  S.showDeco=true;S.sel=image.id;S.selKind='deco';S.selDecoGroup='first';
  renderAll();scheduleValidate();
  toast('Girocode frei positionierbar: direkt auf dem Blatt ziehen – auch über Text.');
}
function findContainerByChildren(nodes,children) {
  for(const node of nodes){
    if(node.children===children)return node;
    const nested=findContainerByChildren(node.children||[],children);
    if(nested)return nested;
  }
  return null;
}

/* ------------------------------------------------------- Auswahl/Props */

function select(id, kind, group = null) {
  S.sel = id; S.selKind = kind; S.selDecoGroup = group;
  if (!(S.documentMode && S.pdfExact)) renderCanvas();
  renderProps();
  if (S.documentMode) renderDocumentBlockNavigator();
  if (kind === "deco") renderDecoTabs();
}

function selectHeader(node, group, field) {
  document.body.classList.remove('native-hide-right');
  if (S.hostOptions?.embedded) document.body.classList.add('embedded-props-open');
  openRightTab('props');
  select(node.id,'deco',group);
  const control = field === 'logo' ? $('#headerLogoChange')
    : field ? document.querySelector('#propsForm [data-prop-key="' + field + '"] [contenteditable]') : null;
  control?.focus();
}

function headerEditor(element, node, key, options = {}) {
  nativeEditable(element, node, null, null, null,
    () => String(node.props[key] || ''), value => {
      node.props[key] = value;
      options.commit?.();
    }, options);
  element.setAttribute('role', 'textbox');
  element.setAttribute('aria-multiline', 'true');
}

function headerPositionEditor(node, form) {
  const section = document.createElement('div');
  section.className = 'form-section';
  section.innerHTML = '<h3>Ausrichtung von Firma und Logo</h3>';
  const positions = headerPositions(node.props);
  const options = [
    {value:'left', label:'Links'},
    {value:'center', label:'Mittig'},
    {value:'right', label:'Rechts'}
  ];
  const output = node.props._output || {};
  const styles = output.format_spec?.output_format?.styles || output.format_styles || {};
  for (const [key, label, defaultAlign] of [['company_text','Firma','right'],['logo','Logo','left']]) {
    const align = positions[key]?.align || styles[key]?.align || defaultAlign;
    section.appendChild(propField({key: key + '_align', label, type:'select', options}, align,
      (_field, value) => {
        snapshot();
        const positions = node.props._instance_positions ||= {};
        (positions[key] ||= {}).align = value;
        setDirty(true);renderCanvas();scheduleValidate();
      }));
  }
  form.appendChild(section);
}

function headerEditTarget(element, node, group, field) {
  element.classList.add('header-edit-target');
  element.title = 'Briefkopfinhalt bearbeiten';
  element.tabIndex = 0;
  const edit = event => {
    event.preventDefault();
    event.stopPropagation();
    selectHeader(node,group,field);
  };
  element.addEventListener('click',edit);
  element.addEventListener('keydown',event => {
    if (event.key === 'Enter' || event.key === ' ') edit(event);
  });
}

function deselect() {
  if (!S.sel) return;
  S.sel = null; S.selKind = null;
  renderCanvas(); renderProps();
}

function textVariableBinding(value) {
  // Inline formatting does not change a variable into literal text.
  const plain=String(value || "").replace(/<\/?(?:b|i|u|strong|em|font|span)\b[^>]*>/gi, "").trim();
  return plain.match(/^\{\{\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*){0,7})\s*\}\}$/)?.[1] || null;
}

function variableGroups(extraKey = "") {
  const names={firma:"Unternehmen",kunde:"Kunde",empfaenger:"Empfänger",beleg:"Beleg",word_beleg:"Beleg (Word)",mitarbeiter:"Mitarbeiter",reise:"Reise",'reise.kosten':"Reisekosten",'reise.beleg':"Reisebelege",kasse:"Kasse und Zahlung",lieferung:"Lieferung",abo:"Abonnement",gutschein:"Gutschein",rabatt:"Rabatt",item:"Word-Positionszeilen",position:"Belegpositionen",custom:"Eigene Dokumentfelder",formular:"Formularfelder",zahlung:"Zahlung",dokument:"Dokument"};
  const groups=new Map(),seen=new Set();
  const add=(key,label,originalGroup,originalLabel,typ)=>{
    if(!/^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*){0,7}$/.test(key)||seen.has(key)||key==='items')return;
    seen.add(key);
    const effective=key.replace(/^(custom|formular)\./,'');
    let category=Object.keys(names).filter(k=>effective.startsWith(k+'.')).sort((a,b)=>b.length-a.length)[0];
    category ||= originalGroup || (effective.includes('.')?effective.split('.')[0]:'word_beleg');
    const title=names[category] || originalLabel || category.replace(/_/g,' ');
    if(!groups.has(category))groups.set(category,{key:category,label:title,fields:[]});
    const friendly=label && label!==key ? label : effective.split('.').pop().replace(/_/g,' ').replace(/^./,c=>c.toUpperCase());
    groups.get(category).fields.push({key,typ,label:friendly+(/^(custom|formular)\./.test(key)&&category!=='custom'&&category!=='formular'?' (Dokumentfeld)':'')});
  };
  for(const group of S.sortwareFields || [])for(const field of group.fields || [])add(field.key,field.label,group.key,group.label,field.typ);
  const scan=value=>{
    if(typeof value==='string'&&!value.startsWith('data:image/')) {
      for(const m of value.matchAll(/\{\{\s*[#/]?\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*){0,7})\s*\}\}/g))add(m[1]);
    } else if(Array.isArray(value))value.forEach(scan);
    else if(value&&typeof value==='object')Object.values(value).forEach(scan);
  };
  scan(S.spec?.story);scan(S.spec?.decorations);if(extraKey)add(extraKey);
  const sort=(a,b)=>a.label.localeCompare(b.label,'de');
  return Array.from(groups.values()).sort(sort).map(g=>({...g,fields:g.fields.sort(sort)}));
}

function variablePicker(value, changed) {
  const root=document.createElement('div');root.className='variable-picker';
  const groups=variableGroups(value);
  const category=document.createElement('select');category.className='select';category.setAttribute('aria-label','Variablenkategorie');
  category.add(new Option('Alle Kategorien','*'));
  groups.forEach(group=>category.add(new Option(group.label,group.key)));
  category.value=groups.find(group=>group.fields.some(f=>f.key===value))?.key || '*';
  const search=document.createElement('input');search.className='input';search.type='search';search.placeholder='Variable suchen …';search.setAttribute('aria-label','Variablen suchen');
  const fields=document.createElement('select');fields.className='select';fields.setAttribute('aria-label','Variable');fields.dataset.variableOptions='1';
  const fill=()=>{
    fields.replaceChildren(new Option('Variable auswählen …',''));
    const query=search.value.toLocaleLowerCase('de').trim();
    for(const group of groups){
      if(category.value!=='*'&&category.value!==group.key)continue;
      const optgroup=document.createElement('optgroup');optgroup.label=group.label;
      for(const field of group.fields){
        if(query&&!`${field.label} ${field.key} ${group.label}`.toLocaleLowerCase('de').includes(query))continue;
        const option=new Option(field.label,field.key);option.title=field.key;optgroup.appendChild(option);
      }
      if(optgroup.children.length)fields.appendChild(optgroup);
    }
    fields.value=value;
    if(!fields.value)fields.value='';
  };
  category.onchange=fill;search.oninput=fill;
  fields.onchange=()=>{if(fields.value){value=fields.value;changed(value);}};
  root.append(category,search,fields);fill();return root;
}

function textSourceEditor(node) {
  const box = document.createElement("div");
  box.className = "form-section sortware-source";
  box.innerHTML = "<h3>Sortware-Textquelle</h3>";
  const type = document.createElement("select"); type.className = "select";
  type.innerHTML = '<option value="variable">Sortware-Variable</option><option value="text">Fester Text</option>';
  const old = String(node.props.text || "");
  const key = textVariableBinding(old);
  const match = key ? [old,key] : null;
  type.value = match ? "variable" : "text";
  const options = variablePicker(match ? match[1] : "", value => { own.value=value; write(); });
  const own = document.createElement("input"); own.className = "input";
  own.dataset.variableKey="1";
  own.placeholder = "Eigene Feld-ID, z. B. reise.kosten.fahrt";
  own.value = match ? match[1] : "";
  const text = document.createElement("textarea"); text.className = "textarea"; text.rows = 4;
  text.value = match ? "" : old;
  const update = () => {
    options.hidden = advanced.hidden = type.value !== "variable";
    text.hidden = type.value !== "text";
  };
  const write = () => {
    const key = own.value.trim();
    if (type.value === "variable" && !/^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*){0,7}$/.test(key)) return;
    snapshot();
    const previous=String(node.props.text || "");
    node.props.text = type.value === "variable"
      ? textVariableBinding(previous) ? previous.replace(/\{\{\s*[\w.]+\s*\}\}/, `{{${key}}}`) : `{{${key}}}`
      : text.value;
    setDirty(true); renderCanvas();
  };
  type.addEventListener("change", () => { update(); write(); });
  own.addEventListener("change", write);
  text.addEventListener("change", write);
  const advanced=document.createElement("details");advanced.className="variable-manual";
  const summary=document.createElement("summary");summary.textContent="Eigene Feld-ID";
  advanced.append(summary,own);
  box.append(type, options, advanced, text);
  update();
  return box;
}

function activateSortwareTab() {
  const tab = document.querySelector('.tabs[data-group="left"] [data-pane="sortware"]');
  if (tab) tab.click();
}

function graphicalColumnEditor(node) {
  const section = document.createElement("div");
  section.className = "form-section sortware-columns";
  section.innerHTML = "<h3>Tabellenspalten grafisch zuordnen</h3>";
  const fields = (S.sortwareFields.find(g => g.key === "position") || {}).fields || [];
  const customSource = String(node.props.sortwareRows || "").startsWith("formular.");
  const allowed = customSource
    ? [{key:"name",label:"Bezeichnung"},{key:"wert",label:"Wert"},{key:"datum",label:"Datum"},{key:"menge",label:"Menge"},{key:"preis",label:"Preis"}]
    : fields.map(f => ({ key:f.key.replace(/^position\./,""), label:f.label }));
  const valid = new Set(allowed.map(f => f.key));
  const list = document.createElement("div");
  list.className = "sortware-mapping-list";
  section.appendChild(list);
  section.appendChild(hint("Für jede Spalte Datenfeld und Überschrift wählen. "
    + "Die Tabelle erhält im PDF für jede Belegposition automatisch eine Zeile."));
  const add = document.createElement("button");
  add.className = "btn secondary small";
  add.textContent = "+ Tabellenspalte hinzufügen";
  section.appendChild(add);
  let cols = sortwareColumnList(node.props.sortwareColumns);
  if (!cols.length) cols = [{key:"name", title:"Artikel"}];
  const persist = updated => {
    if (updated.length < 1 || updated.length > 24) return;
    snapshot();
    cols = updated;
    node.props.sortwareColumns = updated.map(c => `${c.key}:${c.title.replace(/[;\n\r]/g," ")}`).join(";");
    renderCanvas();
    renderRows();
  };
  const renderRows = () => {
    list.replaceChildren();
    cols.forEach((column, i) => {
      const row = document.createElement("div");
      row.className = "sortware-mapping-row";
      const field = document.createElement("select");
      field.className = "input";
      for (const value of allowed) {
        const o = document.createElement("option");
        o.value = value.key;
        o.textContent = value.label;
        field.appendChild(o);
      }
      if (!valid.has(column.key)) {
        const custom = document.createElement("option");
        custom.value = column.key;
        custom.textContent = column.key + " (nicht zugeordnet)";
        field.appendChild(custom);
      }
      field.value = column.key;
      field.title = "Sortware-Datenfeld";
      field.addEventListener("change", () => {
        const next = cols.map(c => ({...c}));
        next[i].key = field.value;
        persist(next);
      });
      const title = document.createElement("input");
      title.className = "input";
      title.value = column.title;
      title.maxLength = 60;
      title.placeholder = "Spaltenüberschrift";
      title.addEventListener("change", () => {
        const next = cols.map(c => ({...c}));
        next[i].title = title.value || next[i].key;
        persist(next);
      });
      const up = document.createElement("button");
      up.className = "btn ghost small";
      up.title = "Spalte nach links";
      up.textContent = "←";
      up.disabled = i === 0;
      up.addEventListener("click", () => {
        const next = cols.map(c => ({...c}));
        [next[i-1],next[i]] = [next[i],next[i-1]];
        persist(next);
      });
      const down = document.createElement("button");
      down.className = "btn ghost small";
      down.title = "Spalte nach rechts";
      down.textContent = "→";
      down.disabled = i === cols.length-1;
      down.addEventListener("click", () => {
        const next = cols.map(c => ({...c}));
        [next[i],next[i+1]] = [next[i+1],next[i]];
        persist(next);
      });
      const remove = document.createElement("button");
      remove.className = "btn ghost small";
      remove.title = "Spalte entfernen";
      remove.textContent = "×";
      remove.disabled = cols.length < 2;
      remove.addEventListener("click", () => persist(cols.filter((_,ix) => ix !== i)));
      if (customSource) {
        const own = document.createElement("input"); own.className="input";
        own.placeholder="Spaltenschlüssel"; own.value=column.key;
        own.title="Schlüssel im einzelnen Datensatz, z. B. datum";
        own.addEventListener("change", () => {
          if (!/^[A-Za-z_][A-Za-z0-9_]{0,79}$/.test(own.value.trim()))
            return toast("Ungültiger Spaltenschlüssel", "warn");
          const next=cols.map(c=>({...c})); next[i].key=own.value.trim(); persist(next);
        });
        row.append(own);
      }
      row.append(field, title, up, down, remove);
      list.appendChild(row);
    });
  };
  add.addEventListener("click", () => {
    if (cols.length >= 24) return;
    const first = allowed.find(f => !cols.some(c => c.key === f.key)) || allowed[0] || {key:"name",label:"Artikel"};
    persist([...cols, {key:first.key, title:first.label}]);
  });
  renderRows();
  return section;
}

function graphicalTableSourceEditor(node) {
  const box = document.createElement("div");
  box.className = "form-section sortware-source";
  box.innerHTML = "<h3>Tabellendaten (Sortware)</h3>";
  const source = document.createElement("select"); source.className="select";
  [["", "Statische Tabelle (Zellen direkt bearbeiten)"],
   ["positionen", "Alle Positionen dieses Dokuments"],
   ["custom", "Andere Datenliste aus Formular-Variablen"]]
    .forEach(([value,label]) => source.appendChild(new Option(label,value)));
  const initial = String(node.props.sortwareRows || "");
  source.value = initial.startsWith("formular.") ? "custom" : initial;
  const listName = document.createElement("input"); listName.className="input";
  listName.placeholder = "Datenlisten-ID, z. B. arbeitszeiten";
  listName.value = initial.startsWith("formular.") ? initial.slice(8) : "";
  const explanation = document.createElement("p"); explanation.className = "pane-hint";
  explanation.textContent = "Die Liste wird ausschließlich aus den Formularwerten des aktuellen Dokuments gelesen. Keine Datenbankabfragen oder Python-Ausdrücke.";
  const save = () => {
    const value = source.value === "custom" ? "formular." + listName.value.trim() : source.value;
    if (source.value === "custom" && !/^formular\.[A-Za-z_][A-Za-z0-9_]{0,79}$/.test(value)) {
      toast("Gültige Datenlisten-ID eingeben.", "warn"); return;
    }
    snapshot(); node.props.sortwareRows = value;
    if (value && !node.props.sortwareColumns) node.props.sortwareColumns = "name:Bezeichnung;menge:Menge";
    setDirty(true); renderAll();
  };
  const update = () => { listName.hidden = explanation.hidden = source.value !== "custom"; };
  source.addEventListener("change", () => { update(); if (source.value !== "custom" || listName.value.trim()) save(); });
  listName.addEventListener("change", save);
  box.append(source, listName, explanation); update();
  return box;
}

function graphicalImageBindingEditor(node) {
  const section = document.createElement("div");
  section.className = "form-section";
  section.innerHTML = "<h3>Bild aus Sortware-Daten</h3>";
  const explanation = document.createElement("div");
  explanation.className = "pane-hint";
  explanation.textContent = "Firmenlogo oder beim Dokumenterstellen hochgeladenes Bild per ID verknüpfen. Die Bilddatei bleibt im Dokument gespeichert.";
  section.appendChild(explanation);
  const choice = document.createElement("select");
  choice.className = "input";
  [["", "Statisches Bild (Datei)"], ["firma.logo", "Aktuelles Firmenlogo"],
   ["bild.custom", "Eigenes Bildfeld"]].forEach(([value, label]) => {
    const option = document.createElement("option"); option.value=value; option.textContent=label; choice.appendChild(option);
  });
  const old = String(node.props.sortwareImageId || "");
  choice.value = old === "firma.logo" ? "firma.logo" : old.startsWith("bild.") ? "bild.custom" : "";
  const field = document.createElement("input");
  field.className = "input"; field.maxLength = 80;
  field.placeholder = "Bild-ID, z. B. unterschrift";
  field.value = old.startsWith("bild.") ? old.slice(5) : "";
  field.hidden = choice.value !== "bild.custom";
  const save = () => {
    const id = choice.value === "bild.custom" ? "bild." + field.value.trim() : choice.value;
    if (choice.value === "bild.custom" && !/^[A-Za-z_][A-Za-z0-9_]{0,79}$/.test(field.value.trim())) {
      toast("Bitte eine gültige Bild-ID eingeben.", "warn"); return;
    }
    snapshot(); node.props.sortwareImageId = id;
    if (id) node.props.file = "";
    setDirty(true); renderAll();
  };
  choice.addEventListener("change", () => { field.hidden = choice.value !== "bild.custom"; save(); });
  field.addEventListener("change", save);
  section.append(choice, field);
  return section;
}

function renderProps() {
  const empty = $("#propsEmpty"), form = $("#propsForm");
  const sel = selection();
  if(S.outputMode && (!sel || sel.node.type==='document_header')){form.hidden=false;empty.hidden=true;renderOutputSettings(form);return;}
  if (!sel) {
    // Seiteneigenschaften als Fallback
    form.hidden = false; empty.hidden = true;
    form.innerHTML = "";
    const head = document.createElement("div");
    head.className = "props-head";
    head.innerHTML = `${icon("i-layers")}<span class="nm">Dokument</span>`
      + `<span class="flex"></span><span class="ty">page</span>`;
    form.appendChild(head);
    const card = document.createElement("div");
    card.className = "form-section";
    card.innerHTML = "<h3>Schnellzugriff Seite</h3>";
    card.appendChild(propField(
      { key: "size", label: "Format", type: "select",
        options: (S.registry.page_sizes || []).map(s => ({ value: s, label: s })) },
      S.spec.page.size, (k, v) => { S.spec.page.size = v; renderAll(); }));
    card.appendChild(propField(
      { key: "orientation", label: "Ausrichtung", type: "select",
        options: [{ value: "portrait", label: "Hochformat" }, { value: "landscape", label: "Querformat" }] },
      S.spec.page.orientation, (k, v) => { S.spec.page.orientation = v; renderAll(); }));
    form.appendChild(card);
    form.appendChild(hint("Wähle ein Element im Satzspiegel, um dessen Eigenschaften "
      + "zu bearbeiten. Reiter „Seite“ links enthält Rand, Spalten, Metadaten und "
      + "Baueinstellungen."));
    return;
  }

  const node = sel.node;
  const desc = typeDesc(node.type) || { label: node.type, props: [], doc: "" };
  empty.hidden = true; form.hidden = false;
  form.innerHTML = "";

  const head = document.createElement("div");
  head.className = "props-head";
  head.innerHTML = `${elIcon(desc)}<span class="nm">${esc(desc.label)}</span>`
    + `<span class="flex"></span><span class="ty">${esc(node.type)}</span>`;
  form.appendChild(head);

  if (desc.doc) {
    const d = document.createElement("div");
    d.className = "pane-hint";
    d.textContent = desc.doc;
    form.appendChild(d);
  }

  const card = document.createElement("div");
  card.className = "form-section";
  card.innerHTML = node.type === "document_header" ? "<h3>Briefkopfinhalte</h3>" : "<h3>Eigenschaften</h3>";

  const commit = (key, value, immediate) => {
    if (immediate) snapshot();
    node.props[key] = value;
    setDirty(true);
    renderCanvas();
    if (key === "sortwareRows") renderProps();
    if (!immediate) scheduleValidate();
  };

  let lastGroup = null;
  let keys = [...new Set(
    [...desc.props.map(p => p.key), ...Object.keys(node.props)])];
  if (node.type === 'document_header') keys = desc.props.map(p=>p.key);
  if (S.documentMode) {
    const editable = node.type === 'document_header' ? desc.props.map(p=>p.key) : node.type === "table"
      ? ["data","cellStyle","colWidths","rowHeights","headerRow","headerColor",
         "headerTextColor","borders","borderColor","borderWidth","altRow","altColor",
         "repeatRows","hAlign","spaceBefore","spaceAfter"]
      : ["paragraph","heading"].includes(node.type)
        ? ["text","style","align","alignment","fontSize","color","spaceBefore","spaceAfter"]
        : node.type === "image" ? ["x","y","width","height","hAlign","spaceBefore","spaceAfter"]
        : ["title","data","labels","categories","width","height","hAlign"];
    keys = keys.filter(key => editable.includes(key));
  }
  if (S.sortware) keys.sort((a,b) => Number(["sortwareImageId","sortwareRows","sortwareChartSource"].includes(b)) - Number(["sortwareImageId","sortwareRows","sortwareChartSource"].includes(a)));
  keys.forEach(key => {
    if (typeof installNativeEditing === "function" && node.type === "table" && key === "data") return;
    if (S.sortware && node.type === "image" && (key === "sortwareImageId" || (key === "file" && Boolean(node.props.sortwareImageId)))) return;
    if (S.sortware && node.type === "table" && node.props.sortwareRows && (key === "data" || key === "sortwareColumns" || key === "sortwareRows")) return;
    if (S.sortware && node.type.startsWith("chart_") && node.props.sortwareChartSource && (key === "data" || key === "labels" || key === "categories")) return;
    if (S.sortware && !S.documentMode && ["paragraph", "heading"].includes(node.type) && key === "text") return;
    if (S.sortware && (key === "layoutColumn" || key === "sortwareFloating")) return;
    if (node.type === "table" && S.sortware && node.props.sortwareRows && key === "sortwareColumns") return;
    const p = desc.props.find(x => x.key === key) ||
      { key, label: key, type: "text", group: "Weitere", help: "Nicht im Katalog hinterlegte Eigenschaft." };
    if (p.group !== lastGroup) {
      lastGroup = p.group;
      const g = document.createElement("div");
      g.className = "group-label";
      g.textContent = p.group;
      card.appendChild(g);
    }
    if (node.type === 'document_header' && key.endsWith('_text') && typeof nativeEditable === 'function') {
      const wrap = document.createElement('div');
      wrap.className = 'field';
      wrap.dataset.propKey = key;
      const label = document.createElement('label');
      label.textContent = p.label;
      const editor = document.createElement('div');
      editor.className = 'textarea header-text-editor';
      editor.setAttribute('aria-label', p.label);
      editor.innerHTML = markup(String(node.props[key] || ''), true);
      headerEditor(editor, node, key, {keepDisplay:true, refreshProps:false, commit:renderCanvas});
      wrap.append(label, editor);
      card.appendChild(wrap);
    } else card.appendChild(propField(p, node.props[key], commit));
  });
  if (!desc.props.length) card.appendChild(hint("Dieses Element hat keine einstellbaren Eigenschaften."));
  form.appendChild(card);
  if (node.type === 'image' && node.props?.sortwareImageId === 'zahlung.qr') {
    const note = document.createElement('div');
    note.className='pane-hint';
    note.textContent=sel.kind==='deco' && node.props.sortwareFloating
      ? 'Frei platzierbar: den Girocode direkt auf dem Blatt mit der Maus verschieben. X/Y und Größe sind zusätzlich einstellbar; Überlappung mit Text ist möglich.'
      : 'Der Girocode ist noch im Zahlungsblock verankert.';
    form.insertBefore(note, card);
    if (sel.kind==='story') {
      const detach=document.createElement('button');
      detach.className='btn secondary';detach.type='button';
      detach.textContent='Girocode frei positionieren';
      detach.onclick=()=>floatGirocode(node);
      form.insertBefore(detach,card);
    }
  }
  if (node.type === 'document_header' && !S.outputMode) headerPositionEditor(node, form);
  if (S.documentMode && ["image","document_header"].includes(node.type)
      && node.props?.sortwareImageId !== 'zahlung.qr') {
    const isHeader = node.type === "document_header";
    const change = document.createElement("button");
    change.type = "button";change.className = "btn secondary";
    change.textContent = isHeader ? "Firmenlogo ersetzen …" : "Bild ersetzen …";
    if (isHeader) change.id = "headerLogoChange";
    change.addEventListener("click", () => {
      const picker = document.createElement("input");
      picker.type = "file";picker.accept = "image/png,image/jpeg";
      picker.addEventListener("change", () => {
        const file = picker.files?.[0]; if(!file) return;
        if (file.size > 5_000_000) return toast("Bild größer als 5 MB", "warn");
        const reader = new FileReader();
        reader.addEventListener("load", () => {
          snapshot();node.props.file = reader.result;
          delete node.props.sortwareImageId;
          if (isHeader) node.props.show_logo = true;
          setDirty(true);renderCanvas();renderProps();scheduleValidate();
        });
        reader.readAsDataURL(file);
      });
      picker.click();
    });
    form.insertBefore(change, card);
  }
  if (S.documentMode && node.type === "table") {
    const note = document.createElement("div");
    note.className = "pane-hint";
    note.textContent = "Zellen direkt auf dem Blatt anklicken und bearbeiten. Tabellenoptionen stehen oben im Ribbon.";
    form.insertBefore(note, card);
  }
  if (S.sortware && !S.documentMode && ["paragraph", "heading"].includes(node.type)) form.insertBefore(textSourceEditor(node), card);
  if (node.type === "table" && S.sortware && !S.documentMode) {
    form.insertBefore(graphicalTableSourceEditor(node), card);
    if (node.props.sortwareRows) form.insertBefore(graphicalColumnEditor(node), card);
  }
  if (node.type === "image" && S.sortware && !S.documentMode
      && node.props?.sortwareImageId !== 'zahlung.qr') {
    form.insertBefore(graphicalImageBindingEditor(node), card);
  }

  // Aktionen
  const actions = document.createElement("div");
  actions.className = "row gap";
  actions.style.marginTop = "10px";
  const dup = document.createElement("button");
  dup.className = "btn secondary small"; dup.type = "button";
  dup.innerHTML = icon("i-copy") + "Duplizieren";
  dup.addEventListener("click", () => duplicateSelected());
  const rm = document.createElement("button");
  rm.className = "btn danger small"; rm.type = "button";
  rm.innerHTML = icon("i-trash") + "Löschen";
  rm.addEventListener("click", () => removeSelected());
  actions.append(dup, rm);
  if (!S.documentMode) form.appendChild(actions);
  if (node.type !== "table" && (node.children || []).length) {
    const children = document.createElement("div");
    children.className = "form-section";
    children.innerHTML = "<h3>Inhalte bearbeiten</h3>";
    for (const child of node.children) {
      const button = document.createElement("button");
      button.type = "button"; button.className = "btn ghost small";
      button.textContent = (typeDesc(child.type)?.label || child.type) + " · " +
        String(child.props?.text || child.props?.sortwareImageId || "").replace(/<[^>]*>/g, "").slice(0, 70);
      button.addEventListener("click", () => select(child.id, sel.kind, sel.group));
      children.appendChild(button);
    }
    form.appendChild(children);
  }

  const metaInfo = document.createElement("div");
  metaInfo.className = "meta";
  metaInfo.style.marginTop = "8px";
  metaInfo.textContent = (sel.kind === "deco"
    ? `Dekoration, Gruppe „${sel.group}“` : "Element im Textfluss")
    + ` · ID ${node.id}`;
  form.appendChild(metaInfo);
  if (typeof installNativeEditing === "function" && ["table","paragraph","heading"].includes(node.type)) {
    const advanced = document.createElement("details");advanced.className="native-advanced";
    const summary = document.createElement("summary");summary.textContent="Weitere Eigenschaften und Datenbindung";
    advanced.appendChild(summary);
    Array.from(form.children).filter(child=>child!==head).forEach(child=>advanced.appendChild(child));
    const note=document.createElement("p");note.className="pane-hint";
    note.textContent="Text und Zellen direkt auf dem Blatt bearbeiten. Formatierung und Tabellenwerkzeuge stehen oben im Ribbon.";
    form.append(note,advanced);
  }
}

/* ------------------------------------------------------ Bearbeiten-Commands */

function defaultProps(type) {
  const desc = typeDesc(type);
  const props = {};
  (desc?.props || []).forEach(p => {
    if (p.default !== undefined && p.default !== null && p.default !== "") props[p.key] = clone(p.default);
  });
  Object.assign(props, clone(desc?.defaults?.props || {}));
  return props;
}

function twoColumnNode() {
  return {id:uid(), type:"columns_row", props:defaultProps("columns_row"), children:[]};
}

function addTwoColumns() {
  snapshot();
  const node = twoColumnNode();
  S.spec.story.push(node);
  S.sel = node.id; S.selKind = "story";
  renderAll();
  toast("Zwei nebeneinanderliegende Bereiche hinzugefügt – Zellen direkt bearbeiten.");
}

function addElement(type, isDeco = false, beforeId = null) {
  if(S.outputMode && !isDeco && type!=='document_header')return toast('Der Inhalt kommt aus der Dokumentvorlage. Hier bearbeiten Sie den Seitenkopf.','warn');
  if(type==='document_header'){
    for(const group of ['all','first','later']){
      const existing=S.spec.decorations[group].find(n=>n.type===type);
      if(existing){select(existing.id,'deco',group);return toast('Die Kopfzeile ist bereits vorhanden.');}
    }
    isDeco=true;S.selDecoGroup='all';
  }
  const desc = typeDesc(type);
  if (!desc) return;
  snapshot();
  const node = { id: uid(), type, props: defaultProps(type), children: [] };
  if (desc.children === "block" && isDeco !== true) node.children = [];

  if (isDeco) {
    const group = S.selDecoGroup && S.spec.decorations[S.selDecoGroup] ? S.selDecoGroup : "all";
    S.spec.decorations[group].push(node);
    S.sel = node.id; S.selKind = "deco"; S.selDecoGroup = group;
  } else if (beforeId) {
    const hit = findNode(beforeId);
    if (hit) hit.list.splice(hit.index, 0, node);
    else S.spec.story.push(node);
    S.sel = node.id; S.selKind = "story";
  } else {
    S.spec.story.push(node);
    S.sel = node.id; S.selKind = "story";
  }
  renderAll();
  toast(`„${desc.label}“ hinzugefügt.`);
}

function removeNode(id) {
  const hit = findNode(id);
  if (hit) { snapshot(); hit.list.splice(hit.index, 1); }
  else {
    const d = findDeco(id);
    if (d) {
      if (S.documentMode && d.node.type === "document_header") return;
      snapshot(); d.list.splice(d.index, 1);
    }
  }
  if (S.sel === id) S.sel = null;
  renderAll();
  scheduleValidate();
}

function removeSelected() { if (S.sel) removeNode(S.sel); }

function duplicateSelected() {
  const sel = selection();
  if (!sel || (S.documentMode && sel.node.type === "document_header")) return;
  snapshot();
  const copy = clone(sel.node);
  const reid = n => { n.id = uid(); (n.children || []).forEach(reid); };
  reid(copy);
  sel.list.splice(sel.index + 1, 0, copy);
  S.sel = copy.id;
  renderAll();
}

function moveNode(id, targetId, before) {
  const src = findNode(id) || findDeco(id);
  const dst = findNode(targetId) || findDeco(targetId);
  if (!src || !dst || src.node === dst.node || src.node.type === "document_header") return;
  // Den Elterneintrag nicht in ein eigenes Kind verschieben.
  const contains = (n, sought) => (n.children || []).some(c => c.id === sought || contains(c, sought));
  if (contains(src.node, dst.node.id)) return;
  const same = src.list === dst.list;
  const target = dst.index - (same && src.index < dst.index ? 1 : 0);
  snapshot();
  const [node] = src.list.splice(src.index, 1);
  if (dst.list !== S.spec.story) {
    node.props = node.props || {};
    node.props.layoutColumn = Number(dst.node.props?.layoutColumn || 0);
  }
  dst.list.splice(before ? target : target + 1, 0, node);
  renderAll(); scheduleValidate();
}

/* --------------------------------------------------------- Drag & Drop */

let dragPayload = null;

function attachColumnDrop(el, parentId, slot) {
  el.addEventListener("dragover", ev => {
    if (ev.target.closest(".el") && ev.target.closest(".el") !== el.closest(".columns-container")) return;
    ev.preventDefault(); ev.stopPropagation();
    el.classList.add("column-hover");
  });
  el.addEventListener("dragleave", ev => {
    if (!el.contains(ev.relatedTarget)) el.classList.remove("column-hover");
  });
  el.addEventListener("drop", ev => {
    if (ev.target.closest(".el") && ev.target.closest(".el") !== el.closest(".columns-container")) return;
    ev.preventDefault(); ev.stopPropagation();
    el.classList.remove("column-hover");
    dropIntoColumn(ev, parentId, slot);
  });
}

function dropIntoColumn(ev, parentId, slot) {
  const parent = findNode(parentId)?.node;
  if (!parent || parent.type !== "columns_row") return;
  let payload;
  try { payload = JSON.parse(ev.dataTransfer.getData("text/plain")); }
  catch (e) { payload = dragPayload; }
  if (!payload) return;
  if(S.outputMode && !payload.deco && !payload.nodeId){
    if(payload.sortwareField || payload.sortwareImageId)return insertOutputField(payload.sortwareField,payload.sortwareImageId);
    return toast('Hier können nur Briefkopf und Seitendekoration eingefügt werden.','warn');
  }
  let node;
  if (payload.nodeId) {
    const src = findNode(payload.nodeId);
    if (!src || src.node === parent || src.node.type === "columns_row") return;
    snapshot();
    node = src.list.splice(src.index, 1)[0];
  } else if (payload.type) {
    const typ = payload.type === "sortwareTwoColumns" ? "columns_row" : payload.type;
    if (typ === "columns_row" || typ === "page_break") return;
    snapshot();
    node = {id:uid(), type:typ, props:defaultProps(typ), children:[]};
    if (payload.sortwareField && typ === "paragraph") node.props.text = `{{${payload.sortwareField}}}`;
    if (payload.sortwareImageId && typ === "image") node.props.sortwareImageId = payload.sortwareImageId;
  } else return;
  node.props = node.props || {};
  node.props.layoutColumn = slot;
  parent.children.push(node);
  S.sel = node.id;
  S.selKind = "story";
  renderAll(); scheduleValidate();
}

function attachDrop(el, id, isDeco) {
  el.addEventListener("dragover", ev => {
    ev.preventDefault(); ev.stopPropagation();
    ev.dataTransfer.dropEffect = "move";
    const r = el.getBoundingClientRect();
    const side = !el.classList.contains("columns-container") && (ev.clientX - r.left < r.width * .19 ? "left" : ev.clientX > r.right - r.width * .19 ? "right" : "");
    el.classList.toggle("drop-side-left", side === "left");
    el.classList.toggle("drop-side-right", side === "right");
    const before = ev.clientY < r.top + r.height / 2;
    el.classList.toggle("drop-before", !side && before);
    el.classList.toggle("drop-after", !side && !before);
  });
  el.addEventListener("dragleave", () => {
    el.classList.remove("drop-before", "drop-after", "drop-side-left", "drop-side-right");
  });
  el.addEventListener("drop", ev => {
    ev.preventDefault(); ev.stopPropagation();
    el.classList.remove("drop-before", "drop-after", "drop-side-left", "drop-side-right");
    const r = el.getBoundingClientRect();
    const side = !el.classList.contains("columns-container") && (ev.clientX - r.left < r.width * .19 ? "left" : ev.clientX > r.right - r.width * .19 ? "right" : "");
    if (side && wrapBeside(ev, id, side)) return;
    handleDrop(ev, id, ev.clientY < r.top + r.height / 2, null);
  });
}

function wrapBeside(ev, id, side) {
  const target = findNode(id);
  if (!target || target.node.type === "columns_row") return false;
  let payload;
  try { payload = JSON.parse(ev.dataTransfer.getData("text/plain")); } catch(e) { payload = dragPayload; }
  if (!payload || payload.nodeId === id) return false;
  let fresh;
  if (payload.nodeId) {
    const source = findNode(payload.nodeId);
    if (!source || source.node.type === "columns_row" || source.list !== S.spec.story || target.list !== S.spec.story) return false;
    snapshot(); fresh = source.list.splice(source.index, 1)[0];
  } else if (payload.type) {
    const typ = payload.type === "sortwareTwoColumns" ? "columns_row" : payload.type;
    if (typ === "columns_row" || typ === "page_break") return false;
    snapshot(); fresh = {id:uid(), type:typ, props:defaultProps(typ), children:[]};
    if (payload.sortwareField && typ === "paragraph") fresh.props.text = `{{${payload.sortwareField}}}`;
    if (payload.sortwareImageId && typ === "image") fresh.props.sortwareImageId = payload.sortwareImageId;
  } else return false;
  const at = findNode(id);
  const old = at.node;
  const row = {id:uid(),type:"columns_row",props:defaultProps("columns_row"),children:[]};
  old.props = old.props || {}; fresh.props = fresh.props || {};
  old.props.layoutColumn = side === "right" ? 0 : 1;
  fresh.props.layoutColumn = side === "right" ? 1 : 0;
  row.children.push(old, fresh);
  at.list.splice(at.index, 1, row);
  S.sel = fresh.id; S.selKind = "story";
  renderAll(); scheduleValidate();
  return true;
}

/** Leere Fläche eines Blattes = Drop-Ziel am Seitenende. */
function attachFlowDrop(flow, seg) {
  flow.addEventListener("dragover", ev => {
    if (ev.target.closest(".el")) return;
    ev.preventDefault();
    ev.dataTransfer.dropEffect = "copy";
    flow.classList.add("drop-empty");
  });
  flow.addEventListener("dragleave", ev => {
    if (!flow.contains(ev.relatedTarget)) flow.classList.remove("drop-empty");
  });
  flow.addEventListener("drop", ev => {
    if (ev.target.closest(".el")) return;
    ev.preventDefault();
    ev.stopPropagation();
    flow.classList.remove("drop-empty");
    handleDrop(ev, null, true, seg);
  });
}

/** Element in ein bestimmtes Seitenblatt legen (am Blattende). */
function moveIntoSegment(id, seg) {
  const hit = findNode(id);
  if (!hit || hit.list !== S.spec.story) return;
  const target = segmentEnd(seg);
  if (target === hit.index || target === hit.index + 1) return;
  snapshot();
  const [node] = hit.list.splice(hit.index, 1);
  hit.list.splice(hit.index < target ? target - 1 : target, 0, node);
  renderAll();
  scheduleValidate();
  toast(`Element auf Seite ${seg + 1} verschoben.`);
}

function handleDrop(ev, targetId, before, seg = null) {
  let payload;
  try { payload = JSON.parse(ev.dataTransfer.getData("text/plain")); }
  catch (e) { payload = dragPayload; }
  if (!payload) return;
  if(S.outputMode && !payload.deco && !payload.nodeId){
    if(payload.sortwareField || payload.sortwareImageId)return insertOutputField(payload.sortwareField,payload.sortwareImageId);
    return toast('Hier können nur Briefkopf und Seitendekoration eingefügt werden.','warn');
  }

  if (payload.nodeId) {                       // bestehendes Element verschieben
    if (targetId) moveNode(payload.nodeId, targetId, before);
    else if (seg !== null) moveIntoSegment(payload.nodeId, seg);
    return;
  }
  if (!payload.type) return;

  // Neues Element aus der Palette
  if (payload.deco) { addElement(payload.type, true); return; }

  const twoCol = payload.type === "sortwareTwoColumns";
  const desc = typeDesc(twoCol ? "columns_row" : payload.type);
  const node = twoCol ? twoColumnNode() : { id: uid(), type: payload.type,
                 props: defaultProps(payload.type), children: [] };
  if (payload.sortwareField && SORTWARE_FIELD_KEY.test(payload.sortwareField)
      && node.type === "paragraph") {
    node.props.text = `{{${payload.sortwareField}}}`;
  }
  if (node.type === "image" && /^bild\.[A-Za-z_][A-Za-z0-9_]{0,79}$/.test(payload.sortwareImageId || "")) {
    node.props.sortwareImageId = payload.sortwareImageId;
    node.props.file = "";
  }
  snapshot();

  if (targetId) {
    const dst = findNode(targetId);
    if (dst) {
      if (dst.list !== S.spec.story) node.props.layoutColumn = Number(dst.node.props?.layoutColumn || 0);
      dst.list.splice(before ? dst.index : dst.index + 1, 0, node);
    } else S.spec.story.push(node);
  } else if (seg !== null) {
    S.spec.story.splice(segmentEnd(seg), 0, node);
  } else {
    S.spec.story.push(node);
  }

  S.sel = node.id; S.selKind = "story";
  renderAll();
  scheduleValidate();
  toast(payload.type === "page_break"
    ? "Neues Blatt angefügt."
    : `„${desc?.label || payload.type}“ hinzugefügt.`);
}

function initDragDrop() {
  const canvas = $("#canvas");
  canvas.addEventListener("dragover", ev => {
    if (ev.target.closest(".el") || ev.target.closest(".flow")) return;
    ev.preventDefault();
  });
  canvas.addEventListener("drop", ev => {
    if (ev.target.closest(".el") || ev.target.closest(".flow")) return;
    ev.preventDefault();
    const sheet = ev.target.closest(".sheet");
    handleDrop(ev, null, true, sheet ? Number(sheet.dataset.seg) : null);
  });
  canvas.addEventListener("click", ev => {
    if (!ev.target.closest(".el") && !ev.target.closest(".deco")) deselect();
  });
}

/* ------------------------------------------------------- Validierung */

let validateTimer = null;
function scheduleValidate() {
  clearTimeout(validateTimer);
  validateTimer = setTimeout(() => validateNow(false), 700);
}

async function validateNow(silent) {
  try {
    const res = await apiJson("/api/validate", { spec: S.spec });
    renderProblems(res.warnings, res.counts, res.pages);
    $("#statWarn").textContent = res.warnings.length + " Befunde";
    $("#statElements").textContent = res.elements + " Elemente";
    if (!silent) {
      toast(res.warnings.length
        ? `${res.warnings.length} Befund(e) – siehe Reiter „Befunde“.`
        : "Spezifikation ist gültig.", res.warnings.length ? "warn" : "ok");
    }
    return res;
  } catch (e) {
    renderProblems([e.message], {}, null, true);
    $("#statWarn").textContent = "Fehler";
    if (!silent) toast(e.message, "err");
    return null;
  }
}

function renderProblems(warnings, counts, pages, isError = false) {
  const box = $("#problems");
  box.innerHTML = "";
  if (!warnings || !warnings.length) {
    const ok = document.createElement("div");
    ok.className = "problem ok";
    ok.innerHTML = `${icon("i-check")}<div><b>Keine Befunde.</b><br>`
      + `<span class="meta">Die Spezifikation ist vollständig und konsistent.</span></div>`;
    box.appendChild(ok);
  } else {
    warnings.forEach(w => {
      const p = document.createElement("div");
      p.className = "problem" + (isError ? " err" : "");
      p.innerHTML = `${icon("i-warn")}<div>${esc(w)}</div>`;
      box.appendChild(p);
    });
  }
  if (counts && Object.keys(counts).length) {
    const info = document.createElement("div");
    info.className = "problem";
    info.innerHTML = `${icon("i-layers")}<div><b>Elementtypen</b><br><span class="meta mono">`
      + Object.entries(counts).map(([k, v]) => `${k} × ${v}`).join(", ")
      + (pages ? `</span><br><span class="meta">Seiten: ${pages[0]} × ${pages[1]} pt</span>` : "")
      + `</div>`;
    box.appendChild(info);
  }
}

/* -------------------------------------------------------- PDF-Vorschau */

async function buildPreview(switchTab = true) {
  busy(true);
  try {
    const { blob, pages } = await postBlob("/api/render", { spec: S.spec });
    if (S.previewURL) URL.revokeObjectURL(S.previewURL);
    S.previewURL = URL.createObjectURL(blob);
    $("#previewMeta").textContent = `${(blob.size / 1024).toFixed(0)} KB · ${pages || "?"} Seite(n)`;
    // Reiter zuerst: die Seitenbreite wird erst sichtbar, wenn das Panel da ist.
    if (switchTab) openRightTab("preview");
    await zeigeVorschau(blob);
    $("#statSave").textContent = "PDF erzeugt";
    return true;
  } catch (e) {
    toast("PDF: " + e.message, "err");
    return false;
  } finally { busy(false); }
}

/**
 * Erzeugtes PDF im Vorschau-Panel zeigen.
 *
 * Ein ``<iframe>`` mit einem Blob-PDF zeigt QtWebEngine (Desktop-Shell) und
 * Electron nicht an – beiden fehlt der eingebaute PDF-Betrachter, Chromium
 * bietet stattdessen nur „Öffnen“/Download. Deshalb rendert pdf.js die
 * Seiten selbst in Canvas; der iframe bleibt als Rückfall für Umgebungen
 * ohne pdf.js erhalten.
 */
async function zeigeVorschau(blob) {
  const rahmen = $("#previewFrame");
  const seiten = $("#previewPages");

  const fallback = () => {
    seiten.hidden = true;
    seiten.innerHTML = "";
    rahmen.hidden = false;
    rahmen.src = S.previewURL;
  };

  if (typeof pdfjsLib === "undefined") { fallback(); return; }
  try {
    if (S.previewDokument) { try { S.previewDokument.destroy(); } catch (e) { /* egal */ } }
    pdfjsLib.GlobalWorkerOptions.workerSrc = "/static/vendor/pdfjs/pdf.worker.min.js";
    const pdf = await pdfjsLib.getDocument({ data: await blob.arrayBuffer() }).promise;
    S.previewDokument = pdf;

    rahmen.hidden = true;
    rahmen.src = "about:blank";
    seiten.innerHTML = "";

    const streifen = seiten.clientWidth || seiten.parentElement?.clientWidth || 300;
    const platz = Math.max(160, streifen - 24);
    const dpr = Math.min(2, window.devicePixelRatio || 1);

    for (let n = 1; n <= pdf.numPages; n++) {
      const page = await pdf.getPage(n);
      const basis = page.getViewport({ scale: 1 });
      const viewport = page.getViewport({ scale: (platz / basis.width) * dpr });
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.floor(viewport.width));
      canvas.height = Math.max(1, Math.floor(viewport.height));
      canvas.className = "pv-page";
      canvas.setAttribute("aria-label", `Seite ${n} von ${pdf.numPages}`);
      canvas.style.width = "100%";
      await page.render({ canvasContext: canvas.getContext("2d"), viewport }).promise;
      seiten.appendChild(canvas);
    }
    seiten.hidden = false;
  } catch (e) {
    console.warn("pdf.js:", e);
    fallback();
  }
}

async function downloadPdf() {
  busy(true);
  try {
    const { blob } = await postBlob("/api/render", { spec: S.spec });
    download(fileName(S.spec.name, "pdf"), blob);
    toast("PDF heruntergeladen.");
  } catch (e) { toast(e.message, "err"); }
  finally { busy(false); }
}

function fileName(name, ext) {
  return (String(name || "dokument").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "")
          || "dokument") + "." + ext;
}

/* ------------------------------------------------------------ Modals */

function openModal(title, bodyNode, footButtons = [], iconId = "i-code") {
  const root = $("#modalRoot");
  $("#modalTitle").textContent = title;
  $("#modalTitle").previousElementSibling?.querySelector("use")?.setAttribute("href", "#" + iconId);
  const body = $("#modalBody");
  body.innerHTML = "";
  body.appendChild(bodyNode);
  const foot = $("#modalFoot");
  foot.innerHTML = "";
  footButtons.forEach(b => foot.appendChild(b));
  root.hidden = false;
}
function closeModal() { $("#modalRoot").hidden = true; }

function modalBtn(label, cls, handler, iconName) {
  const b = document.createElement("button");
  b.className = "btn " + cls; b.type = "button";
  b.innerHTML = (iconName ? icon(iconName) : "") + label;
  b.addEventListener("click", handler);
  return b;
}

async function showCode() {
  busy(true);
  try {
    const res = await apiJson("/api/code", { spec: S.spec });
    const pre = document.createElement("pre");
    pre.className = "code-block";
    pre.textContent = res.code;
    openModal("Generiertes ReportLab-Python-Skript", pre, [
      modalBtn("Alles kopieren", "secondary", () => copyText(res.code), "i-copy"),
      modalBtn("Herunterladen", "primary", () =>
        download(res.file || "dokument.py", res.code, "text/x-python"), "i-download"),
    ], "i-code");
    $("#modalTitle").insertAdjacentHTML("afterend",
      `<span class="meta mono">${res.lines} Zeilen · ${esc(res.file || "")}</span>`);
  } catch (e) { toast(e.message, "err"); }
  finally { busy(false); }
}

async function showDocs() {
  busy(true);
  try {
    const res = await apiJson("/api/docs", { spec: S.spec, format: "both" });
    const wrap = document.createElement("div");
    const tabs = document.createElement("div");
    tabs.className = "row gap"; tabs.style.marginBottom = "10px";
    const mdView = document.createElement("div");
    mdView.className = "md-preview";
    mdView.innerHTML = renderMarkdown(res.markdown);
    const jsonView = document.createElement("pre");
    jsonView.className = "code-block"; jsonView.hidden = true;
    jsonView.textContent = JSON.stringify(res.bundle, null, 2);

    const bMd = modalBtn("Markdown", "active", () => {
      mdView.hidden = false; jsonView.hidden = true;
      bMd.classList.add("active"); bJs.classList.remove("active");
    });
    const bJs = modalBtn("JSON-Bundle", "ghost", () => {
      mdView.hidden = true; jsonView.hidden = false;
      bJs.classList.add("active"); bMd.classList.remove("active");
    });
    tabs.append(bMd, bJs);
    wrap.append(tabs, mdView, jsonView);

    openModal("Dokumentation für KI-Coding-Bots", wrap, [
      modalBtn("Markdown kopieren", "secondary", () => copyText(res.markdown), "i-copy"),
      modalBtn("Als .md laden", "primary", () =>
        download(res.file || "dokument.md", res.markdown, "text/markdown"), "i-download"),
    ], "i-book");
  } catch (e) { toast(e.message, "err"); }
  finally { busy(false); }
}

function renderMarkdown(md) {
  // kleiner Markdown-Renderer für die Vorschau (keine Bibliothek nötig)
  const lines = md.split("\n");
  let html = "", inCode = false, inTable = false, inList = false;
  const closeList = () => { if (inList) { html += "</ul>"; inList = false; } };
  const closeTable = () => { if (inTable) { html += "</tbody></table>"; inTable = false; } };
  const inline = s => esc(s)
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/_([^_]+)_/g, "<i>$1</i>")
    .replace(/&lt;br\s*\/?&gt;/g, "<br>");

  lines.forEach(raw => {
    const l = raw.replace(/\r$/, "");
    if (l.startsWith("```")) {
      closeList(); closeTable();
      html += inCode ? "</code></pre>" : '<pre><code>';
      inCode = !inCode; return;
    }
    if (inCode) { html += esc(l) + "\n"; return; }
    if (/^\|/.test(l)) {
      if (/^\|[\s\-|]+\|?$/.test(l)) return;
      const cells = l.split("|").slice(1, -1).map(c => c.trim());
      if (!inTable) { closeList(); html += "<table><tbody>"; inTable = true; }
      html += "<tr>" + cells.map(c => `<td>${inline(c)}</td>`).join("") + "</tr>";
      return;
    }
    closeTable();
    if (/^#{1,6}\s/.test(l)) {
      closeList();
      const m = l.match(/^(#{1,6})\s+(.*)$/);
      const lvl = Math.min(6, m[1].length);
      html += `<h${lvl}>${inline(m[2])}</h${lvl}>`;
      return;
    }
    if (/^>\s?/.test(l)) { closeList(); html += `<blockquote>${inline(l.replace(/^>\s?/, ""))}</blockquote>`; return; }
    if (/^[-*]\s+/.test(l)) {
      if (!inList) { html += "<ul>"; inList = true; }
      html += `<li>${inline(l.replace(/^[-*]\s+/, ""))}</li>`;
      return;
    }
    closeList();
    if (l.trim() === "") return;
    html += `<p>${inline(l)}</p>`;
  });
  closeList(); closeTable();
  if (inCode) html += "</code></pre>";
  return html;
}

async function showExamples() {
  if (S.sortware) return sortwareSystemTemplates();
  try {
    const items = await apiJson("/api/examples");
    const wrap = document.createElement("div");
    if (!items.length) wrap.innerHTML = '<p class="meta">Keine Beispieldokumente gefunden.</p>';
    const list = document.createElement("div");
    list.className = "example-list";
    items.forEach(it => {
      const row = document.createElement("div");
      row.className = "example-item";
      row.innerHTML = `${icon("i-folder")}<div><div class="nm">${esc(it.name)}</div>`
        + `<div class="ti">${esc(it.title || it.file)} · ${it.elements} Elemente</div></div>`;
      row.addEventListener("click", async () => {
        try {
          const spec = await apiJson("/api/example?file=" + encodeURIComponent(it.file));
          loadSpec(spec, `Beispiel „${it.name}“ geladen.`);
        } catch (e) { toast(e.message, "err"); }
      });
      list.appendChild(row);
    });
    wrap.appendChild(list);
    openModal("Beispieldokument öffnen", wrap, [
      modalBtn("Schließen", "ghost", closeModal, "i-close"),
    ], "i-folder");
  } catch (e) { toast(e.message, "err"); }
}

/* ------------------------------------------------------------- Markdown */

/* --------------------------------------------------------- Dateioperationen */

/** Leeres Grundgerüst – Basis für „Neu“ und für das Nachrüsten geöffneter Dateien. */
function defaultSpec() {
  return {
    version: "1.0", name: "Neues Dokument",
    meta: { title: "", author: "", subject: "", keywords: "",
            creator: "ReportLab Document Designer" },
    page: { size: "A4", orientation: "portrait",
            margins: { top: "20mm", right: "15mm", bottom: "20mm", left: "15mm" },
            columns: 1, gutter: "6mm" },
    build: { compression: true, pdf_version: "1.7", toc: false,
             show_boundaries: false, invariant: false,
             user_password: "", owner_password: "",
             can_print: true, can_modify: true, can_copy: true, can_annotate: true },
    fonts: [], styles: {},
    decorations: { all: [], first: [], later: [] },
    story: [],
  };
}

/** Dateisystem-sicherer Name für den Download. */
function fileSafeName(name) {
  const s = String(name || "").trim()
    .replace(/[\\/:*?"<>|]+/g, "-")
    .replace(/\s+/g, "_")
    .replace(/^\.+/, "");
  return s || "dokument";
}

/** Aktuelle Vorlage als JSON-Datei herunterladen. */
async function saveSpecFile() {
  if (!S.spec) return;
  if (S.documentMode) {
    try {
      const entry = await apiJson("/api/sortware/document/save", {
        spec:S.spec, revision:S.documentRevision
      });
      S.documentRevision = entry.revision;
      setDirty(false);
      toast("Dokument in Sortware übernommen – PDF-Vorschau wird aktualisiert.");
    } catch (err) { toast("Dokument konnte nicht gespeichert werden: " + err.message, "err"); }
    return;
  }
  if (S.sortware) {
    // Keine Browser-Downloads: zentral in der versionierten Sortware-Bibliothek
    // speichern. Concurrent-Edit-Schutz via erwarteter Revision.
    const snapshot = JSON.stringify(S.spec);
    try {
      const entry = await apiJson("/api/sortware/save", {
        spec: S.spec, revision: S.sortware.revision,
      });
      S.sortware.revision = entry.revision;
      if (JSON.stringify(S.spec) === snapshot) setDirty(false);
      toast(`Sortware-Vorlage gespeichert · Version ${entry.revision}`);
    } catch (err) {
      toast(`Speichern in Sortware fehlgeschlagen: ${err.message}`, "err");
    }
    return;
  }
  const file = fileSafeName(S.spec.name) + ".json";
  download(file, JSON.stringify(S.spec, null, 2), "application/json;charset=utf-8");
  setDirty(false);
  toast(`Vorlage „${S.spec.name}“ gespeichert: ${file}`);
}

/**
 * Eingelesene Datei auf die Spec-Form bringen. Fehlende Abschnitte werden mit
 * den Grundwerten aufgefüllt, damit nichts in der Oberfläche abstürzt.
 * Liefert null, wenn es offensichtlich keine Designer-Vorlage ist.
 */
function normalizeSpec(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  if (!raw.page || typeof raw.page !== "object") return null;
  if (!Array.isArray(raw.story)) return null;

  const d = defaultSpec();
  const spec = Object.assign({}, d, raw, {
    version: raw.version || d.version,
    name: raw.name || "Ohne Namen",
    meta: Object.assign({}, d.meta, raw.meta || {}),
    page: Object.assign({}, d.page, raw.page, {
      margins: Object.assign({}, d.page.margins, raw.page.margins || {}),
    }),
    build: Object.assign({}, d.build, raw.build || {}),
    decorations: Object.assign({}, d.decorations, raw.decorations || {}),
    styles: (raw.styles && typeof raw.styles === "object") ? raw.styles : {},
    fonts: Array.isArray(raw.fonts) ? raw.fonts : [],
    story: raw.story,
  });
  ["all", "first", "later"].forEach(g => {
    if (!Array.isArray(spec.decorations[g])) spec.decorations[g] = [];
  });
  return spec;
}

/** Ja/Nein-Rückfrage im Standard-Modal. */
function confirmDialog(title, text, okLabel, onOk) {
  const body = document.createElement("div");
  const p = document.createElement("p");
  p.className = "modal-note";
  p.textContent = text;
  body.appendChild(p);
  openModal(title, body, [
    modalBtn("Abbrechen", "ghost", closeModal, "i-close"),
    modalBtn(okLabel, "primary", () => { closeModal(); onOk(); }, "i-check"),
  ], "i-warn");
}

/** Neues leeres Dokument – bei ungespeicherten Änderungen zuerst Rückfrage. */
function newDocument() {
  if (S.sortware) return sortwareNewTemplate();
  const go = () => loadSpec(defaultSpec(), "Neues leeres Dokument angelegt.");
  if (S.dirty) {
    confirmDialog(
      "Neues Dokument anlegen?",
      "Das aktuelle Dokument enthält ungespeicherte Änderungen. Beim Anlegen "
      + "eines neuen Dokuments gehen sie verloren – vorher mit „Speichern“ "
      + "(Strg+S) als Datei sichern, um sie zu behalten.",
      "Verwerfen und neu anlegen", go);
  } else {
    go();
  }
}

/** Den unsichtbaren Datei-Dialog öffnen. */
function openSpecFile() {
  if (S.sortware) return sortwareOpenTemplate();
  $("#fileOpen").click();
}

/** Gewählte JSON-Datei einlesen, prüfen und laden. */
function handleOpenFile(ev) {
  const input = ev.target;
  const file = input.files && input.files[0];
  input.value = "";                      // gleiche Datei erneut wählbar machen
  if (!file) return;

  const reader = new FileReader();
  reader.onerror = () => toast("Die Datei konnte nicht gelesen werden.", "err");
  reader.onload = () => {
    let raw;
    try {
      raw = JSON.parse(String(reader.result));
    } catch (e) {
      toast(`„${file.name}“ ist kein gültiges JSON: ${e.message}`, "err");
      return;
    }
    const spec = normalizeSpec(raw);
    if (!spec) {
      toast(`„${file.name}“ ist keine Designer-Vorlage (Abschnitte „page“ und „story“ fehlen).`, "err");
      return;
    }
    const go = () => loadSpec(spec, `Vorlage „${spec.name}“ geöffnet – Quelle: ${file.name}`);
    if (S.dirty) {
      confirmDialog(
        "Ungespeicherte Änderungen verwerfen?",
        `„${file.name}“ ersetzt das aktuelle Dokument. Ungespeicherte Änderungen gehen verloren.`,
        "Verwerfen und öffnen", go);
    } else {
      go();
    }
  };
  reader.readAsText(file, "utf-8");
}

/* ------------------------------------------------------------ Rendering */

function loadSpec(spec, msg) {
  S.spec = spec;
  S.history.length = 0; S.future.length = 0;
  S.sel = null; S.selKind = null;
  S.styleName = Object.keys(spec.styles || {})[0] || null;
  $("#docName").value = spec.name || "Ohne Namen";
  setDirty(false);
  renderAll();
  // Neues Dokument -> wieder von oben beginnen
  if ($("#canvas")) $("#canvas").scrollTop = 0;
  validateNow(true);
  if (msg) toast(msg);
}

function renderAll() {
  renderPalette();
  renderSettings();
  renderStyles();
  renderCanvas();
  renderProps();
  if (S.documentMode) renderDocumentBlockNavigator();
  $("#statDoc").textContent = S.spec.name || "Ohne Namen";
  syncTitle();
}

function openRightTab(name) {
  $$('.tabs[data-group="right"] .tab').forEach(t =>
    t.classList.toggle("active", t.dataset.pane === name));
  $$(".side.right .pane").forEach(p =>
    p.classList.toggle("active", p.id === "pane-" + name));
}

/* ------------------------------------------------------------- Events */

const SORTWARE_TEXT_DRAG = "application/x-sortware-field";
const SORTWARE_FIELD_KEY = /^[A-Za-z_]\w*(?:\.[A-Za-z_0-9]\w*)*$/;

function variableDropTarget(event) {
  if (!event.dataTransfer?.types.includes(SORTWARE_TEXT_DRAG)) return null;
  return event.target.closest('[contenteditable="true"], textarea, input[type="text"], input:not([type])');
}

function installVariableDrops() {
  document.addEventListener('dragover', event => {
    const target = variableDropTarget(event);
    if (!target || target.readOnly || target.disabled) return;
    event.preventDefault();
    event.stopPropagation();
    event.dataTransfer.dropEffect = 'copy';
  }, true);
  document.addEventListener('drop', event => {
    const target = variableDropTarget(event);
    if (!target || target.readOnly || target.disabled) return;
    const key = event.dataTransfer.getData(SORTWARE_TEXT_DRAG);
    if (!SORTWARE_FIELD_KEY.test(key)) return;
    event.preventDefault();
    event.stopPropagation();
    const value = '{{' + key + '}}';
    target.focus();
    if (target.isContentEditable) {
      const range = document.caretRangeFromPoint(event.clientX, event.clientY);
      if (range && target.contains(range.startContainer)) {
        const selection = getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
      }
      document.execCommand('insertText', false, value);
    } else {
      const start = target.selectionStart ?? target.value.length;
      const end = target.selectionEnd ?? start;
      target.setRangeText(value, start, end, 'end');
      target.dispatchEvent(new Event('input', {bubbles:true}));
    }
  }, true);
}

function initEvents() {
  installVariableDrops();
  // Reiter
  $$(".tabs").forEach(nav => {
    nav.addEventListener("click", ev => {
      const tab = ev.target.closest(".tab");
      if (!tab) return;
      const side = nav.closest(".side");
      $$(".tab", nav).forEach(t => t.classList.toggle("active", t === tab));
      $$(".pane", side).forEach(p => p.classList.toggle("active", p.id === "pane-" + tab.dataset.pane));
      if (tab.dataset.pane === "styles") renderStyles();
      if (tab.dataset.pane === "page") renderSettings();
    });
  });

  $("#docName").addEventListener("change", e => {
    snapshot();
    S.spec.name = e.target.value || "Ohne Namen";
    $("#statDoc").textContent = S.spec.name;
    setDirty(true);
  });

  if ($("#btnUndo")) $("#btnUndo").addEventListener("click", undo);
  if ($("#btnRedo")) $("#btnRedo").addEventListener("click", redo);
  $("#btnNew").addEventListener("click", newDocument);
  $("#btnOpen").addEventListener("click", openSpecFile);
  $("#btnSave").addEventListener("click", saveSpecFile);
  $("#fileOpen").addEventListener("change", handleOpenFile);
  $("#btnValidate").addEventListener("click", () => validateNow(false));
  $("#btnRender").addEventListener("click", () => previewPdfInBrowser());
  $("#btnPreview").addEventListener("click", () => buildPreview(true));
  // Sortware-Version: Programmcode und KI-Doku sind keine Editor-Aktionen.
  if ($("#btnCode")) $("#btnCode").addEventListener("click", showCode);
  if ($("#btnDocs")) $("#btnDocs").addEventListener("click", showDocs);
  $("#btnExample").addEventListener("click", showExamples);
  $("#btnAddStyle").addEventListener("click", () => {
    snapshot();
    let i = 1;
    let name = "eigenerStil";
    while (S.spec.styles[name]) name = "eigenerStil" + (++i);
    S.spec.styles[name] = { parent: "Normal", fontSize: 11, leading: 14, spaceAfter: 6 };
    S.styleName = name;
    renderAll();
  });
  $("#stylePicker").addEventListener("change", e => {
    S.styleName = e.target.value; renderStyles();
  });

  $("#btnZoomIn").addEventListener("click", () => { S.zoom = Math.min(2, S.zoom + .1); renderCanvas(); });
  $("#btnZoomOut").addEventListener("click", () => { S.zoom = Math.max(.3, S.zoom - .1); renderCanvas(); });
  $("#chipZoom").addEventListener("click", () => {
    if (Math.abs(S.zoom - 1) < 0.001) return;
    S.zoom = 1; renderCanvas();
    toast("Anzeige auf 100 % – die Vorschau zeigt jetzt Originalgröße (1 px = 1 pt).");
  });
  $("#btnDecoToggle").addEventListener("click", () => { S.showDeco = !S.showDeco; renderCanvas(); });
  $("#btnBoundToggle").addEventListener("click", () => { S.showBounds = !S.showBounds; renderCanvas(); });

  // Strg + Mausrad: nur das Blatt skalieren (92 % → 102 %), nicht die ganze
  // Oberfläche. Nicht-passiv und preventDefault, sonst zoomt Chromium die
  // Seite weiter (Seitenzoom) – das ist genau das gewünschte Verhalten hier.
  document.addEventListener("wheel", ev => {
    if (!ev.ctrlKey && !ev.metaKey) return;
    // ev.target ist nicht immer ein Element (bei an den Dokumentkörper
    // gerichteten Ereignissen steht dort document/Window).
    const ziel = ev.target instanceof Element ? ev.target : null;
    if (ziel && ziel.closest("input, textarea, select")) return;  // Zoom im Feld lassen
    ev.preventDefault();
    const richtung = ev.deltaY < 0 ? 1 : -1;
    const neu = Math.min(2, Math.max(.3, Math.round((S.zoom + richtung * .1) * 100) / 100));
    if (Math.abs(neu - S.zoom) < 0.001) return;
    S.zoom = neu;
    renderCanvas();
  }, { passive: false });

  // Modals
  $("#modalRoot").addEventListener("click", ev => {
    if (ev.target.dataset.close) closeModal();
  });

  // Tastatur
  document.addEventListener("keydown", ev => {
    const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || "")
      || !!document.activeElement?.isContentEditable;
    const combo = k => (ev.ctrlKey || ev.metaKey) && !ev.altKey && !ev.shiftKey
                       && ev.key.toLowerCase() === k;
    if (ev.key === "Escape") { closeModal(); deselect(); }
    // Dateiaktionen funktionieren auch mit aktivem Eingabefeld
    if (combo("s")) { ev.preventDefault(); saveSpecFile(); return; }
    if (combo("o")) { ev.preventDefault(); openSpecFile(); return; }
    if (typing) return;
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "z") { ev.preventDefault(); ev.shiftKey ? redo() : undo(); }
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "y") { ev.preventDefault(); redo(); }
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "d") { ev.preventDefault(); duplicateSelected(); }
    if (ev.key === "Delete" || ev.key === "Backspace") {
      if (S.sel) { ev.preventDefault(); removeSelected(); }
    }
  });

  // Ziehen NUR am Griff. Text auf der Arbeitsfläche kann markiert
  // werden, ohne dass die gesamte Karte als Draggut interpretiert wird.
  document.addEventListener("dragstart", ev => {
    const handle = ev.target.closest?.(".move-handle");
    if (!handle) {
      // Keine irrtümliche Browser-Textverschiebung auf der Designfläche;
      // Drag&drop aus den linken Bausteinpaletten bleibt unangetastet.
      if (ev.target.closest?.(".el")) ev.preventDefault();
      return;
    }
    const el = handle.closest(".el");
    if (!el) return;
    dragPayload = {nodeId:el.dataset.id};
    ev.dataTransfer.setData("text/plain", JSON.stringify(dragPayload));
    ev.dataTransfer.effectAllowed = "move";
    el.classList.add("dragging");
  });
  document.addEventListener("dragend", () => {
    dragPayload = null;
    document.querySelectorAll(".dragging,.drop-before,.drop-after,.drop-side-left,.drop-side-right,.column-hover")
      .forEach(el => el.classList.remove("dragging","drop-before","drop-after","drop-side-left","drop-side-right","column-hover"));
  });

  window.addEventListener("beforeunload", ev => {
    if (S.dirty) { ev.preventDefault(); ev.returnValue = ""; }
  });

  initDragdropSafe();
  initSplitters();
}

/* ------------------------------------------------------- Panel-Trenner */
const SPLIT_LIMITS = { left: [200, 560], right: [260, 640] };
const SPLIT_DEFAULT = { left: 272, right: 340 };

/** Linke und rechte Seite per Ziehen anpassen, Doppelklick setzt zurück. */
function initSplitters() {
  const root = document.documentElement;
  const store = {
    get(side) { try { return localStorage.getItem("rld.split." + side); } catch (e) { return null; } },
    set(side, v) { try { localStorage.setItem("rld.split." + side, v); } catch (e) {} },
    del(side) { try { localStorage.removeItem("rld.split." + side); } catch (e) {} },
  };

  ["left", "right"].forEach(side => {
    const saved = parseInt(store.get(side), 10);
    const [min, max] = SPLIT_LIMITS[side];
    if (isFinite(saved) && saved >= min && saved <= max) {
      root.style.setProperty("--w-" + side, saved + "px");
    }
  });

  document.querySelectorAll(".splitter").forEach(sp => {
    const side = sp.dataset.side;
    const [min, max] = SPLIT_LIMITS[side];
    const apply = w => {
      const v = Math.round(Math.min(max, Math.max(min, w)));
      root.style.setProperty("--w-" + side, v + "px");
      store.set(side, String(v));
    };

    sp.addEventListener("dblclick", () => {
      root.style.setProperty("--w-" + side, SPLIT_DEFAULT[side] + "px");
      store.del(side);
      toast(side === "left" ? "Linke Seite auf Standardbreite zurückgesetzt."
                            : "Rechte Seite auf Standardbreite zurückgesetzt.");
    });

    sp.addEventListener("pointerdown", ev => {
      ev.preventDefault();
      const ws = document.querySelector(".workspace").getBoundingClientRect();
      sp.classList.add("drag");
      document.body.classList.add("resizing");
      try { sp.setPointerCapture(ev.pointerId); } catch (e) {}

      const move = e => apply(side === "left" ? e.clientX - ws.left : ws.right - e.clientX);
      const stop = () => {
        sp.classList.remove("drag");
        document.body.classList.remove("resizing");
        sp.removeEventListener("pointermove", move);
        sp.removeEventListener("pointerup", stop);
        sp.removeEventListener("pointercancel", stop);
      };
      sp.addEventListener("pointermove", move);
      sp.addEventListener("pointerup", stop);
      sp.addEventListener("pointercancel", stop);
    });
  });
}

function initDragdropSafe() { try { initDragDrop(); } catch (e) { console.warn(e); } }

/* --------------------------------------------------------------- Start */

async function init() {
  try {
    S.registry = await apiJson("/api/registry");
  } catch (e) {
    toast("Registry nicht erreichbar: " + e.message, "err");
    return;
  }

  // Leeres Grundgerüst
  S.spec = defaultSpec();

  initEvents();
  renderAll();

  const sortwareToken = new URLSearchParams(location.search).get("sortware_token");
  if (sortwareToken && new URLSearchParams(location.search).get("sortware_document") === "1") {
    try {
      const doc = await apiJson("/api/sortware/document/context");
      const spec = normalizeSpec(doc.spec);
      if (!spec) throw new Error("Ungültiger Dokumentsnapshot.");
      S.documentMode = true;
      S.documentNumber = doc.host?.number || "";
      S.hostOptions = doc.host;
      installSortwareHostActions();
      S.pdfExact = false;
      S.showBounds = false;
      S.documentRevision = doc.revision;
      document.body.classList.add("document-editor-mode");
      const pdfToggle=document.createElement("button");
      pdfToggle.id="btnExactPdf";pdfToggle.type="button";
      pdfToggle.className="btn ghost small";
      pdfToggle.onclick=()=>{S.pdfExact=!S.pdfExact;updateDocumentView();renderCanvas();};
      $(".canvasbar").appendChild(pdfToggle);
      const headerButton = document.createElement('button');
      headerButton.type = 'button';
      headerButton.className = 'btn ghost small';
      headerButton.textContent = 'Briefkopf';
      const header = source => ['all','first','later'].map(group =>
        [source.decorations[group].find(n => n.type === 'document_header'), group]).find(([node]) => node);
      headerButton.onclick = () => {
        const match = header(S.spec);
        if (match) selectHeader(...match);
      };
      if (header(spec)) $(".canvasbar").appendChild(headerButton);
      const nav=document.createElement("div");nav.id="documentBlockNav";
      $("#pane-props").insertBefore(nav,$("#propsEmpty"));
      for (const id of ["btnNew","btnOpen","btnExample"]) $("#"+id).hidden=true;
      const left = $(".side.left"); if (left) left.hidden = false;
      const splitter = document.querySelector('.splitter[data-side="left"]');
      if (splitter) splitter.hidden=false;
      document.body.classList.remove("native-hide-left");
      $("#sortwareTab").hidden=true;
      $(".brand-text").textContent = "Sortware Dokumenteditor";
      $("#btnSave").title = "Geändertes Dokument in Sortware übernehmen (Strg+S)";
      loadSpec(spec, "Dokument zum Bearbeiten geladen. Text oder Tabellenzelle doppelklicken; Bilder ersetzen oder am Griff verschieben.");
      $("#statSave").textContent = "Dokumentbearbeitung";
    } catch (err) { $("#btnSave").disabled=true; toast("Dokument konnte nicht geladen werden: "+err.message,"err"); }
    return;
  }
  if (sortwareToken) {
    try {
      const doc = await apiJson("/api/sortware/context");
      const spec = normalizeSpec(doc.spec);
      if (!spec) throw new Error("Ungültiges JSON der Sortware-Vorlage.");
      S.sortware = { id: doc.meta.id, revision: doc.revision };
      installDesignerModes(doc);
      $("#sortwareTab").hidden = false;
      await renderSortwareFields();
      if(!S.outputMode)activateSortwareTab();
      loadSpec(spec, `Sortware-Vorlage „${doc.meta.name}“ geladen · Version ${doc.revision}`);
      if(S.outputMode)document.querySelector('.tabs[data-group="left"] [data-pane="page"]')?.click();
      $("#btnSave").title = "In Sortware speichern (Strg+S) – vorherige Version bleibt erhalten";
      // Browser-Vorschau ist manuell; keine unnötigen PDF-Renderings beim Tippen.

    } catch (err) {
      // Keine leere Beispielvorlage ohne Benutzerabsicht überschreiben.
      $("#btnSave").disabled = true;
      toast(`Sortware-Vorlage konnte nicht geladen werden: ${err.message}`, "err");
    }
    return;
  }

  // Beispiel automatisch laden, falls vorhanden
  try {
    const examples = await apiJson("/api/examples");
    if (examples.length) {
      const spec = await apiJson("/api/example?file=" + encodeURIComponent(examples[0].file));
      loadSpec(spec, `Beispiel „${spec.name}“ geladen – mit Strg+Z zurück auf leeres Dokument.`);
    } else {
      validateNow(true);
    }
  } catch (e) {
    validateNow(true);
  }
}

document.addEventListener("DOMContentLoaded", init);


/* Sortware-Vorlagenaktionen werden über sortware_ui.js ergänzt. */
