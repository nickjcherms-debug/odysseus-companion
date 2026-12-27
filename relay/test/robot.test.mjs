import test from "node:test";
import assert from "node:assert/strict";
const { matchRule } = await import("../src/rules.js");

test("robot eyes are a home-screen choice by voice", () => {
  assert.deepEqual(matchRule("switch to robot eyes"), { rule: "watch", cmd: { face: "robot" }, say: "Robot eyes on." });
  assert.equal(matchRule("use the morpheus face").cmd.face, "morpheus");
});
