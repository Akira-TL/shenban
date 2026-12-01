import assert from "node:assert/strict";
import { test } from "node:test";
import { shareable } from "./eligibility.ts";
import type { MembershipItem } from "./eligibility.ts";

const member: MembershipItem = {
  membershipId: "11111111-1111-4111-8111-111111111111",
  userId: "22222222-2222-4222-8222-222222222222",
  orgId: "33333333-3333-4333-8333-333333333333",
  role: "teacher",
  status: "active",
  expiresAt: "2026-12-01T12:00:00Z",
  resources: ["33333333-3333-4333-8333-333333333333"],
  actions: [],
  revision: 1,
};

test("分享对象链接需要当前有效的机构资格且不推定数据读取动作", () => {
  assert.equal(shareable(member, "2026-12-01T11:59:59Z"), true);
  assert.equal(shareable(member, "2026-12-01T12:00:00Z"), false);
  assert.equal(shareable({ ...member, status: "suspended" }, "2026-12-01T11:00:00Z"), false);
  assert.equal(shareable({ ...member, resources: [] }, "2026-12-01T11:00:00Z"), false);
  assert.equal(shareable({ ...member, role: "algorithm" }, "2026-12-01T11:00:00Z"), false);
});
