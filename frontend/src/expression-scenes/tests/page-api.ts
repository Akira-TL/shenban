import assert from "node:assert/strict";
import { createInterface } from "node:readline";
import { restoreSession } from "../../account/api.ts";
import { confirmDraft, revise } from "../../state.ts";
import { writeScene } from "../client.ts";
import { booksPath, sceneContent, sceneScope, type SceneScope } from "../contracts.ts";
import { SceneWorkspace } from "../workspace.ts";

const [childId, otherId] = process.argv.slice(2);
assert.ok(childId && otherId);
const lines = createInterface({ input: process.stdin });
const replies = lines[Symbol.asyncIterator]();
const writes: string[] = [];
let loseCreate = false;
let loseExpression = false;
let checkedExpression = 0;
let pauseList = false;
let unblock = () => {};
let arrived = () => {};
const paused = new Promise<void>((resolve) => {
  unblock = resolve;
});
const started = new Promise<void>((resolve) => {
  arrived = resolve;
});

globalThis.fetch = async (url, init = {}) => {
  const headers = new Headers(init.headers);
  const method = init.method ?? "GET";
  const path = String(url);
  const key = headers.get("Idempotency-Key");
  if (method !== "GET") {
    assert.ok(key);
    writes.push(key);
  }
  process.stdout.write(
    JSON.stringify({
      method,
      path,
      csrf: headers.get("X-CSRF-Token"),
      key,
      body: init.body ?? null,
    }) + "\n",
  );
  const line = await replies.next();
  assert.ok(!line.done);
  const value: unknown = JSON.parse(line.value);
  assert.ok(
    value &&
      typeof value === "object" &&
      "status" in value &&
      typeof value.status === "number" &&
      "body" in value &&
      typeof value.body === "string" &&
      "requestId" in value &&
      typeof value.requestId === "string",
  );
  if (pauseList && method === "GET" && path.endsWith("/scenes")) {
    pauseList = false;
    arrived();
    await paused;
  }
  if (loseCreate && method === "POST" && value.status === 201) {
    loseCreate = false;
    throw new Error("本用例在真实提交后丢弃返回连接");
  }
  if (
    loseExpression &&
    method === "POST" &&
    path.endsWith("/expression-sessions") &&
    value.status === 201
  ) {
    loseExpression = false;
    throw new Error("真实表达创建成功后中断应答");
  }
  if (method === "GET" && path.includes("/expression-session-operations/")) checkedExpression++;
  return new Response(value.status === 204 ? null : value.body, {
    status: value.status,
    headers: {
      "Content-Type": "application/json",
      "X-Request-ID": value.requestId,
    },
  });
};

let scope: SceneScope | null = { childId: null };
const workspace = new SceneWorkspace(
  () => scope,
  () => {},
);
await workspace.bind();
assert.deepEqual(
  workspace.scenes.map((item) => item.name),
  ["日常交流", "在学校", "在家里", "去购物", "去医院", "在公园", "乘坐交通", "就餐"],
);
assert.equal(workspace.canManage, false);
assert.deepEqual(workspace.basic, ["我想喝水", "我想休息", "请帮帮我", "我不舒服"]);
const school = workspace.scenes[1];
assert.ok(school);
workspace.open();
workspace.select(school.sceneId);
workspace.cancel();
assert.equal(workspace.active?.name, "日常交流");
workspace.open();
workspace.select(school.sceneId);
workspace.edit("delete");
assert.equal(workspace.panel, "choose");
workspace.use();
const schoolPhrase = await workspace.usePhrase("请再说一次");
assert.deepEqual(schoolPhrase, {
  screen: "review",
  text: "请再说一次",
  source: "phrase",
  sceneId: school.sceneId,
});
assert.equal(writes.length, 0);

scope = sceneScope("?childId=" + childId, true);
assert.equal(booksPath(scope), "/books?childId=" + childId);
assert.equal(booksPath(sceneScope("?childId=" + otherId, false)), null);
await workspace.bind();
assert.equal(workspace.canManage, true);
workspace.open();
workspace.edit("create");
workspace.input("取消的场景", "不保存这句");
workspace.cancel();
assert.equal(writes.length, 0);
workspace.edit("create");
workspace.input("   ", "我想读书");
await workspace.save();
assert.match(workspace.notice, /1 至 12/);
workspace.input("阅读角", "请帮我找书\n请一起读");
loseCreate = true;
await workspace.save();
assert.ok(workspace.pending);
workspace.cancel();
workspace.open();
await workspace.save();
assert.equal(writes.length, 2);
assert.equal(writes[0], writes[1]);
const custom = workspace.chosen;
assert.ok(custom?.source === "custom" && custom.childId === childId);
assert.equal(workspace.scenes.length, 9);
assert.equal(workspace.active?.name, "日常交流");
workspace.use();
loseExpression = true;
const selected = await workspace.usePhrase("请帮我找书");
assert.ok(selected?.screen === "review" && selected.sceneId === custom.sceneId);
assert.match(selected.expressionSessionId ?? "", /^[0-9a-f-]{36}$/);
assert.equal(checkedExpression, 1);
assert.equal(writes.length, 3);
assert.equal(revise(confirmDraft(selected)).sceneId, custom.sceneId);
assert.equal(revise(confirmDraft(selected)).expressionSessionId, selected.expressionSessionId);
workspace.open();
workspace.edit("update");
workspace.input("我的阅读角", "我想再读一页");
const identity = await restoreSession(new AbortController().signal);
await writeScene(
  childId,
  { kind: "update", base: custom, content: { name: "另一处修改", phrases: ["我们读书吧"] } },
  crypto.randomUUID(),
  { userId: identity.data.userId, csrfToken: identity.meta.csrfToken },
  new AbortController().signal,
);
await workspace.save();
assert.equal(workspace.conflict, true);
assert.equal(workspace.lines, "我想再读一页");
await workspace.reviewConflict();
assert.equal(workspace.base?.name, "另一处修改");
await workspace.save();
assert.equal(workspace.chosen?.revision, 3);
workspace.edit("delete");
workspace.cancel();
assert.equal(workspace.scenes.length, 9);
workspace.edit("delete");
await workspace.save();
assert.equal(workspace.scenes.length, 8);
assert.equal(workspace.active?.name, "日常交流");

workspace.edit("create");
workspace.input("隐私测试", "这句只属第一个工作区");
await workspace.save();
workspace.use();
pauseList = true;
const late = workspace.usePhrase("这句只属第一个工作区");
await started;
scope = { childId: otherId };
await workspace.bind();
assert.match(workspace.notice, /当前账号无法使用/);
assert.equal(workspace.scenes.length, 0);
assert.equal(workspace.canManage, false);
unblock();
assert.equal(await late, null);
assert.equal(workspace.active, undefined);
assert.equal(workspace.name, "");
assert.equal(sceneScope("?childId=" + childId, false), null);
assert.throws(() => sceneContent("长".repeat(13), "短语", []));
assert.throws(() => sceneContent("边界", "字".repeat(31), []));
assert.throws(() => sceneContent("边界", "一\n二\n三\n四\n五", []));
assert.deepEqual(sceneContent("🌟".repeat(12), "星".repeat(30), []).phrases, ["星".repeat(30)]);
lines.close();
process.exit(0);
