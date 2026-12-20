// Copyright 2026 Specfuse Contributors
// Licensed under the Apache License, Version 2.0. See LICENSE.
// Minimal DOM stub: runs the page script so bar(), list() and card() execute.
const fs = require("fs");
const page = fs.readFileSync(process.argv[2], "utf8");
const data = page.match(/<script id="data" type="application\/json">([\s\S]*?)<\/script>/)[1];
const script = page.slice(page.lastIndexOf("<script>") + 8, page.lastIndexOf("</script>"));
const el = (id) => ({ id, _html: "", set innerHTML(v) { this._html = v; out[id] = v; }, get innerHTML() { return this._html; },
  textContent: id === "data" ? data : "", querySelectorAll: () => [], querySelector: () => ({}), classList: { toggle() {}, add() {}, contains: () => false } });
const out = {}; const els = {};
global.document = { getElementById: (id) => (els[id] = els[id] || el(id)), querySelector: () => ({ value: "clarify" }) };
global.localStorage = { getItem: () => null, setItem() {} };
global.location = { hash: "" };
global.window = { open() {} }; global.navigator = {};
new Function(script)();
const cards = (out.list.match(/<section class="d /g) || []).length;
console.log(JSON.stringify({ cards, sum: out.sum.replace(/<[^>]+>/g, ""), warn: out.warn.replace(/<[^>]+>/g, "") }));
