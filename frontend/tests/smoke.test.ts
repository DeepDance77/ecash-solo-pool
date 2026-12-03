import test from "node:test";
import assert from "node:assert/strict";
import { renderToString } from "react-dom/server";
import { createElement } from "react";

test("Werkzeugkette: TypeScript, React 19 und Testlaeufer funktionieren", () => {
  const html = renderToString(createElement("p", { className: "x" }, "hallo"));
  assert.equal(html, '<p class="x">hallo</p>');
});
