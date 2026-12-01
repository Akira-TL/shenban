import assert from "node:assert/strict";
import { test } from "node:test";
import { MemberInvitationError } from "../../member-invitations/http.ts";
import { readAuditDetail, readAuditPage } from "./api.ts";
import { change, detail, event, failure, ids, reply, response } from "./fixtures.ts";

const options = { orgId: ids.org, auditId: ids.audit };

test("详情使用明确机构标头并保留真实读取时间与六项历史权限", async (t) => {
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    assert.equal(input, `/api/v1/audit-events/${ids.audit}`);
    assert.equal(new Headers(init?.headers).get("X-Organization-ID"), ids.org);
    assert.equal(init?.method, "GET");
    assert.equal(init?.credentials, "same-origin");
    assert.equal(init?.cache, "no-store");
    return response();
  });
  const actual = await readAuditDetail(options);
  assert.deepEqual(actual.data.permissionChange?.before, change.before);
  assert.deepEqual(actual.data.permissionChange?.after, change.after);
  assert.equal(actual.meta.serverTime, "2026-12-01T08:00:00.234567Z");
});

test("无权限历史的事件保留空值，不从列表或当前成员制造差异", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    response({
      ...reply,
      data: {
        event: {
          ...event,
          action: "organization.created",
          resourceType: "organization",
          resourceId: ids.org,
        },
        permissionChange: null,
      },
    }),
  );
  const actual = await readAuditDetail(options);
  assert.equal(actual.data.permissionChange, null);
  assert.equal(actual.data.event.action, "organization.created");
});

test("历史权限期限可以早于当前时间，政策引用允许为空", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    response({
      ...reply,
      data: {
        event: { ...event, serverTime: "2000-01-01T00:00:00Z" },
        permissionChange: {
          ...change,
          before: { ...change.before, expiresAt: "2001-01-01T00:00:00Z" },
          after: { ...change.after, expiresAt: "2000-12-01T00:00:00Z" },
          policyVersion: null,
        },
      },
    }),
  );
  const actual = await readAuditDetail(options);
  assert.equal(actual.data.permissionChange?.policyVersion, null);
});

const invalidMetadata: readonly { readonly name: string; readonly value: unknown }[] = [
  { name: "额外字段", value: { ...reply.meta, transcript: "不应返回的正文" } },
  { name: "分页标记", value: { ...reply.meta, hasMore: true, nextCursor: "cursor" } },
  { name: "伪布尔值", value: { ...reply.meta, hasMore: "false" } },
  { name: "变更版本", value: { ...reply.meta, revision: 3 } },
  { name: "操作标识", value: { ...reply.meta, operationId: ids.operation } },
  { name: "请求标识", value: { ...reply.meta, requestId: "not-a-uuid" } },
  { name: "缺少字段", value: { requestId: ids.request, serverTime: reply.meta.serverTime } },
  { name: "不存在日期", value: { ...reply.meta, serverTime: "2026-02-30T00:00:00Z" } },
  { name: "没有时区", value: { ...reply.meta, serverTime: "2026-12-01T08:00:00" } },
  {
    name: "读取早于事件一微秒",
    value: { ...reply.meta, serverTime: "2026-12-01T07:30:00.123455Z" },
  },
];

for (const invalid of invalidMetadata) {
  test(`拒绝不符合详情契约的元数据：${invalid.name}`, async (t) => {
    t.mock.method(globalThis, "fetch", async () => response({ ...reply, meta: invalid.value }));
    await assert.rejects(
      readAuditDetail(options),
      (error: unknown) => error instanceof MemberInvitationError && error.kind === "contract",
    );
  });
}

const invalidDetails: readonly { readonly name: string; readonly value: unknown }[] = [
  { name: "更新缺少历史", value: { ...detail, permissionChange: null } },
  {
    name: "更新包含自由用途正文",
    value: { ...detail, event: { ...event, purpose: "敏感自由正文" } },
  },
  { name: "跨机构", value: { ...detail, event: { ...event, orgId: ids.other } } },
  { name: "错误事件", value: { ...detail, event: { ...event, auditId: ids.other } } },
  {
    name: "错误成员",
    value: { ...detail, permissionChange: { ...change, membershipId: ids.other } },
  },
  {
    name: "错误操作",
    value: { ...detail, permissionChange: { ...change, operationId: "invalid" } },
  },
  { name: "空政策引用", value: { ...detail, permissionChange: { ...change, policyVersion: " " } } },
  {
    name: "跳过版本",
    value: {
      ...detail,
      permissionChange: { ...change, before: { ...change.before, revision: 1 } },
    },
  },
  {
    name: "字符串版本",
    value: {
      ...detail,
      permissionChange: { ...change, after: { ...change.after, revision: "3" } },
    },
  },
  {
    name: "未知角色",
    value: {
      ...detail,
      permissionChange: { ...change, after: { ...change.after, role: "owner" } },
    },
  },
  {
    name: "通配动作",
    value: {
      ...detail,
      permissionChange: { ...change, after: { ...change.after, actions: ["*"] } },
    },
  },
  {
    name: "重复动作",
    value: {
      ...detail,
      permissionChange: {
        ...change,
        after: { ...change.after, actions: ["members.read", "members.read"] },
      },
    },
  },
  {
    name: "无效资源",
    value: {
      ...detail,
      permissionChange: { ...change, after: { ...change.after, resourceIds: ["arbitrary"] } },
    },
  },
  {
    name: "重复资源",
    value: {
      ...detail,
      permissionChange: { ...change, after: { ...change.after, resourceIds: [ids.org, ids.org] } },
    },
  },
  {
    name: "字段差异不一致",
    value: { ...detail, event: { ...event, diff: { fields: ["role"], revision: 3 } } },
  },
  {
    name: "事件版本不一致",
    value: { ...detail, event: { ...event, diff: { ...event.diff, revision: 4 } } },
  },
  { name: "事件正文", value: { ...detail, event: { ...event, transcript: "敏感正文" } } },
  {
    name: "快照额外字段",
    value: {
      ...detail,
      permissionChange: { ...change, after: { ...change.after, recordingUrl: "/private" } },
    },
  },
  { name: "缺少空历史字段", value: { event } },
  { name: "列表冒充详情", value: [event] },
];

for (const invalid of invalidDetails) {
  test(`拒绝无法核对的历史详情：${invalid.name}`, async (t) => {
    t.mock.method(globalThis, "fetch", async () => response({ ...reply, data: invalid.value }));
    await assert.rejects(
      readAuditDetail(options),
      (error: unknown) => error instanceof MemberInvitationError && error.kind === "contract",
    );
  });
}

for (const status of [401, 403, 404, 503] as const) {
  test(`详情失败${status}保持失败，不自动回退或重复请求`, async (t) => {
    const fetcher = t.mock.method(globalThis, "fetch", async () => failure(status));
    await assert.rejects(
      readAuditDetail(options),
      (error: unknown) =>
        error instanceof MemberInvitationError &&
        error.status === status &&
        !error.message.includes("邀请"),
    );
    assert.equal(fetcher.mock.callCount(), 1);
  });
}

test("机构或事件标识无效时不发送请求", async (t) => {
  const fetcher = t.mock.method(globalThis, "fetch", async () => response());
  await assert.rejects(readAuditDetail({ ...options, orgId: "" }));
  await assert.rejects(readAuditDetail({ ...options, auditId: "../events" }));
  assert.equal(fetcher.mock.callCount(), 0);
});

test("保留已有真实列表分页契约", async (t) => {
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    assert.equal(input, "/api/v1/audit-events?limit=20&cursor=previous-page");
    assert.equal(new Headers(init?.headers).get("X-Organization-ID"), ids.org);
    return response({
      data: [event],
      meta: { ...reply.meta, hasMore: true, nextCursor: "next-page" },
    });
  });
  const actual = await readAuditPage(ids.org, "previous-page", new AbortController().signal);
  assert.equal(actual.meta.nextCursor, "next-page");
  assert.equal(actual.data[0]?.auditId, ids.audit);
});

test("响应标头请求标识不一致时拒绝详情", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    Response.json(reply, {
      headers: { "X-Request-ID": ids.other },
    }),
  );
  await assert.rejects(
    readAuditDetail(options),
    (error: unknown) => error instanceof MemberInvitationError && error.kind === "contract",
  );
});
