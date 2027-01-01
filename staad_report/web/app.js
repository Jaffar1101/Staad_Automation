"use strict";
const $ = id => document.getElementById(id);
const HEAD = {"X-Report-App": "1"};
const USED = /\.(std|sfa|dxf|dwg|pdf|png|jpe?g)$/i;

/* ---------- small helpers ---------- */
function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === false || v == null) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k in e && k !== "list" && typeof v !== "string" || k === "value") e[k] = v;
    else e.setAttribute(k === "cls" ? "class" : k, v === true ? "" : v);
  }
  for (const k of kids.flat(9)) if (k != null && k !== false) e.append(k);
  return e;
}
let toastTimer;
function toast(text) {
  $("toast").textContent = text; $("toast").className = "show";
  clearTimeout(toastTimer); toastTimer = setTimeout(() => $("toast").className = "", 5000);
}
async function call(url, options = {}) {
  let r;
  try { r = await fetch(url, {...options, headers: {...HEAD, ...options.headers}}); }
  catch { throw new Error("The app is not running. Start it again with Start App.bat, then reload this page."); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || "That did not work.");
  return data;
}
const post = (url, body) => call(url, {method: "POST", body: JSON.stringify(body), headers: {"Content-Type": "application/json"}});
const api = (id, rest = "") => `/api/reports/${encodeURIComponent(id)}${rest}`;
const safely = fn => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message); } };

/* Redrawing must not lose what the person is typing. */
function redraw(build) {
  const was = document.activeElement, key = was && was.dataset ? was.dataset.key : null;
  const draft = key && was.value !== was.defaultValue ? was.value : null;
  const frame = document.querySelector("iframe");
  const at = key && was.selectionStart != null ? [was.selectionStart, was.selectionEnd] : null;
  build(frame);
  if (!key) return;
  const now = [...document.querySelectorAll("[data-key]")].find(e => e.dataset.key === key);
  if (!now) return;
  if (draft != null) now.value = draft;
  now.focus({preventScroll: true});
  if (at && now.setSelectionRange) try { now.setSelectionRange(...at); } catch {}
}
let saving = Promise.resolve();
function save(work) { saving = saving.then(safely(work)); return saving; }

function input(key, value, onsave, props = {}) {
  const e = h(props.rows ? "textarea" : "input", {...props, value: value || "", "data-key": key, autocomplete: "off", spellcheck: props.rows ? "true" : "false"});
  e.defaultValue = value || ""; e.value = value || "";
  let last = value || "";
  e.addEventListener("change", () => {
    const now = e.value.trim();
    if (now === last) return;
    last = now; e.defaultValue = now;
    onsave(now, () => { e.defaultValue = e.value = last = value || ""; });
  });
  e.addEventListener("keydown", ev => {
    if (ev.key === "Enter" && !props.rows) e.blur();
    if (ev.key === "Escape") { e.value = value || ""; e.blur(); }
  });
  return e;
}
function chip(r) {
  if (r.job === "waiting") return h("span", {cls: "chip"}, "Waiting");
  if (r.job === "making") return h("span", {cls: "chip"}, "Making…");
  if (r.job) return h("span", {cls: "chip bad", title: r.job}, "Failed");
  if (!r.status) return h("span", {cls: "chip"}, "Not made yet");
  if (r.changed) return h("span", {cls: "chip warn"}, "Changed, make again");
  return r.status === "Ready for engineer" ? h("span", {cls: "chip ok"}, r.status)
    : h("span", {cls: "chip warn"}, `Needs review (${r.checks})`);
}
function picker(text, props, use, cls = "") {
  const file = h("input", {type: "file", cls: "hide", tabindex: "-1", "aria-hidden": "true", ...props});
  if (props.folder) file.webkitdirectory = true;
  file.addEventListener("change", () => { const f = [...file.files]; file.value = ""; if (f.length) use(f); });
  return h("span", {}, h("button", {type: "button", cls, onclick: () => file.click()}, text), file);
}
async function upload(id, files) {
  const skipped = files.filter(f => !USED.test(f.name) || f.name.startsWith("~$"));
  for (const f of files) if (!skipped.includes(f)) await call(api(id, `/files/${encodeURIComponent(f.name)}`), {method: "PUT", body: f});
  return skipped.length;
}

/* ---------- home ---------- */
let timer, page = 0;
const openPage = id => { location.hash = id ? "#" + encodeURIComponent(id) : ""; };

async function home() {
  const mine = page, data = await call("/api/reports");
  if (mine !== page) return;
  const rows = data.reports, busy = rows.some(r => r.job === "waiting" || r.job === "making");
  redraw(() => {
    document.title = "Foundation reports";
    $("top").replaceChildren(...[h("h1", {}, "Foundation reports"), h("span", {cls: "grow"}),
      picker("Change Word template", {accept: ".docx"}, safely(async ([f]) => {
        await call("/api/template", {method: "PUT", body: f}); toast("The new template will be used from now on."); home();
      })),
      rows.some(r => r.pdf) && h("a", {cls: "button", href: "/api/all.zip"}, "Download all"),
      rows.length > 0 && h("button", {disabled: busy, onclick: safely(async () => {
        const ids = rows.filter(r => r.changed || !r.status).map(r => r.id);
        if (!ids.length) return toast("Every report is up to date.");
        await post("/api/make", {ids}); home();
      })}, "Make all reports")].filter(Boolean));
    const name = h("input", {id: "name", placeholder: "For example PIPE-RACK-001", "data-key": "new", size: 30, maxlength: 80});
    $("main").replaceChildren(...[
      data.demo_template && h("p", {cls: "banner"}, "The demo template is in use. Choose “Change Word template” to add your own."),
      h("section", {cls: "card"},
        h("h2", {}, rows.length ? "Add reports" : "Make your first report"),
        h("p", {cls: "quiet"}, "Add one report, or a main folder with one folder inside it for each report."),
        h("div", {cls: "row"},
          h("form", {cls: "row", onsubmit: safely(async ev => {
            ev.preventDefault();
            if (!name.value.trim()) return name.focus();
            openPage((await post("/api/reports", {name: name.value})).id);
          })}, h("label", {for: "name"}, "Report name"), name, h("button", {cls: "main"}, "Add report")),
          picker("Add many from a folder", {folder: true, multiple: true}, safely(addFolders)))),
      rows.length > 0 && h("section", {cls: "card"}, h("h2", {}, `${rows.length} ${rows.length === 1 ? "report" : "reports"}`),
        h("div", {cls: "scroll"}, h("table", {},
          h("thead", {}, h("tr", {}, ["Report", "Document number", "Structure name", "Structure tag", "Base plates", "Status", ""].map(t => h("th", {}, t)))),
          h("tbody", {}, rows.map(r => h("tr", {},
            h("td", {}, h("a", {href: "#" + encodeURIComponent(r.id)}, r.id)),
            ["doc_no", "structure_name", "structure_tag"].map(k => h("td", {}, input(`${r.id}/${k}`, r.details[k],
              v => save(async () => { await post(api(r.id, "/details"), {[k]: v}); await home(); }), {"aria-label": `${label(k)} of ${r.id}`}))),
            h("td", {}, r.statement.replace("Base plates: ", "") || h("span", {cls: "quiet"}, "Shown after the report is made")),
            h("td", {}, chip(r)),
            h("td", {}, r.pdf && h("a", {href: api(r.id, "/report.pdf"), target: "_blank"}, "PDF")))))))),
    ].filter(Boolean));
  });
  clearTimeout(timer);
  if (busy) timer = setTimeout(safely(async () => { if (mine === page) await home(); }), 1000);
}

/* Main folder / report folder / files. A folder that holds STAAD files itself is one report. */
async function addFolders(files) {
  const parts = files.map(f => [f, f.webkitRelativePath.split("/")]);
  const single = parts.some(([f, p]) => p.length === 2 && /\.(std|sfa)$/i.test(f.name));
  const groups = new Map();
  for (const [f, p] of parts) {
    if (!USED.test(f.name) || f.name.startsWith("~$") || (!single && p.length < 3)) continue;
    const name = single ? p[0] : p[1], inner = p.slice(single ? 1 : 2, -1);
    if (inner.length > 1 || (inner.length && inner[0].toLowerCase() !== "drawings")) continue;
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(f);
  }
  if (!groups.size) return toast("No STAAD files, drawings or PDFs were found in that folder.");
  let done = 0; const failed = [];
  for (const [name, list] of groups) {
    toast(`Adding ${name} (${++done} of ${groups.size})`);
    try { const {id} = await post("/api/reports", {name}); await upload(id, list); }
    catch (e) { failed.push(e.message); }
  }
  await home();
  toast(failed.length ? `${groups.size - failed.length} added, ${failed.length} not: ${failed[0]}` : `${groups.size} reports added.`);
}

/* ---------- one report ---------- */
const LABEL = {doc_no: "Document number", rev: "Revision", bof: "Bottom of footing below FGL (m)", program_no: "Program number",
  structure_type: "Structure type, such as PIPE RACK", description: "Description of structure"};
const label = k => LABEL[k] || k[0].toUpperCase() + k.slice(1).replaceAll("_", " ");
const size = n => n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1e3)) + " KB";

async function report(id) {
  const mine = page, d = await call(api(id));
  if (mine !== page) return;
  const again = () => report(id), busy = d.job === "waiting" || d.job === "making";
  const made = d.made || {};
  const typed = (item, field) => (value, undo) => save(async () => {
    try { await post(api(id, "/typed"), {item, field, value}); } catch (e) { undo(); throw e; }
    if (mine === page) await again();
  });

  const grid = (items, prefix, columns, extra = []) => h("div", {cls: "scroll"}, h("table", {cls: "grid"},
    h("thead", {}, h("tr", {}, ["", ...columns.map(c => c[1]), ...extra.map(c => c[0]), ""].map(t => h("th", {}, t)))),
    h("tbody", {}, items.map(it => h("tr", {},
      h("td", {cls: "text"}, h("strong", {}, it.tag)),
      columns.map(([k, title, hint]) => {
        const c = it.cells[k];
        const cell = input(`${it.tag}/${k}`, c.value, typed(it.tag, k), {"aria-label": `${it.tag} ${title}`, placeholder: hint || "",
          title: c.source === "typed" ? "Typed by you. Clear it to go back to the value in the files." : c.source === "read" ? "Read from the files" : "Missing"});
        return h("td", {cls: c.source}, cell);
      }),
      extra.map(c => h("td", {cls: "text"}, c[1](it))),
      h("td", {cls: "text"}, h("button", {cls: "link", type: "button", "aria-label": `Remove ${it.tag}`, onclick: () => typed(it.tag, "remove")("yes")}, "Remove")))))));
  const next = (items, prefix) => {
    const used = new Set([...items.map(i => i.tag), ...d.removed]);
    let n = 1; while (used.has(prefix + n)) n++;
    return prefix + n;
  };
  const add = (items, prefix, text, field, example) => {
    const tag = next(items, prefix), word = {BP: "base plate", F: "footing", PD: "pedestal"}[prefix];
    const box = h("input", {"data-key": "add/" + prefix, placeholder: example, size: 14, id: "add" + prefix});
    return h("form", {cls: "row add", onsubmit: ev => {
      ev.preventDefault();
      const value = box.value.trim();
      if (!value) return box.focus();
      box.value = ""; typed(tag, field)(value, () => { box.value = value; });
    }}, h("label", {for: "add" + prefix}, `Add ${word} ${tag} by hand: ${text}`), box, h("button", {}, "Add"));
  };
  const nothing = text => h("p", {cls: "quiet"}, text);

  redraw(oldFrame => {
    document.title = id + " - Foundation reports";
    $("top").replaceChildren(h("a", {href: "#"}, "All reports"), h("h1", {}, id), chip({...made, job: d.job, changed: d.changed, checks: (made.findings || []).filter(f => f[1]).length}),
      h("span", {cls: "grow"}),
      h("button", {cls: "link", onclick: safely(async () => {
        if (!confirm(`Delete ${id}? It is moved to the _deleted folder.`)) return;
        await call(api(id), {method: "DELETE"}); openPage("");
      })}, "Delete report"));

    const roles = f => f.pdf ? ["Drawing", ...d.annexures.map(a => "Annexure " + a), "Not used"] : [f.role === "Not used" ? "Use this file" : f.role, "Not used"];
    const drop = h("div", {cls: "drop"}, h("p", {}, "Drop files here: STAAD (.std, .sfa), drawings (.dxf or PDF), annexure PDFs and a location picture."),
      picker("Choose files", {multiple: true}, files => add_files(files)));
    const add_files = files => save(async () => {
      toast(`Adding ${files.length} ${files.length === 1 ? "file" : "files"}…`);
      try { const n = await upload(id, files); toast(n ? `${n} files were skipped because the app does not use that kind.` : "Files added."); }
      finally { if (mine === page) await again(); }
    });
    for (const t of ["dragenter", "dragover"]) drop.addEventListener(t, e => { e.preventDefault(); drop.classList.add("over"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("over"));
    drop.addEventListener("drop", e => { e.preventDefault(); drop.classList.remove("over"); add_files([...e.dataTransfer.files]); });

    const files = h("section", {cls: "card"}, h("h2", {}, "1. Files"), drop,
      d.files.length > 0 && h("div", {cls: "scroll"}, h("table", {}, h("thead", {}, h("tr", {}, ["File", "Used as", "Size", ""].map(t => h("th", {}, t)))),
        h("tbody", {}, d.files.map(f => h("tr", {}, h("td", {}, f.name), h("td", {}, h("select", {"aria-label": `Use of ${f.name}`, "data-key": "role/" + f.name,
          onchange: ev => { const want = ev.target.value; save(async () => {
            try { await post(api(id, `/files/${encodeURIComponent(f.name)}/role`), {role: want === "Use this file" ? kind(f.name) : want}); } finally { await again(); }
          }); }}, roles(f).map(r => h("option", {selected: r === f.role}, r)))),
          h("td", {}, size(f.size)),
          h("td", {}, h("button", {cls: "link", type: "button", onclick: () => save(async () => {
            await call(api(id, `/files/${encodeURIComponent(f.name)}`), {method: "DELETE"}); await again();
          })}, "Remove"))))))),
      d.staad && h("p", {cls: "quiet"}, `STAAD.Pro model${d.staad.name ? " " + d.staad.name : ""}: ${d.staad.supports} supports, ${d.staad.loads} load cases, ${d.staad.combinations} combinations.`));

    const steel = (f, k) => h("td", {cls: "text"}, f.provided[k] ? String(f.provided[k]) : "");
    const faces = [["top_x", "Top X"], ["top_z", "Top Z"], ["bot_x", "Bottom X"], ["bot_z", "Bottom Z"]];
    const steelTable = h("div", {cls: "scroll"}, h("table", {cls: "grid"},
      h("thead", {}, h("tr", {}, ["", "Face", "Bars", "Provided (mm²/m)", "Required (mm²/m)"].map(t => h("th", {}, t)))),
      h("tbody", {}, d.footings.flatMap(f => faces.map(([k, name], i) => h("tr", {},
        i === 0 && h("td", {cls: "text", rowspan: "4"}, h("strong", {}, f.tag)),
        h("td", {cls: "text"}, name),
        h("td", {cls: f.cells[k].source}, input(`${f.tag}/${k}`, f.cells[k].value, typed(f.tag, k), {"aria-label": `${f.tag} ${name} bars`, placeholder: "Y12@150"})),
        steel(f, k),
        h("td", {cls: f.cells["req_" + k].source}, input(`${f.tag}/req_${k}`, f.cells["req_" + k].value, typed(f.tag, "req_" + k), {"aria-label": `${f.tag} ${name} required`, inputmode: "decimal"}))))))));

    const values = h("section", {cls: "card"}, h("h2", {}, "2. Check the values"),
      h("p", {cls: "quiet"}, "Click any value to change it. Your value is saved and replaces the one from the files."),
      h("div", {cls: "key"}, h("span", {}, h("i"), "Read from files"), h("span", {}, h("i", {cls: "k2"}), "Typed by you"), h("span", {}, h("i", {cls: "k3"}), "Missing")),
      h("h3", {}, "Base plates"), h("p", {cls: "statement"}, d.statement),
      d.plates.length ? grid(d.plates, "BP", [["count", "Nos."], ["size", "Size (mm)", "400x350x20"], ["bolts_each", "Bolts per plate"], ["bolt_dia", "Bolt dia (mm)"], ["bolt_grade", "Bolt grade"], ["pedestal", "Pedestal", "PD1"]],
        [["Total bolts", p => p.bolts ? String(p.bolts) : ""]]) : null,
      add(d.plates, "BP", "size in mm", "size", "400x350x20"),
      h("h3", {}, "Footing sizes"),
      d.footings.length ? grid(d.footings, "F", [["x", "X (mm)"], ["z", "Z (mm)"], ["thickness", "Thickness (mm)"], ["bof", "BOF below FGL (m)"]], [["Nos.", f => String(f.count)]]) : nothing("No footings yet. Add the STAAD Foundation file."),
      add(d.footings, "F", "X size in mm", "x", "3000"),
      d.footings.length > 0 && [h("h3", {}, "Footing steel"), h("p", {cls: "quiet"}, "STAAD Foundation does not save the steel required. Take it from its calculation report."), steelTable],
      h("h3", {}, "Pedestals"),
      d.pedestals.length ? grid(d.pedestals, "PD", [["count", "Nos."], ["x", "X (mm)"], ["z", "Z (mm)"], ["height", "Height (mm)"], ["bars", "Main bars", "12-Y20"], ["ties", "Stirrups", "T10@200"], ["footings", "On footings", "F1, F2"]],
        [["Steel %", p => p.percent ? String(p.percent) : ""]]) : nothing("No pedestals yet."),
      add(d.pedestals, "PD", "X size in mm", "x", "600"),
      d.removed.length > 0 && h("p", {cls: "quiet"}, "Removed by you: ", d.removed.map(t => h("button", {cls: "link", type: "button", onclick: () => typed(t, "remove")("", () => {})}, `bring back ${t}`))));

    const long = k => k === "description";
    const details = h("section", {cls: "card"}, h("h2", {}, "3. Report details"),
      h("p", {cls: "quiet"}, "A new report starts with the shared details from the last one you worked on."),
      h("div", {cls: "fields"}, d.fields.map(k => h("label", {cls: long(k) ? "wide" : ""}, label(k),
        input("detail/" + k, d.details[k], v => save(async () => { await post(api(id, "/details"), {[k]: v}); if (mine === page) await again(); }),
          {cls: d.details[k] ? "" : "missing", ...(long(k) ? {rows: "3"} : {})})))));

    const src = made.pdf ? api(id, "/report.pdf") + "?" + encodeURIComponent(made.pdf) : null;
    let frame = null;
    if (src) { frame = oldFrame && oldFrame.getAttribute("src") === src ? oldFrame : h("iframe", {src, title: "The finished report"}); }
    const result = h("section", {cls: "card", id: "result"}, h("h2", {}, "4. Report"),
      src ? [h("p", {cls: "quiet"}, `Made ${made.when}.`, d.changed ? " Something has changed since then, so make it again." : ""),
        h("div", {cls: "row"}, h("a", {cls: "button", href: api(id, "/report.pdf?download")}, "Download PDF"), h("a", {cls: "button", href: api(id, "/report.docx")}, "Download Word")), frame]
        : nothing(made.docx ? "The PDF could not be made. See the list of things to check." : "Your report appears here after you make it."));

    const side = h("aside", {cls: "card side"},
      h("button", {cls: "main", disabled: busy, onclick: () => { document.activeElement.blur(); save(async () => { await post("/api/make", {ids: [id]}); await again(); }); }},
        busy ? "Making the report…" : d.made ? "Make the report again" : "Make the report"),
      d.job && !busy && h("p", {cls: "banner"}, d.job),
      d.files.length === 0 && !d.footings.length ? h("p", {cls: "quiet"}, "Add the files first. Anything missing or not matching will be listed here.") : [
        h("h3", {}, d.checks.length ? `${d.checks.length} to check` : "Nothing left to check"),
        h("p", {cls: "quiet"}, d.checks.length ? "You can still make the report. Missing values will show as TO CONFIRM."
          : "The files agree with each other. An engineer must still check and approve the design."),
        h("ul", {cls: "list"}, d.checks.map(c => h("li", {}, c))),
        d.notes.length > 0 && [h("h3", {}, "Notes"), h("ul", {cls: "list quiet"}, d.notes.map(c => h("li", {}, c)))]]);
    $("main").replaceChildren(h("div", {cls: "layout"}, h("div", {}, files, values, details, result), side));
  });
  clearTimeout(timer);
  if (busy) timer = setTimeout(safely(async () => {
    if (mine !== page) return;
    const row = (await call("/api/reports")).reports.find(r => r.id === id);
    if (mine !== page) return;
    if (row && (row.job === "waiting" || row.job === "making")) return report(id);
    await report(id);
    if (row && row.pdf) { toast("The report is ready."); $("result").scrollIntoView({block: "start"}); }
  }), 1000);
}
const kind = name => /\.std$/i.test(name) ? "STAAD.Pro" : /\.sfa$/i.test(name) ? "STAAD Foundation" : /\.(dxf|dwg)$/i.test(name) ? "Drawing" : "Location picture";

/* ---------- start ---------- */
async function go() {
  page++; clearTimeout(timer);
  const id = decodeURIComponent(location.hash.slice(1));
  await saving;
  try { await (id ? report(id) : home()); scrollTo(0, 0); }
  catch (e) { $("main").replaceChildren(h("p", {cls: "banner"}, e.message), h("a", {href: "#"}, "All reports")); }
}
addEventListener("hashchange", go);
for (const t of ["dragover", "drop"]) addEventListener(t, e => e.preventDefault());  // a missed drop must not replace the page
go();
