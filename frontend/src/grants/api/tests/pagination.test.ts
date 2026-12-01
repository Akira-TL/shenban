import assert from "node:assert/strict";
import { test } from "node:test";
import { GrantError, listGrants, readGrantOperation, readGrantPage } from "../index.ts";
import type { GrantView } from "../index.ts";
import { configured, id, ids, metadata, operationReply, response, target } from "./fixtures.ts";

function grant(index: number): GrantView {
  return {
    ...configured,
    grantId: id(index + 100),
    subjectId: id(index + 200),
    subject: { ...configured.subject, subjectId: id(index + 200) },
  };
}

test("默认仅读取20条的一个分页，完整读取显式追到hasMore=false", async (t) => {
  const first = Array.from({ length: 20 }, (_, index) => grant(index));
  const second = [grant(20)];
  const paths: string[] = [];
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL) => {
    const path = String(input);
    paths.push(path);
    return path.endsWith("cursor=page-2")
      ? response({ data: second, meta: metadata })
      : response({ data: first, meta: { ...metadata, nextCursor: "page-2", hasMore: true } });
  });
  const page = await readGrantPage({ childId: ids.child });
  assert.equal(page.data.length, 20);
  assert.equal(page.meta.hasMore, true);
  const all = await listGrants({ childId: ids.child, expectedGuardianId: ids.guardian });
  assert.equal(all.data.length, 21);
  assert.equal(all.meta.hasMore, false);
  assert.equal(paths[0], `/api/v1/children/${ids.child}/grants?limit=20`);
  assert.match(paths.at(-1) ?? "", /cursor=page-2$/);
});

test("重复grantId不能跨页合并为一份完整结果", async (t) => {
  let first = true;
  t.mock.method(globalThis, "fetch", async () => {
    const more = first;
    first = false;
    return response({
      data: [configured],
      meta: { ...metadata, hasMore: more, nextCursor: more ? "next" : null },
    });
  });
  await assert.rejects(
    listGrants({ childId: ids.child }),
    (error: unknown) => error instanceof GrantError && error.kind === "contract",
  );
});

test("游标循环不无限读取，也不把已取部分返回为完整授权", async (t) => {
  let index = 0;
  const fetcher = t.mock.method(globalThis, "fetch", async () => {
    const current = index++;
    return response({
      data: [grant(current)],
      meta: { ...metadata, hasMore: true, nextCursor: current === 1 ? "cursor-b" : "cursor-a" },
    });
  });
  await assert.rejects(
    listGrants({ childId: ids.child }),
    (error: unknown) => error instanceof GrantError && error.kind === "contract",
  );
  assert.equal(fetcher.mock.callCount(), 3);
});

test("当前分页不能返回相同游标或重复授权", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    response({ data: [configured], meta: { ...metadata, hasMore: true, nextCursor: "same" } }),
  );
  await assert.rejects(readGrantPage({ childId: ids.child, cursor: "same" }));
});

test("错误儿童和错误监护账号不能混入授权列表", async (t) => {
  t.mock.method(globalThis, "fetch", async () => response({ data: [configured], meta: metadata }));
  await assert.rejects(readGrantPage({ childId: ids.other }));
  await assert.rejects(readGrantPage({ childId: ids.child, expectedGuardianId: ids.other }));
});

test("最大分页允许100，非法分页参数不发送请求", async (t) => {
  const fetcher = t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL) => {
    assert.match(String(input), /limit=100$/);
    return response({ data: [], meta: metadata });
  });
  await readGrantPage({ childId: ids.child, limit: 100 });
  for (const limit of [0, 101, 1.5, Number.NaN])
    await assert.rejects(readGrantPage({ childId: ids.child, limit }));
  await assert.rejects(readGrantPage({ childId: ids.child, cursor: "" }));
  assert.equal(fetcher.mock.callCount(), 1);
});

test("同一提交UUID可分别查询不同对象，不建立仅按提交键索引的客户端缓存", async (t) => {
  const other: GrantView = {
    ...configured,
    grantId: ids.other,
    subjectId: ids.other,
    subject: { ...configured.subject, subjectId: ids.other },
  };
  const fetcher = t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL) =>
    response(operationReply(String(input).endsWith(`subjectId=${ids.other}`) ? other : configured)),
  );
  const first = await readGrantOperation({ ...target, operationId: ids.operation });
  const second = await readGrantOperation({
    ...target,
    subjectId: ids.other,
    operationId: ids.operation,
  });
  assert.equal(first.data.result.subjectId, ids.subject);
  assert.equal(second.data.result.subjectId, ids.other);
  assert.equal(fetcher.mock.callCount(), 2);
});
