import test from "node:test";
import assert from "node:assert/strict";
import { wavHeader, splitFace } from "../src/odie.js";

test("wav header describes 16 kHz mono 16-bit PCM", () => {
  const h = new DataView(wavHeader(32000).buffer);
  assert.equal(String.fromCharCode(...new Uint8Array(h.buffer, 0, 4)), "RIFF");
  assert.equal(h.getUint32(4, true), 36 + 32000);
  assert.equal(h.getUint32(24, true), 16000);
  assert.equal(h.getUint16(34, true), 16);
  assert.equal(h.getUint32(40, true), 32000);
});

test("face tag is split off the reply", () => {
  assert.deepEqual(splitFace("[happy] Done!"), { face: "happy", text: "Done!" });
  assert.deepEqual(splitFace("[Proud]  Nailed it."), { face: "proud", text: "Nailed it." });
  assert.deepEqual(splitFace("[sneaky] hi"), { face: "neutral", text: "hi" });
  assert.deepEqual(splitFace("No tag here"), { face: "neutral", text: "No tag here" });
});
