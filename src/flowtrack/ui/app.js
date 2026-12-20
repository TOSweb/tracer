/* Flow Explorer UI. No dependencies. */
"use strict";
(() => {
  // ------------------------------------------------------------------ utils
  const $ = (s, r = document) => r.querySelector(s);
  const SVGNS = "http://www.w3.org/2000/svg";

  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v == null || v === false) continue;
        if (k === "class") el.className = v;
        else if (k === "html") el.innerHTML = v;
        else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
        else el.setAttribute(k, v === true ? "" : v);
      }
    }
    for (const kid of kids.flat(Infinity)) {
      if (kid == null || kid === false) continue;
      el.append(kid instanceof Node ? kid : String(kid));
    }
    return el;
  }
  function s(tag, attrs) {
    const el = document.createElementNS(SVGNS, tag);
    for (const k in attrs) el.setAttribute(k, attrs[k]);
    return el;
  }
  const esc = (v) => String(v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const trunc = (t, n) => (t.length > n ? t.slice(0, n - 1) + "…" : t);
  const sum = (arr, f) => arr.reduce((a, x) => a + (f(x) || 0), 0);

  function fmtMs(ms) {
    if (ms == null) return "—";
    if (ms < 1) return `${Math.max(1, Math.round(ms * 1000))}µs`;
    if (ms < 1000) return `${ms.toFixed(ms < 10 ? 2 : 1)}ms`;
    return `${(ms / 1000).toFixed(2)}s`;
  }
  function timeAgo(iso) {
    const d = (Date.now() - new Date(iso).getTime()) / 1000;
    if (d < 5) return "just now";
    if (d < 60) return `${Math.floor(d)}s ago`;
    if (d < 3600) return `${Math.floor(d / 60)}m ago`;
    if (d < 86400) return `${Math.floor(d / 3600)}h ago`;
    return new Date(iso).toLocaleString();
  }

  const KIND_BADGE = { task: "TASK", command: "CMD", script: "PY" };
  const kindBadge = (kind, method) => h("span", { class: `method ${method || kind.toUpperCase()}` }, method || KIND_BADGE[kind] || kind.toUpperCase());
  const stateCls = (st) => (st === "SUCCESS" ? "ok" : st === "FAILURE" ? "err" : "warn");

  // ------------------------------------------------------------------ state
  const S = {
    list: [],
    exec: null,
    calls: [],
    selected: null,
    codeOpen: new Set(),
    collapsed: new Set(),
    groupIdx: new Map(),
    groupOf: new Map(),
    childRuns: new Map(),
    vnodes: new Map(),
    cardOf: new Map(),
    order: [],
    bounds: { w: 0, h: 0 },
    zoom: 1, panX: 40, panY: 30,
    tab: localStorage.getItem("fe.tab") || "inspector",
    showFlows: true,
    sqlScope: null,
    dataPick: null,
    dataView: "tree",
    focusLine: null,
    kind: localStorage.getItem("fe.kind") || "",
  };

  async function api(path, opts) {
    opts = Object.assign({ cache: "no-store" }, opts);
    if (opts.method === "POST") {  // the server only accepts JSON posts (blocks cross-site forms)
      opts.headers = { "Content-Type": "application/json" };
      opts.body = JSON.stringify(opts.json || {});
    }
    const r = await fetch(path, opts);
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
    return r.json();
  }

  // ------------------------------------------------------------------ value rendering
  function short(n, max = 40) {
    if (!n) return "";
    if (n.redacted) return "‹redacted›";
    let out;
    if (n.t === "None") out = "None";
    else if (n.t === "bool") out = n.v ? "True" : "False";
    else if (n.t === "str") out = JSON.stringify(trunc(n.v, max)) + (n.len ? "…" : "");
    else if (n.kind === "model") out = `${n.t}#${n.pk ? short(n.pk) : "?"}`;
    else if (n.kind === "queryset") out = n.evaluated ? `QuerySet[${n.len}]` : "QuerySet (query not run yet)";
    else if (n.kind === "exception") out = `${n.t}(${JSON.stringify(trunc(n.v || "", 30))})`;
    else if (n.v !== undefined) out = String(n.v);
    else if (n.cycle) out = `↻ ${n.t}`;
    else if (n.entries) {
      const keys = n.entries.slice(0, 4).map((e) => e[0]);
      out = `{${keys.join(", ")}${n.len > 4 ? ", …" : ""}}`;
    } else if (n.items) out = `${n.t}[${n.len}]`;
    else if (n.cut) out = n.len != null ? `${n.t}[${n.len}]` : `${n.t}…`;
    else if (n.r) out = n.r;
    else out = n.t;
    return trunc(out, max + 2);
  }
  function typeLabel(n) {
    if (n.kind === "model") return n.t;
    if (n.len != null) return `${n.t}(${n.len})`;
    return n.t;
  }
  function childrenOf(n) {
    if (!n || n.redacted) return null;
    if (n.entries) return n.entries;
    if (n.items) return n.items.map((x, i) => [i, x]);
    if (n.fields) return n.fields;
    if (n.kind === "queryset" && n.sql) return [["sql", { t: "str", v: n.sql }]];
    return null;
  }
  function leaf(n) {
    if (!n) return h("span", { class: "v-cut" }, "—");
    if (n.redacted) return h("span", { class: "v-red" }, "‹redacted›");
    if (n.t === "str") return h("span", { class: "v-str" }, JSON.stringify(n.v) + (n.len ? ` … (${n.len} chars)` : ""));
    if (n.t === "int" || n.t === "float" || n.t === "Decimal" || n.t === "complex") return h("span", { class: "v-num" }, String(n.v), n.t === "Decimal" ? h("span", { class: "t" }, " Decimal") : null);
    if (n.t === "None" || n.t === "bool") return h("span", { class: "v-const" }, short(n));
    if (n.cut) return h("span", { class: "v-cut" }, `${typeLabel(n)} … (nested too deep to record)`);
    if (n.cycle) return h("span", { class: "v-cut" }, `↻ ${n.t} (cycle)`);
    if (n.v !== undefined) return h("span", { class: "v-other" }, String(n.v), h("span", { class: "t" }, ` ${n.t}`));
    if (n.kind === "queryset" && !n.evaluated) return h("span", { class: "v-cut" }, "QuerySet (query not run yet)");
    if (n.r) return h("span", { class: "v-other" }, n.r, h("span", { class: "t" }, ` ${n.t}`));
    return h("span", { class: "v-other" }, typeLabel(n));
  }
  function originChip(o) {
    const c = S.calls[o.call];
    if (!c) return null;
    return h("span", {
      class: "origin",
      title: `This object was returned by ${c.qualname}()${o.path ? " (item " + o.path + ")" : ""}. Click to go there.`,
      onclick: (e) => { e.preventDefault(); e.stopPropagation(); select(o.call); },
    }, `← ${c.name}()${o.path || ""}`);
  }
  function vt(n, key, depth, openDepth) {
    const kids = childrenOf(n);
    const keyEl = key != null ? h("span", { class: "k" }, `${key}:`) : null;
    const orig = n && n.origin ? originChip(n.origin) : null;
    if (!kids || !kids.length) return h("div", { class: "row leaf" }, keyEl, leaf(n), orig);
    const det = h("details", depth < openDepth ? { open: true } : null,
      h("summary", null, keyEl, n.kind === "model" ? null : h("span", { class: "t" }, typeLabel(n)), h("span", { class: "prev" }, short(n, 60)), orig));
    const box = h("div", { class: "kids" });
    det.append(box);
    const fill = () => {
      if (box.childElementCount) return;
      for (const [k, ch] of kids) box.append(vt(ch, k, depth + 1, openDepth));
      if (n.more) box.append(h("div", { class: "row leaf faint" }, `… ${n.more} more (not recorded)`));
    };
    if (det.open) fill();
    det.addEventListener("toggle", fill);
    return det;
  }
  const valueTree = (n, openDepth = 1, key = null) => h("div", { class: "vt" }, vt(n, key, 0, openDepth));
  const strip = (n) => JSON.stringify(n, (k, v) => (k === "origin" ? undefined : v));

  // ------------------------------------------------------------------ executions list
  async function loadList() {
    const params = new URLSearchParams({ q: $("#filter").value, errors: $("#errors-only").checked ? "1" : "", kind: S.kind });
    try {
      S.list = (await api(`api/executions?${params}`)).executions;
    } catch (e) {
      return;
    }
    renderList();
    if (!S.exec && S.list.length && !location.hash) openExec(S.list[0].id);
  }
  function renderList() {
    const ul = $("#exec-list");
    ul.textContent = "";
    if (!S.list.length) {
      ul.append(h("li", { class: "none" }, "No recorded executions yet."));
      return;
    }
    for (const e of S.list) {
      const label = e.method ? e.label.slice(e.method.length + 1) : e.label;
      const st = e.status ? h("span", { class: `status s${String(e.status)[0]}` }, e.status)
        : e.state ? h("span", { class: `status ${e.state === "FAILURE" ? "err" : e.state === "SUCCESS" ? "s2" : "s4"}` }, e.state.toLowerCase())
        : h("span", { class: `status${e.error ? " err" : ""}` }, e.error ? "error" : "ok");
      ul.append(h("li", {
        class: S.exec && S.exec.id === e.id ? "active" : "",
        title: e.label,
        onclick: () => openExec(e.id),
      },
      kindBadge(e.kind, e.method),
      h("span", { class: "path" }, label),
      st,
      h("span", { class: "meta" }, [timeAgo(e.started_at), fmtMs(e.duration_ms), `${e.n_calls} calls`, `${e.n_queries} queries`, e.parent ? "↳ queued" : null].filter(Boolean).join("  ·  "))));
    }
  }

  async function openExec(id, callId) {
    let data;
    try {
      data = await api(`api/executions/${encodeURIComponent(id)}`);
    } catch (e) {
      return;
    }
    prep(data);
    const initial = callId != null && S.calls[callId] ? callId : defaultCall();
    if (initial !== 0) S.codeOpen.add(initial);
    S.selected = initial;
    renderHeader();
    renderList();
    $("#empty").style.display = "none";
    select(initial, { render: true, scroll: false });
    resetView();
  }

  function defaultCall() {
    const ex = S.exec.exception;
    if (ex && ex.call != null) return ex.call;
    const view = S.calls.find((c) => c.is_view);
    if (view) return view.id;
    return S.calls[0].children[0] ?? 0;
  }

  function prep(exec) {
    S.exec = exec;
    S.calls = exec.calls;
    S.codeOpen = new Set();
    S.collapsed = new Set();
    S.groupIdx = new Map();
    S.groupOf = new Map();
    S.childRuns = new Map();
    S.sqlScope = null;
    S.dataPick = null;
    S.focusLine = null;
    for (const c of S.calls) {
      const ch = c.children;
      const runs = [];
      let i = 0;
      while (i < ch.length) {
        let j = i;
        const key = S.calls[ch[i]].key;
        while (j + 1 < ch.length && S.calls[ch[j + 1]].key === key) j++;
        const members = ch.slice(i, j + 1);
        if (members.length >= 3) {
          const g = { key: `g${c.id}_${members[0]}`, members };
          runs.push(g);
          members.forEach((m, idx) => S.groupOf.set(m, { g, idx }));
        } else runs.push(...members);
        i = j + 1;
      }
      S.childRuns.set(c.id, runs);
    }
    S.flowsIn = new Map();
    S.flowsOut = new Map();
    for (const f of exec.flows) {
      if (!S.flowsIn.has(f.to)) S.flowsIn.set(f.to, []);
      if (!S.flowsOut.has(f.from)) S.flowsOut.set(f.from, []);
      S.flowsIn.get(f.to).push(f);
      S.flowsOut.get(f.from).push(f);
    }
  }

  function renderHeader() {
    const e = S.exec;
    const el = $("#exec-title");
    el.textContent = "";
    if (!e) return;
    const req = (e.meta && e.meta.request) || {};
    const resp = (e.meta && e.meta.response) || {};
    const status = resp.status;
    const task = e.meta && e.meta.task;
    el.append(...[
      kindBadge(e.kind, req.method),
      h("span", { class: "label", title: e.label }, req.method ? e.label.slice(req.method.length + 1) : e.label),
      status ? h("span", { class: `status-txt ${status >= 500 ? "err" : status >= 400 ? "warn" : "ok"}`, title: "HTTP status" }, status) : null,
      task && task.state ? h("span", { class: `status-txt ${stateCls(task.state)}` }, task.state.toLowerCase()) : null,
      task && task.parent ? h("span", { class: "metric link-quiet", title: "Open the execution that queued this task", onclick: () => openExec(task.parent.execution, task.parent.call) }, `↰ queued by ${trunc(task.parent.label || "execution", 40)}`) : null,
      h("span", { class: "metric", title: "Total time" }, fmtMs(e.duration_ms)),
      h("span", { class: "metric" }, `${e.calls.length - 1} function calls`),
      h("span", { class: "metric link-quiet", onclick: () => { S.sqlScope = "all"; setTab("sql"); } }, `${e.queries.length} database queries`),
      e.backend !== "monitoring" && (req.asgi || e.calls.some((c) => c.async)) ? h("span", {
        class: "pill warn",
        title: `Async code can only be recorded on Python 3.12 or newer. This recording used Python ${e.python || "older than 3.12"}. Install Python 3.12+ and recreate your virtualenv.`,
      }, `async not fully recorded (needs Python 3.12+)`) : null,
      e.dropped_calls ? h("span", { class: "pill warn", title: "MAX_CALLS reached" }, `${e.dropped_calls} calls not recorded`) : null,
      e.exception ? h("span", {
        class: "pill err click",
        title: e.exception.message,
        onclick: () => (e.exception.call != null ? select(e.exception.call) : setTab("request")),
      }, `⚠ ${e.exception.type}${e.exception.call != null ? " in " + S.calls[e.exception.call].name + "()" : ""}`) : null,
    ].filter(Boolean));
  }

  // ------------------------------------------------------------------ graph model
  const keyOf = (id) => { const g = S.groupOf.get(id); return g ? g.g.key : `c${id}`; };

  function buildVisible() {
    S.vnodes = new Map();
    S.cardOf = new Map();
    const mk = (callId, group) => {
      const c = S.calls[callId];
      const key = group ? group.key : `c${callId}`;
      const v = { key, call: c, group, children: [] };
      S.vnodes.set(key, v);
      if (group) group.members.forEach((m) => S.cardOf.set(m, key));
      else S.cardOf.set(callId, key);
      if (!S.collapsed.has(key)) {
        for (const r of S.childRuns.get(callId) || []) {
          if (typeof r === "number") v.children.push(mk(r, null));
          else v.children.push(mk(r.members[S.groupIdx.get(r.key) || 0], r));
        }
      }
      return v;
    };
    return mk(0, null);
  }
  function cardKeyFor(id) {
    let c = S.calls[id];
    while (c) {
      const k = S.cardOf.get(c.id);
      if (k) return k;
      c = c.parent != null ? S.calls[c.parent] : null;
    }
    return null;
  }
  function descendantCount(c) {
    let n = 0;
    const st = [...c.children];
    while (st.length) { const id = st.pop(); n++; st.push(...S.calls[id].children); }
    return n;
  }

  // ------------------------------------------------------------------ code view (the in-graph source)
  function codeBlock(c) {
    const src = S.exec.sources[c.key];
    if (!src) return h("div", { class: "code-missing" }, "The code for this function was not recorded.");
    const hits = c.lines || {};
    const traced = Object.keys(hits).length > 0;
    const state = {};
    for (const [a, b] of src.spans || []) {
      let ran = false;
      for (let l = a; l <= b; l++) if (hits[l]) { ran = true; break; }
      for (let l = a; l <= b; l++) state[l] = ran ? "exec" : traced ? "skip" : "";
    }
    const ann = {};
    const add = (ln, html) => { if (ln != null) (ann[ln] ||= []).push(html); };

    const callsAt = new Map();
    for (const id of c.children) {
      const ch = S.calls[id];
      const k = `${ch.call_line}|${ch.key}`;
      if (!callsAt.has(k)) callsAt.set(k, []);
      callsAt.get(k).push(ch);
    }
    for (const list of callsAt.values()) {
      const ch = list[0];
      const err = list.some((x) => x.exception);
      add(ch.call_line, `<span class="chip call" data-act="call" data-id="${ch.id}" title="Go to ${esc(ch.qualname)}() · ${fmtMs(sum(list, (x) => x.duration_ms))}">→ ${esc(ch.name)}()${list.length > 1 ? ` ×${list.length}` : ""}${err ? " ⚠" : ""}</span>`);
    }
    const sqlAt = {};
    for (const qi of c.queries) { const q = S.exec.queries[qi]; (sqlAt[q.line] ||= []).push(q); }
    for (const [ln, qs] of Object.entries(sqlAt)) {
      add(+ln, `<span class="chip sql" data-act="sql" data-id="${c.id}" title="Database query (SQL), ${fmtMs(sum(qs, (q) => q.duration_ms))}:\n${esc(trunc(qs[0].sql, 300))}">${qs.length > 1 ? qs.length + " queries" : "query"} · ${sum(qs, (q) => q.rows_fetched || q.rowcount || 0)} rows</span>`);
    }
    if (c.vars && c.vars.length) {
      const byLine = {};
      for (const ev of c.vars) ((byLine[ev.line] ||= {})[ev.name] ||= []).push(ev);
      for (const [ln, names] of Object.entries(byLine)) {
        for (const [name, evs] of Object.entries(names)) {
          const last = evs[evs.length - 1];
          add(+ln, `<span class="chip var" data-act="var" data-id="${c.id}" data-name="${esc(name)}" title="${esc(name)} = ${esc(short(last.value, 300))}${evs.length > 1 ? ` · changed ${evs.length}× on this line (showing last). Click for history.` : ""}">${esc(name)} = ${esc(short(last.value, 36))}${evs.length > 1 ? ` <span class="faint">×${evs.length}</span>` : ""}</span>`);
        }
      }
    } else if (c.locals && src.assigns) {
      for (const [name, node] of c.locals) {
        const lines = src.assigns[name];
        if (!lines) continue;
        const ran = lines.filter((l) => hits[l]);
        const ln = (ran.length ? ran : lines).at(-1);
        add(ln, `<span class="chip var final" data-act="var" data-id="${c.id}" data-name="${esc(name)}" title="Value when the function finished">${esc(name)} = ${esc(short(node, 36))}</span>`);
      }
    }
    const modelEv = new Map();
    for (const i of c.events || []) {
      const ev = S.exec.events[i];
      if (ev.type === "task.sent") add(ev.line, `<span class="chip task" data-act="task" data-task="${esc(ev.data.task_id)}" title="Queued Celery task ${esc(ev.data.task)} (${esc(ev.data.task_id)}). Click to open its run.">⇢ queues ${esc(ev.data.task.split(".").pop())}</span>`);
      else if (ev.type.startsWith("model.")) {
        const k = `${ev.line}|${ev.type}|${ev.data.model}`;
        modelEv.set(k, (modelEv.get(k) || 0) + 1);
      }
    }
    for (const [k, n] of modelEv) {
      const [ln, type, model] = k.split("|");
      add(+ln, `<span class="chip model" data-act="events" data-id="${c.id}" title="${esc(type)} ${esc(model)} (${n}×). Click for the Events tab.">${esc({ create: "creates", update: "saves", delete: "deletes" }[type.slice(6)] || type.slice(6))} ${esc(model.split(".").pop())}${n > 1 ? ` ×${n}` : ""}</span>`);
    }
    for (const hx of c.handled || []) add(hx.line, `<span class="chip exc" data-act="exc" data-id="${c.id}" title="${esc(hx.message)}">error caught (${esc(hx.type)})</span>`);
    if (c.exception) {
      const x = c.exception;
      add(x.line, `<span class="chip exc" data-act="exc" data-id="${c.id}" title="${esc(x.message)}">⚠ ${esc(x.type)}${x.origin ? "" : " (passed up)"}: ${esc(trunc(x.message, 70))}</span>`);
    }
    const focus = S.focusLine && S.focusLine.call === c.id ? S.focusLine.line : null;
    const rows = src.html.map((code, i) => {
      const ln = src.start + i;
      let cls = state[ln] || "";
      if (c.exception && c.exception.line === ln) cls = "exc";
      if (focus === ln) cls += " focus";
      const n = hits[ln];
      return `<div class="cl ${cls}" data-ln="${ln}"><span class="ln">${ln}</span><span class="hits">${n > 1 ? "×" + n : ""}</span><span class="src">${code || " "}</span>${ann[ln] ? `<span class="ann">${tidyChips(ann[ln])}</span>` : ""}</div>`;
    }).join("");
    const executed = Object.keys(hits).length;
    return h("div", { class: "code", onclick: (e) => e.stopPropagation() },
      h("div", { class: "code-head" },
        h("span", null, `${src.file}:${src.start}–${src.end}`),
        traced ? h("span", null, `${executed} lines ran`) : null,
        c.vars && c.vars.length ? h("span", { class: "m-var" }, `${c.vars.length} value changes (variables)`) : (c.locals ? h("span", null, "values at the end") : null),
        c.vars_sampled ? h("span", { title: `Long loop: after ${50} passes only every 10th pass is kept, plus the last value` }, "long loop: some passes skipped (sampled)") : null,
        watchButton(c)),
      h("div", { class: "code-body", html: rows }));
  }

  // Step-by-step recording (variable history) for one function, from its next run on.
  function watchButton(c) {
    if (!c.module || !c.qualname) return null;
    const key = `${c.module}.${c.qualname}`;
    const on = (S.exec.watched || []).includes(key);
    if (!on && c.vars && c.vars.length) {  // switched on in settings, not from here
      return h("span", { class: "watch on fixed", title: "Turned on in your Django settings (FLOW_EXPLORER TRACK_VARIABLE_CHANGES)" }, "✓ Step by step (history)");
    }
    return h("button", {
      class: "watch" + (on ? " on" : ""),
      title: on
        ? "Every line's value changes are recorded for this function. Click to stop (it makes the page slower)."
        : "Record how each variable changes, line by line, the next time this function runs.",
      onclick: async (e) => {
        e.stopPropagation();
        try {
          const r = await api("api/watch", { method: "POST", json: { name: key, on: !on } });
          S.exec.watched = r.watched;
          S.watchNote = on ? null : key;
          renderGraph();
        } catch (err) { console.warn("flow explorer: could not save", err); }
      },
    }, on ? (S.watchNote === key ? "✓ Step by step on: run the page again" : "✓ Step by step (history)") : "Record step by step (history)");
  }

  const CHIP_ORDER = ["chip exc", "chip call", "chip task", "chip sql", "chip model", "chip var"];
  function chipRank(html) {
    const i = CHIP_ORDER.findIndex((c) => html.startsWith(`<span class="${c}`));
    return i < 0 ? 99 : i;
  }

  function tidyChips(list) {
    const sorted = list.sort((a, b) => chipRank(a) - chipRank(b));
    const vars = sorted.filter((x) => x.startsWith('<span class="chip var'));
    if (vars.length <= 2) return sorted.join("");
    const keep = sorted.filter((x) => !x.startsWith('<span class="chip var')).concat(vars.slice(0, 2));
    return keep.join("") + `<span class="chip more" title="${vars.length - 2} more values: see the Values tab">+${vars.length - 2}</span>`;
  }

  function onChip(e) {
    const chip = e.target.closest(".chip");
    if (!chip) return;
    e.stopPropagation();
    const id = +chip.dataset.id;
    const act = chip.dataset.act;
    if (act === "call") select(id);
    else if (act === "sql") { select(id, { scroll: false }); S.sqlScope = "call"; setTab("sql"); }
    else if (act === "var") { S.dataPick = { call: id, kind: "var", name: chip.dataset.name }; select(id, { scroll: false }); setTab("data"); }
    else if (act === "exc") { select(id, { scroll: false }); setTab("inspector"); }
    else if (act === "task") openTaskRun(chip.dataset.task, chip);
    else if (act === "events") { select(id, { scroll: false }); setTab("events"); }
  }

  // ------------------------------------------------------------------ graph cards
  function cardEl(v) {
    const c = v.call;
    const isRoot = c.id === 0;
    const e = S.exec;
    const codeOn = !isRoot && S.codeOpen.has(c.id);
    const err = isRoot ? !!e.exception : !!c.exception;
    const collapsed = S.collapsed.has(v.key);
    const el = h("div", {
      class: `card${isRoot ? " root" : ""}${err ? " error" : ""}${codeOn ? " has-code" : ""}`,
      "data-key": v.key,
    });
    const hasSrc = !isRoot && e.sources[c.key];
    const tags = [
      c.is_view ? h("span", { class: "tag", title: "Where this recording starts" }, e.kind === "task" ? "start (task)" : e.kind === "request" ? "start (view)" : "start") : null,
      c.async ? h("span", { class: "tag tag-flow", title: "Can pause while waiting (async)" }, "async") : null,
      c.thread ? h("span", { class: "tag tag-thread", title: `Ran in another thread: ${c.thread}` }, "side job (thread)") : null,
      c.generator && !c.async ? h("span", { class: "tag", title: "Gives values one at a time (generator)" }, "generator") : null,
    ].filter(Boolean);
    el.append(h("div", { class: "card-h" },
      h("span", { class: "fn", title: isRoot ? e.label : `${c.module}.${c.qualname}` },
        isRoot ? e.label : c.qualname.includes(".") ? c.qualname.split(".").slice(-2).join(".") : c.name),
      isRoot ? null : h("span", { class: "sig" }, `(${c.args.map((a) => a[0]).join(", ")})`),
      h("span", { class: "card-actions" },
        hasSrc ? h("button", { class: `card-btn${codeOn ? " on" : ""}`, type: "button", title: codeOn ? "Hide code (C)" : "Show code (C)", "aria-label": codeOn ? "Hide code" : "Show code", onclick: (ev) => { ev.stopPropagation(); toggleCode(c.id); } }, "{ }") : null,
        c.children.length ? h("button", { class: "card-btn", type: "button", title: collapsed ? "Show called functions" : "Hide called functions", onclick: (ev) => { ev.stopPropagation(); toggleCollapse(v.key); } }, collapsed ? `+${descendantCount(c)}` : "−") : null),
    ));
    const q = isRoot ? e.queries.length : c.queries.length;
    const tasks = isRoot ? 0 : c.events.filter((i) => e.events[i].type === "task.sent").length;
    const meta = [
      isRoot ? h("span", null, `${e.calls.length - 1} calls`) : h("span", { class: "loc", title: "File and line" }, `${c.file}:${c.line}`),
      h("span", { title: "Total time" }, fmtMs(c.duration_ms)),
      q ? h("span", { class: "m-sql", title: "Database queries (SQL)" }, `${q} ${q === 1 ? "query" : "queries"}`) : null,
      c.resumes ? h("span", { title: `Paused ${c.resumes}× while waiting (await)` }, `paused ${c.resumes}×`) : null,
      !isRoot && S.flowsIn.has(c.id) ? h("span", { class: "m-flow", title: "Gets data returned by another function (data flow)" }, "← data") : null,
      tasks ? h("span", { class: "m-flow", title: "Background jobs it queued (Celery tasks)" }, `⇢ ${tasks} task${tasks > 1 ? "s" : ""}`) : null,
      isRoot && e.meta.response ? h("span", { class: `m-${e.meta.response.status >= 500 ? "err" : e.meta.response.status >= 400 ? "warn" : "ok"}`, title: "HTTP status" }, e.meta.response.status) : null,
      isRoot && e.meta.task && e.meta.task.state ? h("span", { class: `m-${stateCls(e.meta.task.state)}` }, e.meta.task.state.toLowerCase()) : null,
    ].filter(Boolean);
    el.append(h("div", { class: "card-m" }, ...meta.flatMap((m, i) => (i ? [h("span", { class: "dot" }, "·"), m] : [m])), ...tags));
    if (isRoot && e.exception) el.append(h("div", { class: "card-r raised" }, `⚠ ${e.exception.type}: ${e.exception.message}`));
    else if (c.exception) el.append(h("div", { class: "card-r raised", title: c.exception.message }, `⚠ ${c.exception.origin ? "error" : "error passed up"} (${c.exception.type}): ${c.exception.message}`));
    else if (!isRoot && c.ret) el.append(h("div", { class: "card-r", title: short(c.ret, 400) }, h("span", { class: "arrow" }, "→ "), short(c.ret, 56)));
    if (v.group) {
      const g = v.group;
      const idx = g.members.indexOf(c.id);
      const total = sum(g.members, (m) => S.calls[m].duration_ms);
      const errs = g.members.filter((m) => S.calls[m].exception).length;
      const go = (i) => { i = Math.max(0, Math.min(g.members.length - 1, i)); select(g.members[i]); };
      el.append(h("div", { class: "stepper", onclick: (ev) => ev.stopPropagation() },
        h("span", { title: `${g.members.length} calls in a row, ${fmtMs(total)} in total` }, `called ${g.members.length}×`),
        h("button", { class: "card-btn", type: "button", title: "Previous call ( [ )", onclick: () => go(idx - 1) }, "‹"),
        h("b", null, `${idx + 1}/${g.members.length}`),
        h("input", { type: "range", min: 0, max: g.members.length - 1, value: idx, "aria-label": "Call instance", oninput: (ev) => go(+ev.target.value) }),
        h("button", { class: "card-btn", type: "button", title: "Next call ( ] )", onclick: () => go(idx + 1) }, "›"),
        errs ? h("span", { class: "m-err", title: "Calls that stopped with an error" }, `${errs} with errors`) : h("span", null, fmtMs(total)),
      ));
    }
    if (codeOn) el.append(codeBlock(c));
    el.addEventListener("click", () => select(c.id, { scroll: false }));
    return el;
  }

  // ------------------------------------------------------------------ layout & draw
  const COL_GAP = 96, ROW_GAP = 20;

  function renderGraph() {
    const cards = $("#cards");
    cards.textContent = "";
    if (!S.exec) return;
    const root = buildVisible();
    const order = [];
    (function walk(v, d) { v.depth = d; order.push(v); v.children.forEach((c) => walk(c, d + 1)); })(root, 0);
    const frag = document.createDocumentFragment();
    for (const v of order) { v.el = cardEl(v); frag.append(v.el); }
    cards.append(frag);
    for (const v of order) { v.w = v.el.offsetWidth; v.h = v.el.offsetHeight; }
    const colW = [];
    for (const v of order) colW[v.depth] = Math.max(colW[v.depth] || 0, v.w);
    const colX = [0];
    for (let i = 1; i < colW.length; i++) colX[i] = colX[i - 1] + colW[i - 1] + COL_GAP;
    let maxY = 0;
    (function lay(v, y) {
      v.x = colX[v.depth];
      v.y = y;
      let cy = y;
      for (const c of v.children) cy = lay(c, cy) + ROW_GAP;
      const bottom = Math.max(y + v.h, v.children.length ? cy - ROW_GAP : y);
      maxY = Math.max(maxY, bottom);
      return bottom;
    })(root, 0);
    for (const v of order) v.el.style.transform = `translate(${v.x}px, ${v.y}px)`;
    S.order = order;
    S.bounds = { w: Math.max(...order.map((v) => v.x + v.w)) + 200, h: maxY };
    const svgEl = $("#edges");
    svgEl.setAttribute("width", S.bounds.w);
    svgEl.setAttribute("height", S.bounds.h + 40);
    refreshSelection();
    applyTransform();
    if (S.focusLine) {
      const v = S.vnodes.get(S.cardOf.get(S.focusLine.call));
      const row = v && v.el.querySelector(`.cl[data-ln="${S.focusLine.line}"]`);
      if (row) { const body = row.closest(".code-body"); body.scrollTop = row.offsetTop - body.clientHeight / 2; }
    }
  }

  function selectionSets() {
    const path = new Set();
    let c = S.calls[S.selected];
    while (c) { const k = S.cardOf.get(c.id); if (k) path.add(k); c = c.parent != null ? S.calls[c.parent] : null; }
    const mates = new Set();
    const selKey = S.cardOf.get(S.selected);
    for (const f of S.exec.flows) {
      if (f.from === S.selected) mates.add(cardKeyFor(f.to));
      if (f.to === S.selected) mates.add(cardKeyFor(f.from));
    }
    mates.delete(selKey);
    return { path, mates, selKey };
  }

  function refreshSelection() {
    if (!S.exec) return;
    const { path, mates, selKey } = selectionSets();
    for (const v of S.order) {
      v.el.classList.toggle("selected", v.key === selKey);
      v.el.classList.toggle("onpath", path.has(v.key));
      v.el.classList.toggle("flowmate", mates.has(v.key));
    }
    drawEdges(path);
  }

  function drawEdges(path) {
    const gc = $("#edge-calls"), gf = $("#edge-flows");
    gc.textContent = "";
    gf.textContent = "";
    for (const v of S.order) {
      for (const c of v.children) {
        const x1 = v.x + v.w, y1 = v.y + 22, x2 = c.x, y2 = c.y + 22, mx = (x1 + x2) / 2;
        gc.append(s("path", { d: `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`, class: `edge${path.has(c.key) ? " hot" : ""}` }));
      }
    }
    if (!S.showFlows) return;
    const agg = new Map();
    for (const f of S.exec.flows) {
      const a = cardKeyFor(f.from), b = cardKeyFor(f.to);
      if (!a || !b || a === b) continue;
      const k = `${a}>${b}`;
      if (!agg.has(k)) agg.set(k, { a, b, args: new Set(), hot: false });
      const e = agg.get(k);
      e.args.add(f.arg);
      if (f.from === S.selected || f.to === S.selected) e.hot = true;
    }
    const selKey = S.cardOf.get(S.selected);
    for (const e of agg.values()) {
      const A = S.vnodes.get(e.a), B = S.vnodes.get(e.b);
      if (!A || !B) continue;
      const hot = e.hot || e.a === selKey || e.b === selKey;
      let d, lx, ly;
      if (A.x === B.x) {
        const x1 = A.x + A.w, y1 = A.y + Math.min(A.h - 10, 34), x2 = B.x + B.w + 3, y2 = B.y + 26;
        const bulge = Math.max(x1, x2) + 34 + Math.min(90, Math.abs(y2 - y1) * 0.12);
        d = `M${x1},${y1} C${bulge},${y1} ${bulge},${y2} ${x2},${y2}`;
        lx = bulge - 4; ly = (y1 + y2) / 2;
      } else if (B.x > A.x) {
        const x1 = A.x + A.w, y1 = A.y + A.h / 2, x2 = B.x - 3, y2 = B.y + 30, mx = (x1 + x2) / 2;
        d = `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`;
        lx = mx; ly = (y1 + y2) / 2 - 4;
      } else {
        const x1 = A.x, y1 = A.y + A.h / 2, x2 = B.x + B.w + 3, y2 = B.y + B.h - 12, mx = (x1 + x2) / 2;
        d = `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`;
        lx = mx; ly = (y1 + y2) / 2 - 4;
      }
      gf.append(s("path", { d, class: `flow-edge${hot ? " hot" : ""}`, "marker-end": "url(#arrow-flow)" }));
      const t = s("text", { x: lx, y: ly, class: `flow-label${hot ? " hot" : ""}`, "text-anchor": A.x === B.x ? "start" : "middle" });
      t.textContent = [...e.args].join(", ");
      gf.append(t);
    }
  }

  function applyTransform() {
    $("#world").style.transform = `translate(${S.panX}px, ${S.panY}px) scale(${S.zoom})`;
    $("#zoom-label").textContent = `${Math.round(S.zoom * 100)}%`;
  }
  function resetView() { S.zoom = 1; S.panX = 40; S.panY = 30; applyTransform(); scrollToCard(S.selected, true); }
  function fit() {
    const g = $("#graph").getBoundingClientRect();
    const w = S.bounds.w - 160, hgt = S.bounds.h;
    S.zoom = Math.max(0.15, Math.min(1, (g.width - 60) / w, (g.height - 60) / hgt));
    S.panX = (g.width - w * S.zoom) / 2;
    S.panY = Math.max(20, (g.height - hgt * S.zoom) / 2);
    applyTransform();
  }
  function zoomAt(f, cx, cy) {
    const z = Math.max(0.15, Math.min(2.5, S.zoom * f));
    S.panX = cx - (cx - S.panX) * (z / S.zoom);
    S.panY = cy - (cy - S.panY) * (z / S.zoom);
    S.zoom = z;
    applyTransform();
  }
  function scrollToCard(id, onlyIfHidden = true) {
    const v = S.vnodes.get(S.cardOf.get(id));
    if (!v) return;
    const g = $("#graph").getBoundingClientRect();
    const x = v.x * S.zoom + S.panX, y = v.y * S.zoom + S.panY;
    const w = v.w * S.zoom, hh = Math.min(v.h * S.zoom, g.height - 40);
    const visible = x >= 10 && y >= 10 && x + Math.min(w, g.width - 40) <= g.width - 10 && y + hh <= g.height - 10;
    if (onlyIfHidden && visible) return;
    if (x < 10 || x + w > g.width - 10) S.panX = Math.max(-v.x * S.zoom + 30, Math.min(g.width * 0.3, g.width - w - 30) - v.x * S.zoom);
    if (y < 10 || y + hh > g.height - 10) S.panY = 40 - v.y * S.zoom;
    applyTransform();
  }

  // ------------------------------------------------------------------ selection
  function select(id, { scroll = true, render = false } = {}) {
    if (!S.exec || !S.calls[id]) return;
    S.selected = id;
    let need = render;
    const chain = [];
    for (let c = S.calls[id]; c; c = c.parent != null ? S.calls[c.parent] : null) chain.push(c);
    for (const x of chain) {
      const g = S.groupOf.get(x.id);
      if (g && (S.groupIdx.get(g.g.key) || 0) !== g.idx) { S.groupIdx.set(g.g.key, g.idx); need = true; }
    }
    for (const x of chain.slice(1)) if (S.collapsed.delete(keyOf(x.id))) need = true;
    if (S.focusLine && S.focusLine.call !== id) { S.focusLine = null; need = true; }
    if (need) renderGraph();
    else refreshSelection();
    if (S.dataPick && S.dataPick.call !== id) S.dataPick = null;
    renderTab();
    history.replaceState(null, "", `#/${S.exec.id}/${id}`);
    if (scroll) scrollToCard(id);
  }
  function toggleCode(id) {
    if (S.codeOpen.has(id)) S.codeOpen.delete(id); else S.codeOpen.add(id);
    S.selected = id;
    renderGraph();
    renderTab();
    scrollToCard(id);
  }
  function toggleCollapse(key) {
    if (S.collapsed.has(key)) S.collapsed.delete(key); else S.collapsed.add(key);
    renderGraph();
  }
  function showLine(callId, line) {
    if (callId !== 0) S.codeOpen.add(callId);
    S.focusLine = { call: callId, line };
    select(callId, { render: true, scroll: false });
    scrollToCard(callId, false);
  }

  // ------------------------------------------------------------------ bottom tabs
  function setTab(t) {
    S.tab = t;
    localStorage.setItem("fe.tab", t);
    renderTab();
  }
  function callLink(id, text, line) {
    const c = S.calls[id];
    if (!c) return h("span", { class: "faint" }, "—");
    return h("span", { class: "link", title: `${c.module}.${c.qualname}`, onclick: () => (line ? showLine(id, line) : select(id)) },
      text || (id === 0 ? "(request)" : `${c.name}()`));
  }
  function subtreeIds(id) {
    const out = [];
    const st = [id];
    while (st.length) { const x = st.pop(); out.push(x); st.push(...S.calls[x].children); }
    return out;
  }

  function renderTab() {
    for (const b of document.querySelectorAll("#tabs button")) {
      b.classList.toggle("active", b.dataset.tab === S.tab);
      b.setAttribute("aria-selected", b.dataset.tab === S.tab);
    }
    const body = $("#tab-body");
    const top = body.scrollTop;
    body.textContent = "";
    if (!S.exec) { body.append(h("p", { class: "empty-note" }, "Pick a recording from the list on the left.")); return; }
    const c = S.calls[S.selected] || S.calls[0];
    const sqlBtn = document.querySelector('#tabs [data-tab="sql"]');
    sqlBtn.innerHTML = `Database (SQL)<span class="count">${S.exec.queries.length}</span>`;
    document.querySelector('#tabs [data-tab="request"]').textContent = { task: "Task", command: "Command", script: "Script" }[S.exec.kind] || "Request";
    const evBtn = document.querySelector('#tabs [data-tab="events"]');
    evBtn.innerHTML = `Events<span class="count">${S.exec.events.length}</span>`;
    const fn = { inspector: tabInspector, data: tabData, sql: tabSql, timeline: tabTimeline, events: tabEvents, request: tabRequest }[S.tab] || tabInspector;
    body.append(fn(c));
    if (S.tab === "timeline") {
      const row = body.querySelector(".tl-row.selected");
      if (row) row.scrollIntoView({ block: "nearest" });
    } else body.scrollTop = top;
  }

  function named(name, node, extra) {
    return h("div", { class: "named-value" }, h("div", { class: "vt" }, vt(node, name, 0, 1)), extra || null);
  }

  function exceptionBox(x, c) {
    return h("div", { class: "box-err" },
      h("div", { class: "et" }, x.origin ? `Error here (${x.type})` : `Error from a called function (${x.type})`),
      h("div", null, x.message),
      h("div", { class: "faint" }, "at line ", h("span", { class: "link", onclick: () => showLine(c.id, x.line) }, x.line)),
      x.locals ? h("details", null, h("summary", { class: "muted" }, "Variables at the error"), ...x.locals.map(([k, v]) => named(k, v))) : null);
  }

  function tabInspector(c) {
    if (c.id === 0) return rootInspector();
    const e = S.exec;
    const kids = c.children.map((i) => S.calls[i]);
    const childMs = sum(kids, (k) => k.duration_ms);
    const qs = c.queries.map((i) => e.queries[i]);
    const subQ = sum(subtreeIds(c.id), (i) => S.calls[i].queries.length);
    const localsByName = new Map((c.locals || []).map(([k, v]) => [k, v]));
    const fin = S.flowsIn.get(c.id) || [];
    const fout = S.flowsOut.get(c.id) || [];

    const left = h("div", null,
      h("div", { class: "title-fn" }, `${c.qualname}()`),
      h("div", { class: "sub" }, h("span", { class: "link", title: "Show this function's code in the graph", onclick: () => showLine(c.id, c.line) }, `${c.file}:${c.line}`), ` · ${c.module}`),
      h("dl", { class: "kv" },
        h("dt", null, "Total time"), h("dd", null, fmtMs(c.duration_ms)),
        h("dt", null, "Own time (self time)"), h("dd", null, c.async && kids.some((k) => k.async)
          ? h("span", { class: "faint", title: "Awaited coroutines overlapped, so their times do not add up" }, "— (ran in parallel)")
          : fmtMs(Math.max(0, (c.duration_ms || 0) - childMs))),
        c.resumes ? [h("dt", null, "Paused"), h("dd", null, `${c.resumes}× (await / yield)`)] : null,
        h("dt", null, "Called by"), h("dd", null, callLink(c.parent, null), c.call_line ? [" line ", h("span", { class: "link", onclick: () => showLine(c.parent, c.call_line) }, c.call_line)] : null),
        h("dt", null, "Database (SQL)"), h("dd", null, qs.length ? h("span", { class: "link", onclick: () => { S.sqlScope = "call"; setTab("sql"); } }, `${qs.length} ${qs.length === 1 ? "query" : "queries"} · ${fmtMs(sum(qs, (q) => q.duration_ms))}`) : "none here", subQ > qs.length ? h("span", { class: "faint" }, ` · ${subQ} incl. called functions`) : null),
        h("dt", null, "Functions it called"), h("dd", null, String(kids.length)),
      ),
      c.exception ? h("div", null, exceptionBox(c.exception, c)) : null,
      (c.handled || []).length ? h("div", { class: "section" }, h("h3", null, "Caught errors (exceptions)"), ...c.handled.map((x) => h("div", { class: "faint mono" }, `line ${x.line}: ${x.type}: ${x.message}`))) : null,
      fin.length || fout.length ? h("div", { class: "section" }, h("h3", null, "Data in and out (data flow)"),
        h("ul", { class: "list" },
          ...fin.map((f) => h("li", null, h("span", { class: "faint" }, "input "), h("code", null, f.arg), h("span", { class: "faint" }, f.path ? ` ← ${f.path} of ` : " ← output of "), callLink(f.from, `${S.calls[f.from].name}()`))),
          ...fout.map((f) => h("li", null, h("span", { class: "faint" }, f.path ? `output ${f.path} → ` : "output → "), callLink(f.to, `${S.calls[f.to].name}(${f.arg})`))))) : null,
      kids.length ? h("div", { class: "section" }, h("h3", null, `Functions it called (${kids.length})`),
        h("ul", { class: "list" }, ...kids.slice(0, 60).map((k) => h("li", null, callLink(k.id), h("span", { class: "faint" }, ` line ${k.call_line} · ${fmtMs(k.duration_ms)}`), k.exception ? h("span", { style: "color:var(--err)" }, " ⚠") : null)),
          kids.length > 60 ? h("li", { class: "faint" }, `… ${kids.length - 60} more`) : null)) : null,
    );

    const args = h("div", null, h("h3", null, "Inputs (arguments)"),
      c.args.length ? c.args.map(([k, v]) => {
        const after = localsByName.get(k);
        const mutated = after && strip(after) !== strip(v);
        return named(k, v, mutated ? h("div", { style: "padding-left:16px" }, h("span", { class: "badge mut" }, "changed inside (mutated)"), h("div", { class: "vt" }, vt(after, "at the end", 0, 0))) : null);
      }) : h("div", { class: "empty-note" }, "No inputs"),
      h("h3", { class: "gap-top" }, "Output (return value)"),
      c.exception ? h("div", { class: "empty-note" }, `No output: error (${c.exception.type})`) : c.ret ? valueTree(c.ret, 1) : h("div", { class: "empty-note" }, "Not recorded"));

    const argNames = new Set(c.args.map((a) => a[0]));
    const locs = (c.locals || []).filter(([k]) => !argNames.has(k));
    const locals = h("div", null, h("h3", null, "Variables (locals)"),
      c.locals == null ? h("div", { class: "empty-note" }, "Not recorded (CAPTURE_LOCALS)") : locs.length ? locs.map(([k, v]) => named(k, v)) : h("div", { class: "empty-note" }, "None besides the inputs"),
      c.vars && c.vars.length ? h("div", { class: "gap-top" }, h("span", { class: "link", onclick: () => { S.dataPick = { call: c.id, kind: "var", name: c.vars[0].name }; setTab("data"); } }, `Step by step (${c.vars.length} changes) →`)) : null);
    return h("div", { class: "cols" }, left, args, locals);
  }

  function rootInspector() {
    const e = S.exec;
    const req = e.meta.request || {};
    const slow = [...S.calls.slice(1)].sort((a, b) => (b.duration_ms || 0) - (a.duration_ms || 0)).slice(0, 8);
    const heavy = [...S.calls.slice(1)].filter((c) => c.queries.length).sort((a, b) => b.queries.length - a.queries.length).slice(0, 8);
    return h("div", { class: "cols" },
      h("div", null, h("div", { class: "title-fn" }, e.label),
        h("dl", { class: "kv" },
          h("dt", null, "Type"), h("dd", null, { request: "Web request", task: "Background task (Celery)", command: "Command (manage.py)", script: "Python script" }[e.kind] || e.kind),
          req.view ? [h("dt", null, "Handled by (view)"), h("dd", { class: "mono" }, req.view)] : null,
          h("dt", null, "Started"), h("dd", null, new Date(e.started_at).toLocaleString()),
          h("dt", null, "Total time"), h("dd", null, fmtMs(e.duration_ms)),
          h("dt", null, "Functions"), h("dd", null, `${e.calls.length - 1} calls, ${Object.keys(e.sources).length} functions`),
          h("dt", null, "Database (SQL)"), h("dd", null, `${e.queries.length} queries · ${fmtMs(sum(e.queries, (q) => q.duration_ms))}`)),
        e.exception ? h("div", null, h("div", { class: "box-err" }, h("div", { class: "et" }, e.exception.type), h("div", null, e.exception.message),
          e.exception.call != null ? h("div", null, "error raised in ", callLink(e.exception.call)) : null)) : null),
      h("div", null, h("h3", null, "Slowest functions"), h("ul", { class: "list" }, ...slow.map((c) => h("li", null, callLink(c.id), h("span", { class: "faint" }, fmtMs(c.duration_ms)))))),
      h("div", null, h("h3", null, "Most database queries"), heavy.length ? h("ul", { class: "list" }, ...heavy.map((c) => h("li", null, callLink(c.id), h("span", { style: "color:var(--sql)" }, `${c.queries.length} queries`)))) : h("div", { class: "empty-note" }, "No database queries")));
  }

  // ---- data tab
  function tabularRows(n) {
    if (!n) return null;
    const items = n.items;
    if (items && items.length) {
      const objs = items.filter((x) => x.entries || x.fields);
      if (objs.length === items.length) {
        const cols = [];
        const seen = new Set();
        for (const it of items.slice(0, 50)) for (const [k] of it.entries || it.fields) if (!seen.has(k) && cols.length < 14) { seen.add(k); cols.push(k); }
        return { cols, rows: items.map((it) => { const m = new Map(it.entries || it.fields); return cols.map((k) => m.get(k)); }) };
      }
      return { cols: ["value"], rows: items.map((x) => [x]) };
    }
    if (n.entries && n.entries.length) return { cols: ["key", "value"], rows: n.entries.map(([k, v]) => [{ t: "str", v: String(k) }, v]) };
    return null;
  }
  function tableEl(t, more) {
    return h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
      h("thead", null, h("tr", null, h("th", null, "#"), ...t.cols.map((c) => h("th", null, c)))),
      h("tbody", null, ...t.rows.map((r, i) => h("tr", null, h("td", { class: "faint" }, i),
        ...r.map((v) => h("td", { class: v && (v.t === "int" || v.t === "float" || v.t === "Decimal") ? "num" : "", title: v ? short(v, 300) : "" }, v ? short(v, 48) : "")))),
        more ? h("tr", null, h("td", { colspan: t.cols.length + 1, class: "faint" }, `… ${more} more not captured`)) : null)));
  }

  function tabData(c) {
    const entries = [];
    if (c.id !== 0) {
      c.args.forEach(([k, v]) => entries.push({ kind: "arg", name: k, node: v }));
      if (c.ret && !c.exception) entries.push({ kind: "ret", name: "return", node: c.ret });
      const argNames = new Set(c.args.map((a) => a[0]));
      (c.locals || []).filter(([k]) => !argNames.has(k)).forEach(([k, v]) => entries.push({ kind: "local", name: k, node: v }));
    }
    const varNames = [...new Set((c.vars || []).map((v) => v.name))];
    if (!entries.length && !varNames.length) return h("div", { class: "empty-note" }, "Click a function in the chart.");
    let pick = S.dataPick && S.dataPick.call === c.id ? S.dataPick : null;
    if (!pick) pick = entries.find((e) => e.kind === "ret") || entries[0] || { kind: "var", name: varNames[0] };
    const isPicked = (kind, name) => pick.kind === kind && pick.name === name;
    const choose = (kind, name) => { S.dataPick = { call: c.id, kind, name }; renderTab(); };

    const list = h("ul", { class: "picker" });
    const group = (title, kind, items) => {
      if (!items.length) return;
      list.append(h("li", { class: "grp" }, title));
      for (const e of items) list.append(h("li", { class: isPicked(kind, e.name) ? "active" : "", onclick: () => choose(kind, e.name) }, h("span", null, e.name), h("span", { class: "prev" }, e.node ? short(e.node, 20) : `changed ${e.count}×`)));
    };
    group("Inputs (arguments)", "arg", entries.filter((e) => e.kind === "arg"));
    group("Output (return value)", "ret", entries.filter((e) => e.kind === "ret"));
    group("Variables (locals)", "local", entries.filter((e) => e.kind === "local"));
    group("Step by step (history)", "var", varNames.map((n) => ({ name: n, count: c.vars.filter((v) => v.name === n).length })));

    let main;
    if (pick.kind === "var") {
      const evs = (c.vars || []).filter((v) => v.name === pick.name);
      main = h("div", null,
        h("div", { class: "toolbar" }, h("b", { class: "mono" }, pick.name), h("span", { class: "muted" }, `changed ${evs.length}×, in order`), c.vars_sampled ? h("span", { class: "pill" }, "long loop: some passes skipped (sampled)") : null, c.vars_truncated ? h("span", { class: "pill warn" }, "cut short (MAX_VAR_EVENTS)") : null),
        evs.length ? h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
          h("thead", null, h("tr", null, h("th", null, "step"), h("th", null, "line"), h("th", null, "loop pass"), h("th", null, "value"))),
          h("tbody", null, ...evs.map((ev, i) => h("tr", null,
            h("td", { class: "faint" }, i + 1),
            h("td", null, h("span", { class: "link", onclick: () => showLine(c.id, ev.line) }, ev.line)),
            h("td", { class: "faint" }, ev.hit > 1 ? `#${ev.hit}` : ""),
            h("td", { style: "white-space:normal;max-width:none" }, valueTree(ev.value, 0))))))) : h("div", { class: "empty-note" }, "Not recorded. Add this function to TRACK_VARIABLE_CHANGES."));
    } else {
      const e = entries.find((x) => x.kind === pick.kind && x.name === pick.name) || entries[0];
      const tab = tabularRows(e.node);
      const view = tab ? S.dataView : "tree";
      main = h("div", null,
        h("div", { class: "toolbar" }, h("b", { class: "mono" }, e.name), h("span", { class: "muted" }, typeLabel(e.node)),
          e.node.origin ? originChip(e.node.origin) : null,
          tab ? h("div", { class: "seg" }, ...["tree", "table"].map((m) => h("button", { type: "button", class: view === m ? "on" : "", onclick: () => { S.dataView = m; renderTab(); } }, m === "tree" ? "Tree" : "Table"))) : null),
        view === "table" ? tableEl(tab, e.node.more) : valueTree(e.node, 2));
    }
    return h("div", { class: "cols-2" }, list, main);
  }

  // ---- SQL tab
  function fmtSql(sql) {
    let t = esc(sql);
    t = t.replace(/\s+(FROM|WHERE|INNER JOIN|LEFT OUTER JOIN|LEFT JOIN|GROUP BY|ORDER BY|HAVING|LIMIT|VALUES|SET|RETURNING)\b/g, "\n$1");
    t = t.replace(/\b(SELECT|FROM|WHERE|INNER JOIN|LEFT OUTER JOIN|LEFT JOIN|JOIN|ON|GROUP BY|ORDER BY|HAVING|LIMIT|OFFSET|INSERT INTO|VALUES|UPDATE|SET|DELETE FROM|RETURNING|AND|OR|AS|IN|NOT|NULL|IS|COUNT|SUM|AVG|MIN|MAX|CASE|WHEN|THEN|ELSE|END|DISTINCT|BETWEEN|LIKE|DESC|ASC|FILTER|CAST|COALESCE|EXISTS|UNION|ALL|BEGIN|COMMIT|SAVEPOINT|RELEASE|ROLLBACK)\b/g, '<span class="sk">$1</span>');
    return t.replace(/(%s|\?)/g, '<span class="sp">$1</span>');
  }
  function tabSql(c) {
    const e = S.exec;
    const sub = subtreeIds(c.id);
    if (!S.sqlScope) S.sqlScope = c.queries.length ? "call" : sub.some((i) => S.calls[i].queries.length) ? "subtree" : "all";
    if (c.id === 0 && S.sqlScope !== "all") S.sqlScope = "all";
    let qs;
    if (S.sqlScope === "call") qs = c.queries.map((i) => e.queries[i]);
    else if (S.sqlScope === "subtree") { const ids = new Set(sub); qs = e.queries.filter((q) => ids.has(q.call)); }
    else qs = e.queries;
    const counts = new Map();
    for (const q of e.queries) counts.set(q.sql, (counts.get(q.sql) || 0) + 1);
    const dup = qs.filter((q) => counts.get(q.sql) > 1).length;
    const nplus = [...counts.values()].some((n) => n >= 3);
    const name = c.id === 0 ? "request" : `${c.name}()`;
    const seg = h("div", { class: "seg" }, ...[["call", "This function"], ["subtree", "+ functions it called"], ["all", "Whole recording"]].map(([k, l]) =>
      h("button", { type: "button", class: S.sqlScope === k ? "on" : "", disabled: c.id === 0 && k !== "all" ? true : null, onclick: () => { S.sqlScope = k; renderTab(); } }, l)));
    const wrap = h("div", null, h("div", { class: "toolbar" }, seg,
      h("span", { class: "muted" }, `${qs.length} database ${qs.length === 1 ? "query" : "queries"} · ${fmtMs(sum(qs, (q) => q.duration_ms))}${S.sqlScope !== "all" ? ` · in ${name}` : ""}`),
      dup ? h("span", { class: "pill warn", title: "The same query ran more than once" }, `${dup} repeated`) : null,
      nplus ? h("span", { class: "pill warn", title: "The same query ran 3+ times. Usually this means a query inside a loop. Fix it with select_related / prefetch_related." }, "query in a loop (N+1)") : null));
    if (!qs.length) { wrap.append(h("div", { class: "empty-note" }, "No database queries here.")); return wrap; }
    for (const q of qs.slice(0, 300)) {
      const n = counts.get(q.sql);
      const rows = q.rows_fetched || (q.rowcount ?? 0);
      const params = q.params && q.params.items ? q.params.items.map((p) => short(p, 30)) : [];
      wrap.append(h("div", { class: `q${n > 1 ? " dup" : ""}` },
        h("div", { class: "q-h" },
          h("span", { class: "idx" }, `#${q.idx + 1}`),
          h("span", { style: q.duration_ms > 50 ? "color:var(--warn)" : "" }, fmtMs(q.duration_ms)),
          h("span", null, `${rows} row${rows === 1 ? "" : "s"}`),
          callLink(q.call, q.call === 0 ? "(request)" : `${S.calls[q.call].name}()`),
          q.line ? h("span", null, "line ", h("span", { class: "link", onclick: () => showLine(q.call, q.line) }, q.line)) : null,
          n > 1 ? h("span", { class: "pill warn" }, `same query ×${n}`) : null,
          q.error ? h("span", { class: "pill err" }, q.error) : null,
          h("span", { class: "faint" }, q.alias || "")),
        h("pre", { class: "q-sql", html: fmtSql(q.sql) }),
        params.length ? h("div", { class: "q-h" }, h("span", { class: "faint" }, "values (params)"), h("code", null, `[${params.join(", ")}]`)) : null,
        q.columns && q.rows.length ? h("details", qs.length <= 3 ? { open: true } : null,
          h("summary", null, `Rows returned (${q.rows.length}${q.rows_fetched > q.rows.length ? ` of ${q.rows_fetched}` : ""})`),
          h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
            h("thead", null, h("tr", null, ...q.columns.map((col) => h("th", null, col)))),
            h("tbody", null, ...q.rows.map((r) => h("tr", null, ...r.map((v) => h("td", { class: typeof v === "number" ? "num" : "", title: String(v) }, v === null ? "NULL" : String(v))))))))) : null));
    }
    return wrap;
  }

  // ---- timeline tab
  function tabTimeline() {
    const e = S.exec;
    const total = e.duration_ms || 1;
    const wrap = h("div", { class: "tl" });
    let n = 0;
    const LIMIT = 2500;
    (function walk(id) {
      if (n++ > LIMIT) return;
      const c = S.calls[id];
      if (id !== 0) {
        const left = (c.start_ms / total) * 100;
        const width = Math.max(0.2, ((c.duration_ms || 0) / total) * 100);
        const track = h("div", { class: "tl-track" }, h("div", { class: `tl-bar${c.exception ? " err" : ""}`, style: `left:${left}%;width:${width}%` }));
        for (const qi of c.queries) track.append(h("div", { class: "tl-q", style: `left:${(e.queries[qi].start_ms / total) * 100}%`, title: trunc(e.queries[qi].sql, 200) }));
        wrap.append(h("div", { class: `tl-row${id === S.selected ? " selected" : ""}`, onclick: () => select(id) },
          h("div", { class: "tl-name", style: `padding-left:${(c.depth - 1) * 14}px`, title: c.qualname }, h("span", { class: "faint" }, c.children.length ? "▾ " : "  "), c.name, c.exception ? h("span", { style: "color:var(--err)" }, " ⚠") : null),
          track, h("div", { class: "tl-dur" }, fmtMs(c.duration_ms)), h("div", { class: "tl-sql" }, c.queries.length ? `${c.queries.length} SQL` : "")));
      }
      for (const k of c.children) walk(k);
    })(0);
    if (n > LIMIT) wrap.append(h("div", { class: "empty-note" }, `Showing the first ${LIMIT} function calls.`));
    return wrap;
  }

  // ---- events tab
  async function openTaskRun(taskId, btn) {
    const found = (await api(`api/executions?ref=${encodeURIComponent(taskId)}`)).executions;
    if (found.length) openExec(found[0].id);
    else { btn.textContent = "not run yet (start a Celery worker)"; btn.classList.remove("link"); }
  }
  function tabEvents() {
    const e = S.exec;
    if (!e.events.length) return h("div", { class: "empty-note" }, "Nothing saved, deleted or queued.");
    const pillCls = { "model.delete": "err", "model.create": "ok", "model.update": "warn", "task.sent": "flow", "task.eager": "flow", "task.retry": "warn" };
    return h("div", null, ...e.events.map((ev) => {
      const where = [" in ", callLink(ev.call), ev.line ? h("span", { class: "faint" }, " line ", h("span", { class: "link", onclick: () => showLine(ev.call, ev.line) }, ev.line)) : null];
      let body;
      if (ev.type.startsWith("model.")) {
        body = h("div", null,
          h("div", null, h("b", { class: "mono" }, `${ev.data.model}#${short(ev.data.pk)}`), ...where,
            ev.data.query != null ? h("span", { class: "faint" }, ` · query #${ev.data.query + 1}`) : null),
          valueTree(ev.data.instance, 0, "record"));
      } else if (ev.type === "task.sent") {
        const btn = h("span", { class: "link" }, "open the task's recording →");
        btn.addEventListener("click", () => openTaskRun(ev.data.task_id, btn));
        body = h("div", null,
          h("div", null, h("b", { class: "mono" }, ev.data.task), ...where, " · ", btn),
          h("div", { class: "faint mono" }, `id ${ev.data.task_id}`),
          h("div", { class: "mono", style: "color:var(--muted)" }, `inputs: ${ev.data.args ? ev.data.args.v : ""} ${ev.data.kwargs ? ev.data.kwargs.v : ""}`));
      } else {
        body = h("div", null, h("b", { class: "mono" }, ev.data.task || ""), ...where,
          ev.data.reason ? h("div", { class: "faint" }, ev.data.reason.v) : null);
      }
      return h("div", { class: "ev" }, h("span", { class: "faint mono" }, `+${fmtMs(ev.t_ms)}`),
        h("span", null, h("span", { class: `pill ${pillCls[ev.type] || ""}` }, ({ "model.create": "created", "model.update": "updated", "model.delete": "deleted", "task.sent": "queued task", "task.eager": "ran task now", "task.retry": "retry" }[ev.type] || ev.type))), body);
    }));
  }

  // ---- request tab
  function taskInfo(t) {
    return h("div", { class: "section" }, h("dl", { class: "kv" },
      h("dt", null, "Task"), h("dd", { class: "mono" }, t.name),
      h("dt", null, "Task ID"), h("dd", { class: "mono" }, t.id),
      h("dt", null, "State"), h("dd", null, h("span", { class: `pill ${stateCls(t.state)}` }, t.state || "—")),
      h("dt", null, "Retries"), h("dd", null, String(t.retries || 0)),
      t.queue ? [h("dt", null, "Queue"), h("dd", null, t.queue)] : null,
      h("dt", null, "Queued by"), h("dd", null, t.parent ? h("span", { class: "link", onclick: () => openExec(t.parent.execution, t.parent.call) }, t.parent.label || t.parent.execution) : h("span", { class: "faint" }, "unknown (not queued from a recorded request)"))),
      h("h3", { class: "gap-top" }, "Inputs (arguments)"), valueTree(t.args, 1, "args"), valueTree(t.kwargs, 1, "kwargs"),
      t.result ? [h("h3", { class: "gap-top" }, "Output (result)"), valueTree(t.result, 1)] : null);
  }

  function tabRequest() {
    const e = S.exec;
    const req = e.meta.request || {};
    const resp = e.meta.response || {};
    const ex = e.exception;
    return h("div", { class: "cols" },
      h("div", null, h("h3", null, { request: "Request (HTTP)", task: "Task (Celery)", command: "Command (manage.py)" }[e.kind] || "Recording"),
        e.meta.task ? taskInfo(e.meta.task) : null,
        e.meta.command ? h("dl", { class: "kv" }, h("dt", null, "Command"), h("dd", { class: "mono" }, `${e.meta.command.name} ${e.meta.command.args.join(" ")}`)) : null,
        h("dl", { class: "kv" },
          req.method ? [h("dt", null, "Method"), h("dd", null, req.method)] : null,
          req.path ? [h("dt", null, "Path"), h("dd", { class: "mono" }, req.path)] : null,
          req.view ? [h("dt", null, "View"), h("dd", { class: "mono" }, req.view)] : null,
          req.url_name ? [h("dt", null, "URL name"), h("dd", { class: "mono" }, req.url_name)] : null,
          req.remote_addr ? [h("dt", null, "Client"), h("dd", null, req.remote_addr)] : null,
          req.method ? [h("dt", null, "Server"), h("dd", null, req.asgi ? "async (ASGI)" : "regular (WSGI)")] : null,
          h("dt", null, "Recorded with"), h("dd", null, e.backend ? `${e.backend === "monitoring" ? "sys.monitoring" : "sys.settrace"}` : "functions not recorded"),
          h("dt", null, "Recording ID"), h("dd", { class: "mono" }, e.id)),
        resp.status ? [h("h3", { class: "gap-top" }, "Reply (response)"), h("dl", { class: "kv" },
          h("dt", null, "Status"), h("dd", null, resp.status),
          h("dt", null, "Content type"), h("dd", null, resp.content_type || "—"),
          h("dt", null, "Size"), h("dd", null, resp.length != null ? `${resp.length} bytes` : "streaming"))] : null),
      h("div", null,
        req.query ? [h("h3", null, "URL values (query params)"), valueTree(req.query, 1)] : null,
        req.post ? [h("h3", { class: "gap-top" }, "Form data (POST)"), valueTree(req.post, 1)] : null,
        req.headers ? [h("h3", { class: "gap-top" }, "Headers"), valueTree(req.headers, 0)] : null),
      h("div", null, h("h3", null, "Error (exception)"),
        ex ? h("div", null, h("div", { class: "box-err" }, h("div", { class: "et" }, `${ex.module}.${ex.type}`), h("div", null, ex.message)),
          ...ex.traceback.map((f) => {
            const call = f.user ? S.calls.find((c) => c.file === f.file && c.name === f.name && c.exception) : null;
            return h("div", { class: `tb-frame${f.user ? " user" : ""}` },
              h("div", null, call ? callLink(call.id, `${f.name}()`, f.line) : h("span", null, f.name), h("span", { class: "faint" }, ` ${f.file}:${f.line}`)),
              f.code ? h("div", { class: "c" }, f.code) : null);
          })) : h("div", { class: "empty-note" }, "No error.")));
  }

  // ------------------------------------------------------------------ interactions
  function initGraphInteractions() {
    const g = $("#graph");
    let pan = null;
    g.addEventListener("mousedown", (e) => {
      if (e.button !== 0 && e.button !== 1) return;
      if (e.button === 0 && e.target.closest(".card")) return;
      pan = { x: e.clientX, y: e.clientY, px: S.panX, py: S.panY };
      g.classList.add("panning");
      e.preventDefault();
    });
    window.addEventListener("mousemove", (e) => {
      if (!pan) return;
      S.panX = pan.px + e.clientX - pan.x;
      S.panY = pan.py + e.clientY - pan.y;
      applyTransform();
    });
    window.addEventListener("mouseup", () => { pan = null; g.classList.remove("panning"); });
    g.addEventListener("wheel", (e) => {
      const r = g.getBoundingClientRect();
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        zoomAt(Math.exp(-e.deltaY * 0.0022), e.clientX - r.left, e.clientY - r.top);
        return;
      }
      const body = e.target.closest(".code-body, .stepper");
      if (body) {
        const canY = e.deltaY > 0 ? body.scrollTop + body.clientHeight < body.scrollHeight - 1 : body.scrollTop > 0;
        const canX = e.deltaX > 0 ? body.scrollLeft + body.clientWidth < body.scrollWidth - 1 : body.scrollLeft > 0;
        if ((e.deltaY && canY) || (e.deltaX && canX)) return; // let the code scroll natively
      }
      e.preventDefault();
      S.panX -= e.shiftKey ? e.deltaY : e.deltaX;
      S.panY -= e.shiftKey ? 0 : e.deltaY;
      applyTransform();
    }, { passive: false });
    $("#cards").addEventListener("click", onChip, true);

    $("#graph-toolbar").addEventListener("click", (e) => {
      const b = e.target.closest("[data-act]");
      if (!b || !S.exec) return;
      const r = g.getBoundingClientRect();
      const act = b.dataset.act;
      if (act === "fit") fit();
      else if (act === "zoom-in") zoomAt(1.2, r.width / 2, r.height / 2);
      else if (act === "zoom-out") zoomAt(1 / 1.2, r.width / 2, r.height / 2);
      else if (act === "code-all") { for (const v of S.order) if (v.call.id && S.exec.sources[v.call.key]) S.codeOpen.add(v.call.id); renderGraph(); }
      else if (act === "code-none") { S.codeOpen.clear(); renderGraph(); }
    });
    $("#show-flows").addEventListener("change", (e) => { S.showFlows = e.target.checked; refreshSelection(); });

    document.addEventListener("keydown", (e) => {
      if (!S.exec || (e.target instanceof Element && e.target.closest("input, textarea, select")) || e.metaKey || e.ctrlKey || e.altKey) return;
      const v = S.vnodes.get(S.cardOf.get(S.selected));
      if (!v) return;
      const parentV = v.call.parent != null ? S.vnodes.get(cardKeyFor(v.call.parent)) : null;
      const sibs = parentV ? parentV.children : [v];
      const i = sibs.indexOf(v);
      let target = null;
      if (e.key === "ArrowRight" && v.children.length) target = v.children[0];
      else if (e.key === "ArrowLeft" && parentV) target = parentV;
      else if (e.key === "ArrowDown" && i < sibs.length - 1) target = sibs[i + 1];
      else if (e.key === "ArrowUp" && i > 0) target = sibs[i - 1];
      else if (e.key === "c" || e.key === "Enter") { if (S.selected) toggleCode(S.selected); e.preventDefault(); return; }
      else if (e.key === "f") { fit(); return; }
      else if ((e.key === "[" || e.key === "]") && v.group) {
        const m = v.group.members, k = m.indexOf(S.selected) + (e.key === "]" ? 1 : -1);
        if (k >= 0 && k < m.length) select(m[k]);
        return;
      } else if (e.key === "Escape") target = S.vnodes.get("c0");
      if (target) { e.preventDefault(); select(target.call.id); }
    });

    const sp = $("#splitter");
    const saved = localStorage.getItem("fe.bottom");
    if (saved) document.documentElement.style.setProperty("--bottom-h", saved);
    sp.addEventListener("mousedown", (e) => {
      e.preventDefault();
      sp.classList.add("drag");
      const move = (ev) => {
        const hgt = Math.max(90, Math.min(window.innerHeight - 220, window.innerHeight - ev.clientY - 3));
        document.documentElement.style.setProperty("--bottom-h", `${hgt}px`);
      };
      const up = () => {
        sp.classList.remove("drag");
        localStorage.setItem("fe.bottom", getComputedStyle(document.documentElement).getPropertyValue("--bottom-h"));
        window.removeEventListener("mousemove", move);
        window.removeEventListener("mouseup", up);
      };
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", up);
    });
  }

  function init() {
    initGraphInteractions();
    for (const b of document.querySelectorAll("#tabs button")) b.addEventListener("click", () => setTab(b.dataset.tab));
    let t;
    $("#filter").addEventListener("input", () => { clearTimeout(t); t = setTimeout(loadList, 200); });
    $("#errors-only").addEventListener("change", loadList);
    const kindSel = $("#kind-filter");
    kindSel.value = S.kind;
    kindSel.addEventListener("change", () => { S.kind = kindSel.value; localStorage.setItem("fe.kind", S.kind); loadList(); });
    $("#theme-btn").addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      localStorage.setItem("fe.theme", next);
    });
    const clearBtn = $("#clear-btn");
    let armed = null;
    clearBtn.addEventListener("click", async () => {
      if (!armed) {
        clearBtn.textContent = "Click again to clear";
        armed = setTimeout(() => { armed = null; clearBtn.textContent = "Clear history"; }, 3000);
        return;
      }
      clearTimeout(armed);
      armed = null;
      clearBtn.textContent = "Clear history";
      await api("api/clear", { method: "POST" });
      S.exec = null;
      $("#cards").textContent = "";
      $("#edge-calls").textContent = "";
      $("#edge-flows").textContent = "";
      $("#empty").style.display = "";
      renderHeader();
      renderTab();
      history.replaceState(null, "", location.pathname);
      loadList();
    });
    setInterval(() => { if ($("#live").checked && !document.hidden) loadList(); }, 2000);
    renderTab();
    const m = location.hash.match(/^#\/([0-9a-f]+)(?:\/(\d+))?/);
    if (m) openExec(m[1], m[2] != null ? +m[2] : undefined);
    loadList();
  }

  init();
})();
