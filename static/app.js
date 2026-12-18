"use strict";
const $ = (s, r = document) => r.querySelector(s);
const LBL = {open: "Open", in_progress: "In progress", resolved: "Resolved", closed: "Closed"};
let me = null, meta = {categories: [], priorities: [], statuses: []};

function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value") e.value = v;
    else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(k));
  return e;
}
async function api(path, opts = {}) {
  const r = await fetch("/api" + path, {credentials: "same-origin", ...opts});
  let d = {}; try { d = await r.json(); } catch {}
  if (r.status === 401 && me) { me = null; render(); }
  if (!r.ok) throw new Error(d.error || r.statusText);
  return d;
}
const post = (p, b) => api(p, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(b)});
const fmt = s => new Date(s).toLocaleString([], {dateStyle: "medium", timeStyle: "short"});
const badge = s => h("span", {class: "badge s-" + s}, LBL[s] || s);
const pri = p => h("span", {class: "pri p-" + p}, p);
function toast(m) { const t = $("#toast"); t.textContent = m; t.hidden = false; setTimeout(() => t.hidden = true, 2500); }
function zoom(src) { const lb = $("#lightbox"); $("img", lb).src = src; lb.hidden = false; }
$("#lightbox").onclick = () => $("#lightbox").hidden = true;
document.addEventListener("keydown", e => { if (e.key === "Escape") $("#lightbox").hidden = true; });

function header() {
  const t = $("#top"); t.replaceChildren();
  const bar = h("div", {class: "bar"}, h("a", {class: "logo", href: "#/"}, h("b", {}, "SAMI"), "IT Helpdesk"), h("span", {class: "sp"}));
  if (me) bar.append(
    h("span", {class: "who"}, me.name + (me.role === "admin" ? " (admin)" : "")),
    h("a", {class: "btn sm", href: "#/new"}, "+ New ticket"),
    h("button", {class: "btn sm ghost", onclick: async () => { await post("/logout", {}); me = null; location.hash = "#/"; render(); }}, "Log out"));
  t.append(bar);
}

// ---------- auth ----------
function viewAuth() {
  let mode = "login";
  const box = h("div", {class: "card auth"});
  const draw = () => {
    const err = h("div", {class: "err", hidden: true});
    const f = h("form", {onsubmit: async e => {
      e.preventDefault();
      const b = Object.fromEntries(new FormData(f));
      try { await post(mode === "login" ? "/login" : "/register", b); await boot(); }
      catch (x) { err.textContent = x.message; err.hidden = false; }
    }},
      mode === "register" && [h("label", {}, "Full name"), h("input", {name: "name", required: true, autocomplete: "name"})],
      h("label", {}, "Email"), h("input", {name: "email", type: "email", required: true, autocomplete: "email"}),
      h("label", {}, "Password"), h("input", {name: "password", type: "password", required: true, minlength: 6, autocomplete: mode === "login" ? "current-password" : "new-password"}),
      err, h("p", {}, h("button", {class: "btn", style: "width:100%"}, mode === "login" ? "Log in" : "Create account")));
    box.replaceChildren(
      h("div", {class: "tabs"},
        h("button", {class: "btn sm " + (mode === "login" ? "" : "ghost"), onclick: () => { mode = "login"; draw(); }}, "Log in"),
        h("button", {class: "btn sm " + (mode === "register" ? "" : "ghost"), onclick: () => { mode = "register"; draw(); }}, "Register")), f);
  };
  draw(); return box;
}

// ---------- list ----------
function viewList() {
  const root = h("div"), listBox = h("div", {class: "card list"}), chips = h("div", {class: "chips"});
  let status = me.role === "admin" ? "active" : "", q = "", timer;
  const search = h("input", {placeholder: "Search title, description, #id" + (me.role === "admin" ? ", user" : ""), oninput: e => { q = e.target.value; clearTimeout(timer); timer = setTimeout(load, 250); }});
  async function load() {
    const d = await api(`/tickets?status=${status}&q=${encodeURIComponent(q)}`);
    const c = d.counts, tot = Object.values(c).reduce((a, b) => a + b, 0);
    const mk = (key, label, n) => h("button", {class: "chip" + (status === key ? " on" : ""), onclick: () => { status = key; load(); }}, `${label} ${n}`);
    chips.replaceChildren(mk("active", "Active", (c.open || 0) + (c.in_progress || 0)), mk("open", "Open", c.open || 0),
      mk("in_progress", "In progress", c.in_progress || 0), mk("resolved", "Resolved", c.resolved || 0), mk("closed", "Closed", c.closed || 0), mk("", "All", tot));
    listBox.replaceChildren(...(d.tickets.length ? d.tickets.map(t =>
      h("a", {class: "t-item", href: "#/t/" + t.id},
        h("span", {class: "t-id"}, "#" + t.id),
        h("div", {class: "t-main"}, h("div", {class: "t-title"}, t.title),
          h("div", {class: "t-meta"}, `${t.author} · ${t.category} · ${fmt(t.updated)}` + (t.images ? ` · 📎 ${t.images}` : "") + (t.comments ? ` · 💬 ${t.comments}` : ""))),
        pri(t.priority), badge(t.status))) : [h("div", {class: "empty"}, "No tickets here.")]));
  }
  root.append(h("h1", {}, me.role === "admin" ? "All tickets" : "My tickets"), chips, h("div", {class: "toolbar"}, search), listBox);
  load(); return root;
}

// ---------- new ticket ----------
function viewNew() {
  let files = [];
  const thumbs = h("div", {class: "thumbs"}), err = h("div", {class: "err", hidden: true});
  const fileInput = h("input", {type: "file", accept: "image/*", multiple: true, hidden: true, onchange: e => { add([...e.target.files]); e.target.value = ""; }});
  function add(list) {
    for (const f of list) if (f.type.startsWith("image/") && files.length < 8) files.push(f);
    thumbs.replaceChildren(...files.map((f, i) => {
      const url = URL.createObjectURL(f);
      return h("div", {class: "thumb"}, h("img", {src: url, onclick: () => zoom(url)}),
        h("button", {type: "button", class: "x", onclick: () => { files.splice(i, 1); add([]); }}, "×"));
    }));
  }
  const drop = h("div", {class: "drop", onclick: () => fileInput.click()},
    h("div", {}, "📷 Drag screenshots here, click to browse, or press ", h("b", {}, "Ctrl+V"), " to paste"));
  ["dragover", "dragenter"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", e => add([...e.dataTransfer.files]));
  window._paste = e => {
    const cd = e.clipboardData; if (!cd) return;
    let imgs = [...cd.items].filter(i => i.kind === "file" && i.type.startsWith("image/")).map(i => i.getAsFile()).filter(Boolean);
    if (!imgs.length) imgs = [...cd.files].filter(f => f.type.startsWith("image/"));
    if (!imgs.length) return;           // plain text paste works normally
    e.preventDefault(); add(imgs); toast(`${imgs.length} screenshot${imgs.length > 1 ? "s" : ""} pasted`);
  };
  document.addEventListener("paste", window._paste, true);   // capture: works anywhere on the page, even inside inputs

  const f = h("form", {onsubmit: async e => {
    e.preventDefault(); err.hidden = true;
    const btn = $("button.btn", f); btn.disabled = true; btn.textContent = "Submitting…";
    const fd = new FormData(f); files.forEach((x, i) => fd.append("images", x, x.name || `screenshot-${i + 1}.png`));
    try { const r = await api("/tickets", {method: "POST", body: fd}); location.hash = "#/t/" + r.id; }
    catch (x) { err.textContent = x.message; err.hidden = false; btn.disabled = false; btn.textContent = "Submit ticket"; }
  }},
    h("label", {}, "What's the problem?"), h("input", {name: "title", required: true, maxlength: 200, placeholder: "Short summary, e.g. Outlook keeps crashing on startup"}),
    h("div", {class: "row"},
      h("div", {}, h("label", {}, "Category"), h("select", {name: "category"}, meta.categories.map(c => h("option", {}, c)))),
      h("div", {}, h("label", {}, "Priority"), h("select", {name: "priority"}, meta.priorities.map(p => h("option", {value: p, selected: p === "medium"}, p[0].toUpperCase() + p.slice(1)))))),
    h("label", {}, "Details"), h("textarea", {name: "description", required: true, placeholder: "What happened? What were you doing? Any error message?"}),
    h("label", {}, "Screenshots"), drop, fileInput, thumbs, err,
    h("p", {}, h("button", {class: "btn"}, "Submit ticket")));
  return h("div", {}, h("a", {class: "back", href: "#/"}, "← Back"), h("h1", {}, "New ticket"), h("div", {class: "card"}, f));
}

// ---------- detail ----------
function viewDetail(id) {
  const root = h("div", {}, h("div", {class: "empty"}, "Loading…"));
  async function load() {
    let d; try { d = await api("/tickets/" + id); } catch (x) { root.replaceChildren(h("div", {class: "card err"}, x.message)); return; }
    const t = d.ticket, admin = me.role === "admin";
    const act = async (path, body) => { try { await post(`/tickets/${id}/${path}`, body); await load(); } catch (x) { toast(x.message); } };
    const ctrl = admin
      ? h("div", {class: "ctrl"},
          h("select", {onchange: e => act("priority", {priority: e.target.value})}, meta.priorities.map(p => h("option", {value: p, selected: p === t.priority}, p))),
          h("select", {onchange: e => act("status", {status: e.target.value})}, meta.statuses.map(s => h("option", {value: s, selected: s === t.status}, LBL[s]))),
          h("button", {class: "btn sm ghost", style: "color:var(--urgent)", onclick: async () => {
            if (!confirm(`Delete ticket #${t.id} and its screenshots? This cannot be undone.`)) return;
            try { await api("/tickets/" + id, {method: "DELETE"}); toast("Ticket deleted"); location.hash = "#/"; }
            catch (x) { toast(x.message); }
          }}, "Delete"))
      : h("div", {class: "ctrl"}, t.status === "closed"
          ? h("button", {class: "btn sm ghost", onclick: () => act("status", {status: "open"})}, "Reopen")
          : h("button", {class: "btn sm ghost", onclick: () => act("status", {status: "closed"})}, "Close ticket"));
    const ta = h("textarea", {placeholder: "Write a reply…", style: "min-height:80px"});
    root.replaceChildren(
      h("a", {class: "back", href: "#/"}, "← Back"),
      h("div", {class: "card"},
        h("div", {class: "head"},
          h("div", {}, h("h1", {style: "margin-bottom:4px"}, `#${t.id} ${t.title}`),
            h("div", {class: "t-meta"}, `${t.author} (${t.author_email}) · ${t.category} · opened ${fmt(t.created)}`)),
          h("div", {style: "text-align:right"}, badge(t.status), " ", pri(t.priority), h("div", {style: "margin-top:8px"}, ctrl))),
        h("hr", {style: "border:0;border-top:1px solid var(--line);margin:16px 0"}),
        h("div", {class: "desc"}, t.description),
        d.attachments.length ? h("div", {class: "thumbs"}, d.attachments.map(a => {
          const src = "/files/" + a.stored;
          return h("div", {class: "thumb"}, h("img", {src, alt: a.orig, title: a.orig, onclick: () => zoom(src)}));
        })) : null),
      h("div", {class: "card"}, h("h2", {}, `Conversation (${d.comments.length})`),
        d.comments.length ? d.comments.map(c => h("div", {class: "comment"},
          h("div", {class: "h"}, h("b", {}, c.name), c.role === "admin" && h("span", {class: "tag"}, "IT"), " · " + fmt(c.created)),
          h("div", {class: "desc"}, c.body))) : h("div", {class: "t-meta"}, "No replies yet."),
        h("div", {style: "margin-top:14px"}, ta, h("p", {}, h("button", {class: "btn sm", onclick: async () => {
          if (!ta.value.trim()) return;
          await act("comments", {body: ta.value});
        }}, "Reply")))));
  }
  load(); return root;
}

// ---------- router ----------
function render() {
  header();
  if (window._paste) { document.removeEventListener("paste", window._paste, true); window._paste = null; }
  const app = $("#app"); app.replaceChildren();
  if (!me) return app.append(viewAuth());
  const hash = location.hash || "#/";
  let m;
  if (hash === "#/new") app.append(viewNew());
  else if ((m = hash.match(/^#\/t\/(\d+)$/))) app.append(viewDetail(m[1]));
  else app.append(viewList());
}
async function boot() { const d = await api("/me"); me = d.user; meta = d; render(); }
window.addEventListener("hashchange", render);
boot();