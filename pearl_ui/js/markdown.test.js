import { test } from "node:test";
import assert from "node:assert/strict";
import { renderMd } from "./markdown.js";

// Model output is untrusted: a repository file the model read can steer
// what it writes. Whatever renderMd emits is assigned to innerHTML, so
// text the model controls must never become an attribute or a tag.
//
// These tests parse the output with a deliberately strict tag grammar
// instead of matching strings. Substring checks pass on output that
// still breaks out of an attribute but happens to use another spelling;
// a grammar check fails on any tag it cannot account for.

const TAG_RE = /<([a-zA-Z][a-zA-Z0-9]*)((?:\s+[a-zA-Z-]+(?:="[^"]*")?)*)\s*\/?>/g;
const ATTR_RE = /\s+([a-zA-Z-]+)(?:="[^"]*")?/g;
const ALLOWED_ATTRS = new Set(["class", "href", "target", "rel", "onclick"]);

function attributesOf(html) {
  const found = [];
  // Every "<" that opens a tag must match the strict grammar; if the
  // renderer emitted a tag the grammar cannot parse, that is the bug.
  const opens = (html.match(/<[a-zA-Z]/g) || []).length;
  let parsed = 0;
  for (const m of html.matchAll(TAG_RE)) {
    parsed += 1;
    for (const a of m[2].matchAll(ATTR_RE)) found.push(a[1].toLowerCase());
  }
  assert.equal(parsed, opens, `unparseable tag in: ${html}`);
  return found;
}

function assertOnlyAllowedAttributes(html) {
  for (const name of attributesOf(html)) {
    assert.ok(ALLOWED_ATTRS.has(name), `injected attribute "${name}" in: ${html}`);
  }
}

test("a link URL cannot break out of the href attribute with a double quote", () => {
  const out = renderMd('[click](https://a.example/" onmouseover="alert(1))');
  assertOnlyAllowedAttributes(out);
});

test("a link URL cannot break out of the href attribute with a single quote", () => {
  const out = renderMd("[click](https://a.example/' onfocus='alert(1)' autofocus=')");
  assertOnlyAllowedAttributes(out);
});

test("an ordinary link still renders as a link", () => {
  const out = renderMd("[docs](https://a.example/path?q=1&r=2)");
  assert.match(out, /<a href="https:\/\/a\.example\/path\?q=1&amp;r=2" target="_blank" rel="noopener">docs<\/a>/);
});

test("a code block containing a double quote cannot inject attributes via the copy button", () => {
  const out = renderMd('```\nx" autofocus onmouseover="alert(1)\n```');
  assertOnlyAllowedAttributes(out);
});

test("the copy button still carries the exact code, for any quote style", () => {
  const code = `print("hi") # it's 'fine' & <b>`;
  const out = renderMd("```python\n" + code + "\n```");
  assertOnlyAllowedAttributes(out);
  // The attribute value is HTML-escaped; the browser decodes it back to
  // the JSON string the onclick handler evaluates.
  const m = out.match(/onclick="doCopy\(this,([^"]*)\)"/);
  assert.ok(m, `no onclick found in: ${out}`);
  const decoded = m[1].replace(/&quot;/g, '"').replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");
  assert.equal(JSON.parse(decoded), code + "\n");
});

test("raw HTML in model output is still escaped", () => {
  const out = renderMd("<img src=x onerror=alert(1)>");
  assert.doesNotMatch(out, /<img/);
});
