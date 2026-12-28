import assert from "node:assert/strict";
import { test } from "node:test";
import { allowed } from "./allowed.ts";
import { base64, cents, mandateId } from "./terms.ts";

test("amounts are read exactly", () => {
  assert.equal(cents("$250,000"), 25_000_000);
  assert.equal(cents(" 4800.5 "), 480_050);
  assert.equal(cents("0.29"), 29);
  assert.equal(cents("1000000"), 100_000_000);
});

test("anything unclear is not an amount", () => {
  for (const text of ["", "0", "-5", "1e6", "25,00", "1.234", "ten", "1000000.01", "$ 5"]) {
    assert.equal(cents(text), null, text);
  }
});

test("ids and base64 have the shapes the Guard expects", () => {
  assert.match(mandateId(), /^mnd_[0-9a-f]{32}$/);
  assert.equal(base64(new Uint8Array([0, 255, 16]).buffer), "AP8Q");
});

test("only listed calls reach the Guard", () => {
  assert.ok(allowed("GET", "mandates"));
  assert.ok(allowed("POST", `keys/key_${"a".repeat(24)}/revoke`));
  for (const path of ["audit", "sessions", "me/../audit", "mandates/x/chat-ticket", "healthz"]) {
    assert.ok(!allowed("GET", path) && !allowed("POST", path), path);
  }
});
