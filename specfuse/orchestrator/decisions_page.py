# Copyright 2026 Specfuse Contributors
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""The decision log page: one self-contained HTML file, committed next to the log (#164, #210).

Adapted from the INIT-2026-0036 pilot's renderer. The data is embedded, so the page opens
offline; nothing is fetched. Default order puts the decisions no human saw first, least
confident first, because the human took the agent's recommendation in almost every case they
answered themselves. "Ask about this" copies a request for the PM session, or opens a
prefilled `decision-review` issue in the orchestration repo when its GitHub slug is known.
A decision's `amends` shows as a badge and an "Amends" row (#208). The output depends only on
its arguments, so `specfuse pm decisions render --check` can compare it byte for byte.
"""
from __future__ import annotations

import html
import json
import re

_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Decisions · __INIT__ · __TITLE__</title>
<style>
:root { --bg:#f7f7f5; --card:#fff; --fg:#1d1d1b; --muted:#5f5f5a; --dim:#8a8a84; --line:#e3e3de; --accent:#2f5bd3;
  --high:#1f7a4d; --high-bg:#e3f3ea; --med:#8a5a00; --med-bg:#fbf0d9; --low:#b3261e; --low-bg:#fbe4e2; --you:#5f5f5a; --you-bg:#ececE8; --chosen:#eef3ff; }
@media (prefers-color-scheme: dark) { :root { --bg:#17181a; --card:#1f2023; --fg:#ececea; --muted:#b0b0aa; --dim:#85857f; --line:#303236; --accent:#7ea2ff;
  --high:#6fd39f; --high-bg:#1c3328; --med:#f0c264; --med-bg:#3a2f17; --low:#ff8a80; --low-bg:#3d1f1d; --you:#b0b0aa; --you-bg:#2a2b2e; --chosen:#1f2840; } }
* { box-sizing:border-box } body { margin:0; font:14px/1.5 -apple-system,BlinkMacSystemFont,"Inter","Segoe UI",sans-serif; background:var(--bg); color:var(--fg) }
header { position:sticky; top:0; z-index:2; background:var(--bg); border-bottom:1px solid var(--line); padding:14px 24px 10px }
h1 { margin:0; font-size:18px } h1 .id { font-family:ui-monospace,Menlo,monospace; color:var(--accent); margin-right:8px }
.sum { color:var(--muted); font-size:12.5px; margin:4px 0 10px }
.warn { background:var(--low-bg); color:var(--low); border-radius:6px; padding:6px 10px; font-size:12.5px; margin:0 0 8px }
.bar { display:flex; flex-wrap:wrap; gap:6px; align-items:center }
.chip { border:1px solid var(--line); background:var(--card); color:var(--fg); border-radius:999px; padding:2px 10px; font-size:12px; cursor:pointer; user-select:none }
.chip.on { border-color:var(--accent); background:var(--accent); color:#fff }
.sep { width:1px; height:18px; background:var(--line); margin:0 4px }
input[type=search], select { border:1px solid var(--line); background:var(--card); color:var(--fg); border-radius:6px; padding:4px 8px; font-size:12.5px }
input[type=search] { min-width:220px }
main { max-width:1040px; margin:0 auto; padding:16px 24px 60px }
.d { background:var(--card); border:1px solid var(--line); border-radius:10px; margin:0 0 10px }
.d.low { border-left:4px solid var(--low) } .d.medium { border-left:4px solid var(--med) } .d.high { border-left:4px solid var(--high) } .d.you { border-left:4px solid var(--line) }
.d.superseded { opacity:.6 }
.dh { display:flex; gap:10px; align-items:baseline; padding:10px 14px; cursor:pointer }
.dh .id { font-family:ui-monospace,Menlo,monospace; color:var(--dim); font-size:12px; flex:none }
.dh .t { flex:1; font-weight:600 } .dh .meta { color:var(--dim); font-size:12px; flex:none; white-space:nowrap }
.badge { font-size:11px; border-radius:4px; padding:1px 6px; font-weight:600; flex:none }
.b-high { color:var(--high); background:var(--high-bg) } .b-medium { color:var(--med); background:var(--med-bg) } .b-low { color:var(--low); background:var(--low-bg) }
.b-you { color:var(--you); background:var(--you-bg) } .b-st { color:var(--accent); background:var(--chosen) } .b-rev { color:var(--med); background:var(--med-bg) }
.db { padding:0 14px 12px 14px; display:none } .d.open .db { display:block }
.q { margin:0 0 8px } .lbl { font-size:11px; text-transform:uppercase; letter-spacing:.04em; color:var(--dim); margin:10px 0 4px }
.opt { border:1px solid var(--line); border-radius:8px; padding:6px 10px; margin:4px 0 }
.opt.chosen { background:var(--chosen); border-color:var(--accent) }
.opt .k { font-weight:700; margin-right:6px } .tag { font-size:11px; color:var(--accent); margin-left:6px; font-weight:600 } .tag.recon { color:var(--med) }
.opt ul { margin:2px 0 0 18px; padding:0; font-size:13px } .pro::marker { content:"+ "; color:var(--high) } .con::marker { content:"− "; color:var(--low) }
.na { color:var(--dim); font-size:12.5px; font-style:italic }
.kv { display:grid; grid-template-columns:120px 1fr; gap:2px 10px; font-size:13px } .kv div:nth-child(odd) { color:var(--dim) }
a { color:var(--accent); text-decoration:none } a:hover { text-decoration:underline }
.rev { border-left:3px solid var(--accent); padding:4px 10px; margin:6px 0; font-size:13px }
.ask { margin-top:10px; padding-top:10px; border-top:1px dashed var(--line) }
button { border:1px solid var(--line); background:var(--card); color:var(--fg); border-radius:6px; padding:4px 10px; font-size:12.5px; cursor:pointer }
button.p { background:var(--accent); border-color:var(--accent); color:#fff }
textarea { width:100%; min-height:70px; border:1px solid var(--line); background:var(--bg); color:var(--fg); border-radius:6px; padding:6px 8px; font:inherit; margin:6px 0 }
.form { display:none } .form.on { display:block } .note { font-size:12px; color:var(--muted); margin-left:8px }
.pending { color:var(--accent); font-size:11.5px; font-weight:600 }
.empty { color:var(--muted); padding:30px; text-align:center }
</style>
</head>
<body>
<header>
  <h1><span class="id">__INIT__</span>__TITLE__</h1>
  <div class="sum" id="sum"></div>
  <div id="warn"></div>
  <div class="bar" id="bar"></div>
</header>
<main id="list"></main>
<script id="data" type="application/json">__DATA__</script>
<script>
const LOG = JSON.parse(document.getElementById("data").textContent);
const REVIEW_REPO = LOG.review_repo;
const OWNER = REVIEW_REPO ? REVIEW_REPO.split("/")[0] : null;
const WHO = { human:"You", pm:"PM agent", "component-agent":"Component agent", "qa-agent":"QA agent", "specs-agent":"Specs agent" };
const BASIS = { "human-answer":"you answered", "standing-authorization":"recommendation taken under your standing go", "agent-own-call":"agent's own call" };
const CONF = { low:0, medium:1, high:2 };
const KEY = "specfuse.decisions." + LOG.initiative;
let local; try { local = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch { local = {}; }
local.asked = local.asked || {}; local.open = local.open || {};
const save = () => { try { localStorage.setItem(KEY, JSON.stringify(local)); } catch {} };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[c]));
const md = (s) => esc(s).replace(/`([^`]+)`/g, "<code>$1</code>");
const human = (d) => d.basis === "human-answer";
const conf = (d) => human(d) ? "you" : (d.confidence || "medium");
function refUrl(r) {
  let m = r.match(/^([\w.-]+)\/([\w.-]+)#(\d+)$/); if (m) return `https://github.com/${m[1]}/${m[2]}/issues/${m[3]}`;
  m = r.match(/^([\w.-]+)#(\d+)$/); if (m && OWNER) return `https://github.com/${OWNER}/${m[1]}/issues/${m[2]}`;
  if (/^https?:\/\//.test(r)) return r;
  return null;
}
const ref = (r) => { const u = refUrl(r); return u ? `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(r)}</a>` : `<code>${esc(r)}</code>`; };
const feat = (scope) => (scope.match(/^F\d+/) || ["initiative"])[0];
const F = { conf:new Set(), who:new Set(), scope:"", status:"live", q:"", sort:"agent" };
const scopes = [...new Set(LOG.decisions.flatMap((d) => [feat(d.scope), ...(d.amends || [])]))].sort();
const live = () => LOG.decisions.filter((d) => d.status !== "superseded");

function bar() {
  const b = document.getElementById("bar");
  const c = (grp, val, label) => `<span class="chip${F[grp].has(val) ? " on" : ""}" data-g="${grp}" data-v="${val}">${label}</span>`;
  const nc = (v) => live().filter((d) => conf(d) === v).length, nw = (v) => live().filter((d) => d.decided_by === v).length;
  b.innerHTML = [
    ...["low", "medium", "high"].map((v) => c("conf", v, `${v} · ${nc(v)}`)), c("conf", "you", `you decided · ${nc("you")}`),
    `<span class="sep"></span>`,
    ...Object.keys(WHO).filter((w) => nw(w)).map((w) => c("who", w, `${WHO[w]} · ${nw(w)}`)),
    `<span class="sep"></span>`,
    `<select id="scope"><option value="">All features</option>${scopes.map((s) => `<option${F.scope === s ? " selected" : ""}>${s}</option>`).join("")}</select>`,
    `<select id="status"><option value="live">Current</option><option value="all"${F.status === "all" ? " selected" : ""}>Incl. superseded</option><option value="review"${F.status === "review" ? " selected" : ""}>Under review</option></select>`,
    `<select id="sort"><option value="agent">Agent-taken first, least confident first</option><option value="date"${F.sort === "date" ? " selected" : ""}>Oldest first</option><option value="new"${F.sort === "new" ? " selected" : ""}>Newest first</option></select>`,
    `<input type="search" id="q" placeholder="Search" value="${esc(F.q)}">`,
    `<span class="chip" id="expand">Expand all</span>`,
  ].join("");
  b.querySelectorAll(".chip[data-g]").forEach((el) => el.onclick = () => { const s = F[el.dataset.g]; s.has(el.dataset.v) ? s.delete(el.dataset.v) : s.add(el.dataset.v); bar(); list(); });
  b.querySelector("#scope").onchange = (e) => { F.scope = e.target.value; list(); };
  b.querySelector("#status").onchange = (e) => { F.status = e.target.value; list(); };
  b.querySelector("#sort").onchange = (e) => { F.sort = e.target.value; list(); };
  b.querySelector("#q").oninput = (e) => { F.q = e.target.value.toLowerCase(); list(); };
  b.querySelector("#expand").onclick = () => { const shown = visible(); const all = shown.every((d) => local.open[d.id]); shown.forEach((d) => local.open[d.id] = !all); save(); list(); };
}

function visible() {
  const ds = LOG.decisions.filter((d) =>
    (!F.conf.size || F.conf.has(conf(d))) && (!F.who.size || F.who.has(d.decided_by)) &&
    (!F.scope || feat(d.scope) === F.scope || (d.amends || []).includes(F.scope)) &&
    (F.status === "all" || (F.status === "review" ? (d.status === "under-review" || local.asked[d.id]) : d.status !== "superseded")) &&
    (!F.q || JSON.stringify(d).toLowerCase().includes(F.q)));
  const date = (a, b) => a.date.localeCompare(b.date) || a.id.localeCompare(b.id);
  const by = { date, new:(a, b) => -date(a, b),
    agent:(a, b) => (human(a) - human(b)) || ((CONF[a.confidence] ?? 3) - (CONF[b.confidence] ?? 3)) || date(a, b) };
  return ds.sort(by[F.sort]);
}

function card(d) {
  const open = local.open[d.id], c = conf(d);
  const opts = d.options.map((o) => `<div class="opt${o.key === d.chosen ? " chosen" : ""}"><span class="k">${esc(o.key)}</span>${md(o.summary)}`
    + (o.key === d.chosen ? `<span class="tag">picked</span>` : "") + (o.key === d.recommended ? `<span class="tag">recommended</span>` : "")
    + (o.reconstructed ? `<span class="tag recon">reconstructed afterwards</span>` : "")
    + ((o.pros || []).length || (o.cons || []).length ? `<ul>${(o.pros || []).map((p) => `<li class="pro">${md(p)}</li>`).join("")}${(o.cons || []).map((p) => `<li class="con">${md(p)}</li>`).join("")}</ul>` : "")
    + `</div>`).join("");
  const reviews = (d.reviews || []).map((r) => `<div class="rev"><b>${r.kind === "change" ? "Change asked" : "Clarification asked"}</b> ${esc(r.opened)} · ${r.channel === "issue" && r.issue ? ref(r.issue) : "in the PM session"}: ${md(r.ask)}`
    + (r.answer ? `<br><b>Answer</b>${r.closed ? " " + esc(r.closed) : ""}: ${md(r.answer)}` : "") + ` <span class="badge b-st">${esc(r.outcome)}</span></div>`).join("");
  const asked = local.asked[d.id];
  const override = d.recommended !== d.chosen ? ` (recommended: ${esc(d.recommended)})` : "";
  return `<section class="d ${c} ${d.status}${open ? " open" : ""}" id="${d.id}">
  <div class="dh" data-id="${d.id}"><span class="id">${d.id}</span><span class="t">${md(d.topic)}</span>
    ${d.status !== "active" ? `<span class="badge b-st">${esc(d.status)}</span>` : ""}${asked ? `<span class="pending">asked ${esc(asked)}</span>` : ""}
    ${(d.amends || []).length ? `<span class="badge b-st">amends ${d.amends.map(esc).join(", ")}</span>` : ""}
    ${d.reversible !== "easy" ? `<span class="badge b-rev">${esc(d.reversible)}</span>` : ""}
    <span class="badge b-${c}">${c === "you" ? "you decided" : c}</span><span class="meta">${esc(d.scope)} · ${esc(WHO[d.decided_by] || d.decided_by)} · ${esc(d.date)}</span></div>
  <div class="db">
    <p class="q">${md(d.question)}</p>
    <div class="lbl">Options</div>${opts}
    <div class="lbl">Decision</div>
    <div class="kv">
      <div>Picked</div><div><b>${esc(d.chosen)}</b>, ${esc(BASIS[d.basis] || d.basis)}${override}</div>
      <div>Why</div><div>${md(d.rationale)}${d.rationale_reconstructed ? ` <span class="tag recon">reconstructed afterwards</span>` : ""}</div>
      ${human(d) ? "" : `<div>Confidence</div><div><span class="badge b-${c}">${c}</span> ${md(d.confidence_why)}</div>`}
      <div>Reversible</div><div>${esc(d.reversible)}</div>
      ${d.phase ? `<div>Phase</div><div>${esc(d.phase)}</div>` : ""}
      ${(d.refs || []).length ? `<div>Links</div><div>${d.refs.map(ref).join(", ")}</div>` : ""}
      ${(d.amends || []).length ? `<div>Amends</div><div>the brief of ${d.amends.map(esc).join(", ")}</div>` : ""}
      ${d.supersedes ? `<div>Replaces</div><div><a href="#${esc(d.supersedes)}">${esc(d.supersedes)}</a></div>` : ""}
      ${d.superseded_by ? `<div>Replaced by</div><div><a href="#${esc(d.superseded_by)}">${esc(d.superseded_by)}</a></div>` : ""}
    </div>
    ${reviews ? `<div class="lbl">Reviews</div>${reviews}` : ""}
    <div class="ask"><button data-ask="${d.id}">Ask about this</button>
      <div class="form" id="f-${d.id}">
        <label><input type="radio" name="k-${d.id}" value="clarify" checked> Clarify (explain it to me)</label>
        <label style="margin-left:12px"><input type="radio" name="k-${d.id}" value="change"> Review / change it</label>
        <textarea id="t-${d.id}" placeholder="Your question, or what you'd like instead"></textarea>
        <button class="p" data-copy="${d.id}">Copy for the PM session</button>
        ${REVIEW_REPO ? `<button data-file="${d.id}">File a decision-review issue</button>` : ""}<span class="note" id="n-${d.id}"></span>
      </div></div>
  </div></section>`;
}

function request(d, kind, text) {
  const title = `Decision review: ${LOG.initiative} ${d.id} (${kind}): ${d.topic}`.slice(0, 200);
  const picked = (d.options.find((o) => o.key === d.chosen) || {}).summary || "";
  const body = [`<!-- decision-review ${LOG.initiative} ${d.id} ${kind} -->`,
    `**Decision:** ${LOG.initiative} ${d.id}, ${d.topic} (${d.scope}, ${d.date})`,
    `**Picked:** ${d.chosen}: ${picked}`, `**Request:** ${kind === "change" ? "review / change" : "clarify"}`, "",
    text || "(no text)", "",
    `Log: \`features/${LOG.initiative}-decisions/${d.id}.json\`. The PM answers, records the review in the decision and, for a change, says what it would cost before acting.`].join("\n");
  return { title, body };
}

function list() {
  const ds = visible(), n = LOG.decisions.length, cur = live();
  const nc = (v) => cur.filter((d) => conf(d) === v).length;
  const agent = cur.filter((d) => !human(d)).length, rev = LOG.decisions.filter((d) => d.status === "under-review").length;
  document.getElementById("sum").innerHTML = `${n} decisions (${cur.length} current) · ${agent} taken by agents: <b style="color:var(--low)">${nc("low")} low</b>, ${nc("medium")} medium, ${nc("high")} high confidence · ${nc("you")} you decided`
    + (rev ? ` · ${rev} under review` : "") + (ds.length !== n ? ` · showing ${ds.length}` : "");
  document.getElementById("warn").innerHTML = LOG.invalid ? `<div class="warn">${LOG.invalid} decision file(s) failed the check and are not shown. Run <code>specfuse pm decisions check --initiative ${esc(LOG.initiative)}</code>.</div>` : "";
  const el = document.getElementById("list");
  el.innerHTML = ds.length ? ds.map(card).join("") : `<div class="empty">No decision matches.</div>`;
  el.querySelectorAll(".dh").forEach((h) => h.onclick = () => { const id = h.dataset.id; local.open[id] = !local.open[id]; save(); h.parentElement.classList.toggle("open"); });
  el.querySelectorAll("[data-ask]").forEach((b) => b.onclick = () => document.getElementById("f-" + b.dataset.ask).classList.toggle("on"));
  const read = (id) => { const d = LOG.decisions.find((x) => x.id === id); const kind = document.querySelector(`input[name="k-${id}"]:checked`).value; return [d, kind, document.getElementById("t-" + id).value.trim()]; };
  const mark = (id) => { local.asked[id] = new Date().toISOString().slice(0, 10); save(); };
  el.querySelectorAll("[data-file]").forEach((b) => b.onclick = () => {
    const [d, kind, text] = read(b.dataset.file); const r = request(d, kind, text);
    const url = `https://github.com/${REVIEW_REPO}/issues/new?labels=decision-review&title=${encodeURIComponent(r.title)}&body=${encodeURIComponent(r.body)}`;
    window.open(url, "_blank", "noopener"); mark(d.id); document.getElementById("n-" + d.id).textContent = "Opened GitHub: submit the issue there.";
  });
  el.querySelectorAll("[data-copy]").forEach((b) => b.onclick = async () => {
    const [d, kind, text] = read(b.dataset.copy); const r = request(d, kind, text);
    const msg = `${r.title}\n\n${r.body}`;
    const note = document.getElementById("n-" + d.id);
    try { await navigator.clipboard.writeText(msg); note.textContent = "Copied: paste it in the PM session."; mark(d.id); }
    catch { note.textContent = "Copy failed: select the text below."; const t = document.getElementById("t-" + d.id); t.value = msg; t.select(); }
  });
  if (location.hash) { const t = document.getElementById(location.hash.slice(1)); if (t && !t.classList.contains("open")) { t.classList.add("open"); t.scrollIntoView(); } }
}
bar(); list();
</script>
</body>
</html>
"""

_SLOT = re.compile(r"__(INIT|TITLE|DATA)__")


def render_page(initiative: str, title: str | None, decisions: list[dict], *,
                review_repo: str | None = None, invalid: int = 0) -> str:
    """The page for one initiative's log. `decisions` are schema-valid, in id order."""
    data = {"initiative": initiative, "title": title, "review_repo": review_repo,
            "invalid": invalid, "decisions": decisions}
    # `</` inside a <script> block would end it early; JSON allows the escaped form.
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    values = {"INIT": html.escape(initiative), "TITLE": html.escape(title or ""), "DATA": payload}
    # one pass, so a title or a decision that contains a placeholder is never substituted
    return _SLOT.sub(lambda m: values[m.group(1)], _PAGE)
