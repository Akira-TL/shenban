import assert from "node:assert/strict";
import { test } from "node:test";
import { GrantError, readGrantContext } from "../index.ts";
import { active, configured, contextReply, id, ids, response, target } from "./fixtures.ts";

test("省略机构选择时，政策解析出的机构与当前授权也必须一致", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    response({
      ...contextReply,
      data: {
        ...contextReply.data,
        currentGrant: {
          ...configured,
          orgId: ids.other,
          subject: { ...configured.subject, orgId: ids.other },
        },
      },
    }),
  );
  await assert.rejects(
    readGrantContext({ ...target, orgId: null }),
    (error: unknown) => error instanceof GrantError && error.kind === "contract",
  );
});

test("明确选择新机构时读取同一人的既有配置供核对，不将旧机构授权视为新机构授权", async (t) => {
  const reply = {
    ...contextReply,
    data: {
      policy: {
        ...contextReply.data.policy,
        subject: {
          ...configured.subject,
          orgId: ids.other,
          organizationName: "明确选择的新机构",
          membershipId: id(42),
        },
      },
      currentGrant: active,
    },
  };
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL) => {
    const url = new URL(String(input), "https://local.test");
    assert.equal(url.searchParams.get("orgId"), ids.other);
    return response(reply);
  });
  const result = await readGrantContext({ ...target, orgId: ids.other });
  assert.equal(result.data.policy.subject.orgId, ids.other);
  assert.equal(result.data.currentGrant?.orgId, ids.org);
  assert.equal(result.data.currentGrant?.authorization?.orgId, ids.org);
});

test("新机构上下文仍拒绝错配的孩子、监护人和政策机构", async (t) => {
  const context = {
    ...contextReply,
    data: {
      policy: {
        ...contextReply.data.policy,
        subject: { ...configured.subject, orgId: ids.other, membershipId: id(42) },
      },
      currentGrant: active,
    },
  };
  const fetch = t.mock.method(globalThis, "fetch", async () => response(context));
  for (const field of ["childId", "guardianId"] as const) {
    fetch.mock.mockImplementation(async () =>
      response({
        ...context,
        data: { ...context.data, currentGrant: { ...active, [field]: id(43) } },
      }),
    );
    await assert.rejects(
      readGrantContext({ ...target, orgId: ids.other }),
      (error: unknown) => error instanceof GrantError && error.kind === "contract",
    );
  }
  fetch.mock.mockImplementation(async () => response(contextReply));
  await assert.rejects(
    readGrantContext({ ...target, orgId: ids.other }),
    (error: unknown) => error instanceof GrantError && error.kind === "contract",
  );
});
