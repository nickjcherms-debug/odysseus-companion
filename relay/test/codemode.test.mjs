import test from "node:test";
import assert from "node:assert/strict";
import { CODE_TOOLS, cleanText, clampInt, gmailRaw } from "../src/odie.js";

const decode = (b64url) => Buffer.from(b64url.replace(/-/g, "+").replace(/_/g, "/"), "base64").toString("utf8");

test("every Code Mode tool has a description and an object schema", () => {
  for (const [name, t] of Object.entries(CODE_TOOLS)) {
    assert.ok(t.description, name);
    assert.equal(t.inputSchema.type, "object", name);
  }
});

test("model-chosen numbers are clamped and text is required", () => {
  assert.equal(clampInt(99, 1, 14, 1), 14);
  assert.equal(clampInt(undefined, 1, 14, 1), 1);
  assert.equal(clampInt("7", 1, 14, 1), 1);
  assert.equal(cleanText("  hi  ", 10), "hi");
  assert.equal(cleanText("abcdef", 3), "abc");
  assert.throws(() => cleanText("   ", 10));
});

test("Gmail draft is a valid message with no header injection", () => {
  const msg = decode(gmailRaw("pat@example.com", "Hi\r\nBcc: evil@x.com", "Café at 3?"));
  const [head, body] = msg.split("\r\n\r\n");
  assert.match(head, /^To: pat@example.com\r\n/);
  assert.ok(!/^Bcc:/m.test(head));
  assert.equal(Buffer.from(body, "base64").toString("utf8"), "Café at 3?");
  const subj = /Subject: =\?UTF-8\?B\?(.+)\?=/.exec(head)[1];
  assert.equal(Buffer.from(subj, "base64").toString("utf8"), "Hi Bcc: evil@x.com");
});

test("Gmail draft refuses a bad recipient", () => {
  assert.throws(() => gmailRaw("not an address", "s", "b"));
  assert.throws(() => gmailRaw("a@b.com, c@d.com", "s", "b"));
});
