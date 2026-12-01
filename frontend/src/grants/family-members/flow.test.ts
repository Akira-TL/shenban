import assert from "node:assert/strict";
import { test } from "node:test";
import { FamilyMembersFlow } from "./flow.ts";
import type { FamilyMember } from "./contracts.ts";
import { setupFamily, defaultResponse, pathOf, errorResponse } from "../controller/testing.ts";
import { deferredResponse, id, ids, metadata, response } from "../api/tests/fixtures.ts";

const primary: FamilyMember = {
  relationshipId: id(22),
  childId: ids.child,
  guardianId: ids.guardian,
  displayName: "测试监护",
  accountStatus: "active",
  role: "primary",
  relationshipStatus: "verified",
  verifiedAt: "2026-12-01T07:00:00Z",
  archivedAt: null,
  revision: 1,
  createdAt: "2026-12-01T07:00:00Z",
  updatedAt: "2026-12-01T07:00:00Z",
  createdBy: ids.guardian,
  dataOrigin: "synthetic",
};
const co: FamilyMember = {
  ...primary,
  relationshipId: id(40),
  guardianId: id(41),
  displayName: "共同监护甲",
  role: "co_guardian",
};
const path = `/api/v1/children/${ids.child}/family-members`;

test("家庭成员按真实后续游标加载并保持其他授权状态", async (t) => {
  const cursor = "family-next-page-cursor";
  let reads = 0;
  const { workspace } = await setupFamily(t, async (input) => {
    if (pathOf(input) !== path) return defaultResponse(input);
    const url = new URL(String(input), "http://localhost");
    reads++;
    if (reads === 1)
      return response({
        data: [primary, co],
        meta: { ...metadata, hasMore: true, nextCursor: cursor },
      });
    assert.equal(url.searchParams.get("cursor"), cursor);
    return response({
      data: [{ ...co, relationshipId: id(42), guardianId: id(43), displayName: "共同监护乙" }],
      meta: metadata,
    });
  });
  const flow = new FamilyMembersFlow(workspace);
  t.after(() => flow.suspend());
  const grants = workspace.state.grants;
  await flow.read();
  assert.equal(workspace.state.family.members.hasMore, true);
  await flow.read(true);
  assert.deepEqual(
    workspace.state.family.members.items.map((item) => item.displayName),
    ["测试监护", "共同监护甲", "共同监护乙"],
  );
  assert.equal(workspace.state.family.members.hasMore, false);
  assert.deepEqual(workspace.state.grants, grants);
});

test("切换儿童再返回时，迟到的家庭成员不能覆盖重新读取的当前结果", async (t) => {
  const delayed = deferredResponse();
  let started: () => void = () => {};
  const beginning = new Promise<void>((resolve) => {
    started = resolve;
  });
  let reads = 0;
  let flow: FamilyMembersFlow | null = null;
  const { workspace } = await setupFamily(
    t,
    async (input) => {
      if (pathOf(input) !== path) return defaultResponse(input);
      if (++reads === 1) {
        started();
        return delayed.promise;
      }
      return response({ data: [primary, co], meta: metadata });
    },
    () => flow?.suspend(),
  );
  flow = new FamilyMembersFlow(workspace);
  t.after(() => flow?.suspend());
  const original = flow.read();
  await beginning;
  await workspace.selectChild(ids.other);
  await workspace.selectChild(ids.child);
  await flow.read();
  delayed.resolve(
    response({ data: [primary, { ...co, displayName: "迟到旧结果" }], meta: metadata }),
  );
  await original;
  assert.deepEqual(
    workspace.state.family.members.items.map((item) => item.displayName),
    ["测试监护", "共同监护甲"],
  );
});

test("目标家庭成员403保持其他管理资格，401清除整个旧工作区", async (t) => {
  let status = 403;
  const { workspace } = await setupFamily(t, async (input) =>
    pathOf(input) === path ? errorResponse(status) : defaultResponse(input),
  );
  const flow = new FamilyMembersFlow(workspace);
  t.after(() => flow.suspend());
  await flow.read();
  assert(workspace.scope());
  assert.equal(workspace.state.family.members.phase, "error");
  status = 401;
  await flow.read();
  assert.equal(workspace.scope(), null);
  assert.equal(workspace.state.selectedChild, null);
  assert.deepEqual(workspace.state.family.members.items, []);
});

test("用途刷新后的家庭成员自动重新核对，同一轮重绘只发一次读取", { timeout: 1500 }, async (t) => {
  let reads = 0;
  let called: () => void = () => {};
  const secondRead = new Promise<void>((resolve) => {
    called = resolve;
  });
  const { workspace } = await setupFamily(t, async (input) => {
    if (pathOf(input) !== path) return defaultResponse(input);
    if (++reads === 2) called();
    return response({ data: [primary, co], meta: metadata });
  });
  const flow = new FamilyMembersFlow(workspace);
  t.after(() => flow.suspend());
  flow.ensure();
  await flow.read();
  await workspace.refreshConsents();
  assert.equal(workspace.state.family.members.phase, "stale");
  flow.ensure();
  flow.ensure();
  await secondRead;
  await new Promise<void>((resolve) => setImmediate(resolve));
  assert.equal(reads, 2);
  assert.equal(workspace.state.family.members.phase, "ready");
  assert.equal(workspace.state.family.members.items.length, 2);
});
