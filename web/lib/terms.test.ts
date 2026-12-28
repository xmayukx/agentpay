import assert from "node:assert/strict";
import { test } from "node:test";
import { allowed, paging } from "./allowed.ts";
import { timeline, unlisted } from "./orders.ts";
import { events, receipt } from "./steps.ts";
import { base64, cents, dollars, mandateId } from "./terms.ts";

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
  assert.ok(allowed("POST", `approvals/cart_${"b".repeat(24)}/reject`));
  for (const path of ["audit/verify", "sessions", "me/../audit", "mandates/x/chat-ticket", "healthz"]) {
    assert.ok(!allowed("GET", path) && !allowed("POST", path), path);
  }
});

test("amounts show whole dollars or two places", () => {
  assert.equal(dollars(480_000), "$4,800");
  assert.equal(dollars(480_050), "$4,800.50");
});

test("only paging numbers are passed on", () => {
  assert.equal(paging(new URLSearchParams("limit=100&offset=0&x=1")), "?limit=100&offset=0");
  assert.equal(paging(new URLSearchParams("limit=a&offset=-1")), "");
});

test("only whole events are read, the rest waits", () => {
  const first = events('data: {"type":"text","text":"a"}\n\ndata: {"type":"do');
  assert.deepEqual(first.steps, [{ type: "text", text: "a" }]);
  const second = events(first.rest + 'ne","reason":"end_turn"}\n\n');
  assert.deepEqual(second.steps, [{ type: "done", reason: "end_turn" }]);
  assert.equal(second.rest, "");
});

test("a receipt comes only from a checkout answer", () => {
  const paid = receipt('{"state":"paid","reasons":[],"total_cents":480000}');
  assert.deepEqual(paid, { label: "Paid (test money)", tone: "ok", total: "$4,800", reasons: [], order: "" });
  assert.equal(receipt('{"state":"unheard_of"}'), null);
  assert.equal(receipt("No answer from checkout"), null);
});

test("a timeline holds one order's entries, oldest first", () => {
  const entries = [
    { seq: 3, at: "c", hash: "h3", event: "payment.captured", data: { cart_id: "a" } },
    { seq: 2, at: "b", hash: "h2", event: "checkout.decided", data: { cart_id: "b", state: "refused" } },
    { seq: 1, at: "a", hash: "h1", event: "checkout.decided",
      data: { cart_id: "a", state: "approval_needed", reasons: ["over"] } },
  ];
  assert.deepEqual(timeline("a", entries).map((m) => [m.what, m.why]), [
    ["The Guard held it for your approval", "over"],
    ["Paid with test money", ""],
  ]);
});

test("a refusal with no order is still listed", () => {
  const refusal = (seq: number, cart_id: string) =>
    ({ seq, at: "a", hash: "h", event: "checkout.decided", data: { cart_id, state: "refused" } });
  const orders = [{ cart_id: "a" }] as Parameters<typeof unlisted>[0];
  assert.deepEqual(unlisted(orders, [refusal(1, "a"), refusal(2, "b")]).map((e) => e.seq), [2]);
  assert.equal(timeline("b", [refusal(2, "b")])[0].tone, "no");
});
