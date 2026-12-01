import assert from "node:assert/strict";
import { test } from "node:test";
import {
  configured,
  deferredResponse,
  ids,
  metadata,
  response,
  saveOptions,
  target,
} from "../api/tests/fixtures.ts";
import type { GrantView, GrantWriteReply } from "../api/index.ts";
import type { PendingGrant } from "../flow/pending.ts";
import { GrantRequests } from "./requests.ts";
import { child, defaultResponse, errorResponse, pathOf, setupFamily } from "./testing.ts";

test("原操作查询401会清空私有资料，同时保留无正文的原操作标识", async (t) => {
  const { workspace } = await setupFamily(t, async (input) =>
    pathOf(input).includes("/grant-operations/") ? errorResponse(401) : defaultResponse(input),
  );
  assert.equal(workspace.state.phase, "ready", workspace.state.notice?.message);
  const requests = new GrantRequests(workspace, () => {});
  const operation = {
    userId: ids.guardian,
    childId: ids.child,
    subjectType: "person" as const,
    subjectId: ids.subject,
    orgId: ids.org,
    operationId: ids.operation,
    expectedRevision: 0,
    action: "configured" as const,
  };
  requests.ledger.remember(operation);
  requests.restore();
  await requests.query(operation);
  assert.equal(workspace.state.phase, "signed-out");
  assert.equal(workspace.state.selectedChild, null);
  assert.equal(workspace.session, null);
  assert.deepEqual(requests.ledger.read(ids.guardian), [operation]);
});

function committed(key: string | null): Response {
  assert(key);
  const reply: GrantWriteReply = {
    data: configured,
    meta: { ...metadata, revision: 1, operationId: key },
  };
  return response(reply);
}

test("写回执已到但当前GET失败时保留标识，恢复存储没有正文或CSRF", async (t) => {
  let writes = 0;
  const { workspace, storage } = await setupFamily(t, async (input, init) => {
    if (init?.method === "PUT") {
      writes++;
      return committed(new Headers(init.headers).get("Idempotency-Key"));
    }
    if (pathOf(input).endsWith(`/grants/${ids.subject}`)) return errorResponse(503);
    return defaultResponse(input);
  });
  const requests = new GrantRequests(workspace, () => {});
  const scope = workspace.scope();
  assert(scope);
  let completed = false;
  await requests.run(
    target,
    saveOptions.body,
    scope,
    () => {
      completed = true;
    },
    () => {},
  );
  assert.equal(writes, 1);
  assert.equal(completed, false);
  assert.equal(requests.currentPending()?.action, "configured");
  const stored = storage.getItem("shenban.grant-operations.v1") ?? "";
  assert(!stored.includes("csrf"));
  assert(!stored.includes("scopes"));
  assert(!stored.includes("purposes"));
  assert.equal(Object.keys(requests.currentPending() ?? {}).length, 8);
});

test("本机存储失败不发送写请求", async (t) => {
  let writes = 0;
  const { workspace, storage } = await setupFamily(t, async (input, init) => {
    if (init?.method === "PUT") writes++;
    return defaultResponse(input);
  });
  const requests = new GrantRequests(workspace, () => {});
  const scope = workspace.scope();
  assert(scope);
  storage.failWrite = true;
  let failed = false;
  await requests.run(
    target,
    saveOptions.body,
    scope,
    () => assert.fail("未发送不能成功"),
    () => {
      failed = true;
    },
  );
  assert.equal(writes, 0);
  assert.equal(failed, true);
  assert.equal(workspace.state.busy, false);
});

test("同一儿童刷新同意不改变上下文，不销毁正在确认的表单", async (t) => {
  let invalidations = 0;
  const { workspace } = await setupFamily(t, undefined, () => {
    invalidations++;
  });
  const scope = workspace.scope();
  assert(scope);
  const previous = invalidations;
  await workspace.refreshConsents();
  assert.equal(workspace.matches(scope), true);
  assert.equal(invalidations, previous);
});

test("停止等待保留未知操作，旧写结束不能解除新查询的忙碌状态", async (t) => {
  const write = deferredResponse();
  const query = deferredResponse();
  let writeReady: () => void = () => {};
  let queryReady: () => void = () => {};
  const writeStarted = new Promise<void>((resolve) => {
    writeReady = resolve;
  });
  const queryStarted = new Promise<void>((resolve) => {
    queryReady = resolve;
  });
  let writeKey: string | null = null;
  const { workspace } = await setupFamily(t, async (input, init) => {
    if (init?.method === "PUT") {
      writeKey = new Headers(init.headers).get("Idempotency-Key");
      writeReady();
      return write.promise;
    }
    if (pathOf(input).includes("/grant-operations/")) {
      queryReady();
      return query.promise;
    }
    if (pathOf(input).endsWith(`/grants/${ids.subject}`))
      return response({ data: configured, meta: { ...metadata, revision: 1 } });
    return defaultResponse(input);
  });
  const requests = new GrantRequests(workspace, () => {});
  const scope = workspace.scope();
  assert(scope);
  const writing = requests.run(
    target,
    saveOptions.body,
    scope,
    () => {},
    () => {},
  );
  await writeStarted;
  requests.stopWaiting();
  const operation = requests.currentPending();
  assert(operation);
  const querying = requests.query(operation);
  await queryStarted;
  write.resolve(committed(writeKey));
  await writing;
  assert.equal(workspace.state.busy, true);
  query.resolve(
    response({
      data: {
        operationId: operation.operationId,
        childId: ids.child,
        status: "completed",
        result: configured,
      },
      meta: metadata,
    }),
  );
  await querying;
  assert.equal(requests.currentPending(), undefined);
  assert.equal(workspace.state.busy, false);
});

test("对象集合403不撤销仍经服务端核实的主监护身份", async (t) => {
  let unavailable = false;
  const { workspace } = await setupFamily(t, async (input) =>
    unavailable && pathOf(input).endsWith("/grants") ? errorResponse(403) : defaultResponse(input),
  );
  unavailable = true;
  await workspace.refreshGrants();
  assert.equal(workspace.state.phase, "ready");
  assert.equal(workspace.state.canManage, true);
  assert(workspace.state.grants.error);
});

test("A到B再到A的迟到资料不能覆盖新一轮A", async (t) => {
  const delayed = deferredResponse();
  let pause = false;
  let captured = false;
  let fresh = false;
  const { workspace } = await setupFamily(t, async (input) => {
    if (pathOf(input) === `/api/v1/children/${ids.child}`) {
      if (pause && !captured) {
        captured = true;
        return delayed.promise;
      }
      if (fresh)
        return response({ data: { ...child(), revision: 2 }, meta: { ...metadata, revision: 2 } });
    }
    return defaultResponse(input);
  });
  const first = workspace.scope();
  assert(first);
  await workspace.selectChild(ids.other);
  pause = true;
  const stale = workspace.selectChild(ids.child);
  await workspace.selectChild(ids.other);
  fresh = true;
  await workspace.selectChild(ids.child);
  delayed.resolve(response({ data: child(), meta: { ...metadata, revision: 1 } }));
  await stale;
  assert.equal(workspace.state.selectedChild?.revision, 2);
  assert.equal(workspace.matches(first), false);
});

const original: PendingGrant = {
  userId: ids.guardian,
  childId: ids.child,
  subjectType: "person",
  subjectId: ids.subject,
  orgId: ids.org,
  operationId: ids.operation,
  expectedRevision: 0,
  action: "configured",
};

const moved: GrantView = {
  ...configured,
  orgId: ids.other,
  subject: { ...configured.subject, orgId: ids.other, organizationName: "新机构乙" },
  revision: 2,
  grantVersion: 2,
  updatedAt: "2026-12-01T07:02:00Z",
};

function currentReply(value: GrantView): Response {
  return response({ data: value, meta: { ...metadata, revision: value.revision } });
}

for (const mode of ["run", "receipt", "missing"] as const) {
  test(`person已合法转到新机构时核对当前事实：${mode}`, async (t) => {
    let writes = 0;
    const { workspace } = await setupFamily(t, async (input, init) => {
      if (init?.method === "PUT") {
        writes++;
        return committed(new Headers(init.headers).get("Idempotency-Key"));
      }
      if (pathOf(input).includes("/grant-operations/"))
        return mode === "missing"
          ? errorResponse(404)
          : response({
              data: {
                operationId: original.operationId,
                childId: ids.child,
                status: "completed",
                result: configured,
              },
              meta: metadata,
            });
      if (pathOf(input).endsWith(`/grants/${ids.subject}`)) return currentReply(moved);
      return defaultResponse(input);
    });
    const requests = new GrantRequests(workspace, () => {});
    const scope = workspace.scope();
    assert(scope);
    if (mode === "run") {
      let result: GrantView | null = null;
      await requests.run(
        target,
        saveOptions.body,
        scope,
        (current) => {
          result = current;
          workspace.patch({ notice: { tone: "success", message: "原回调的普通完成提示" } });
        },
        () => assert.fail("合法当前事实不应被旧机构绑定拒绝"),
      );
      assert.deepEqual(result, moved);
    } else {
      requests.ledger.remember(original);
      requests.restore();
      await requests.query(original);
    }
    assert.equal(writes, mode === "run" ? 1 : 0);
    assert.equal(moved.authorization, null);
    assert.equal(workspace.state.notice?.tone, "info");
    assert.match(workspace.state.notice?.message ?? "", /机构.*变化/);
    assert.match(workspace.state.notice?.message ?? "", /新机构乙/);
    assert.equal(
      requests.currentPending()?.operationId,
      mode === "missing" ? original.operationId : undefined,
    );
    if (mode === "missing") {
      assert.deepEqual(requests.review?.current, moved);
      assert.match(workspace.state.notice?.message ?? "", /不能.*取消/);
    }
  });
}

test("person原操作回执仍必须属于原机构，不能拿新机构回执冒充", async (t) => {
  let currentReads = 0;
  const { workspace } = await setupFamily(t, async (input) => {
    if (pathOf(input).includes("/grant-operations/"))
      return response({
        data: {
          operationId: original.operationId,
          childId: ids.child,
          status: "completed",
          result: { ...moved, revision: 1 },
        },
        meta: metadata,
      });
    if (pathOf(input).endsWith(`/grants/${ids.subject}`)) {
      currentReads++;
      return currentReply(moved);
    }
    return defaultResponse(input);
  });
  const requests = new GrantRequests(workspace, () => {});
  requests.ledger.remember(original);
  requests.restore();
  await requests.query(original);
  assert.equal(currentReads, 0);
  assert.deepEqual(requests.ledger.read(ids.guardian), [original]);
  assert.equal(requests.review, null);
});

test("person当前事实不绑定旧机构后仍拒绝错误孩子、对象、监护人", async (t) => {
  for (const corrupt of [
    { ...moved, childId: ids.other },
    { ...moved, subjectId: ids.other, subject: { ...moved.subject, subjectId: ids.other } },
    { ...moved, guardianId: ids.other },
  ])
    await t.test("错误身份绑定不作为当前事实", async (subtest) => {
      const { workspace } = await setupFamily(subtest, async (input, init) => {
        if (init?.method === "PUT")
          return committed(new Headers(init.headers).get("Idempotency-Key"));
        if (pathOf(input).endsWith(`/grants/${ids.subject}`)) return currentReply(corrupt);
        return defaultResponse(input);
      });
      const requests = new GrantRequests(workspace, () => {});
      const scope = workspace.scope();
      assert(scope);
      let failed = false;
      await requests.run(
        target,
        saveOptions.body,
        scope,
        () => assert.fail("错误对象不能成功"),
        () => {
          failed = true;
        },
      );
      assert(failed);
      assert(requests.currentPending());
    });
});

test("原操作404后当前事实仍须达到提交前最低修订", async (t) => {
  const operation = { ...original, expectedRevision: 2 };
  const { workspace } = await setupFamily(t, async (input) => {
    if (pathOf(input).includes("/grant-operations/")) return errorResponse(404);
    if (pathOf(input).endsWith(`/grants/${ids.subject}`))
      return currentReply({ ...configured, revision: 1 });
    return defaultResponse(input);
  });
  const requests = new GrantRequests(workspace, () => {});
  requests.ledger.remember(operation);
  requests.restore();
  await requests.query(operation);
  assert.equal(requests.review, null);
  assert.deepEqual(requests.ledger.read(ids.guardian), [operation]);
});

test("organization恢复始终绑定原机构，其他组织当前事实不能替代", async (t) => {
  for (const currentOrg of [ids.org, ids.other])
    await t.test(currentOrg, async (subtest) => {
      const organization = (orgId: string): GrantView => ({
        ...configured,
        subjectType: "organization",
        subjectId: orgId,
        orgId,
        subject: {
          ...configured.subject,
          subjectType: "organization",
          subjectId: orgId,
          orgId,
          role: null,
          membershipId: null,
          membershipRevision: null,
        },
      });
      const operation: PendingGrant = {
        ...original,
        subjectType: "organization",
        subjectId: ids.org,
      };
      const { workspace } = await setupFamily(subtest, async (input, init) => {
        assert.notEqual(init?.method, "PUT");
        if (pathOf(input).includes("/grant-operations/"))
          return response({
            data: {
              operationId: original.operationId,
              childId: ids.child,
              status: "completed",
              result: organization(ids.org),
            },
            meta: metadata,
          });
        if (pathOf(input).endsWith(`/grants/${ids.org}`))
          return currentReply(organization(currentOrg));
        return defaultResponse(input);
      });
      const requests = new GrantRequests(workspace, () => {});
      requests.ledger.remember(operation);
      requests.restore();
      await requests.query(operation);
      assert.equal(Boolean(requests.currentPending()), currentOrg !== ids.org);
      assert.equal(requests.review, null);
    });
});
