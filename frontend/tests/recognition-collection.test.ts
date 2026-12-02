import assert from "node:assert/strict";
import { test } from "node:test";
import { profileState, readCollectionProfile } from "../src/recognition-collection/profile.ts";
import {
  collectionOrigin,
  openCollectionProfile,
  profileFromAdaptation,
  returnToCollectionSource,
} from "../src/recognition-collection/routes.ts";

const id = (suffix: number) => `00000000-0000-4000-8000-${String(suffix).padStart(12, "0")}`;
const childId = id(1);
const summary = {
  childId,
  profileId: id(2),
  version: 3,
  modelVersionId: "personal-v3",
  status: "ready",
  active: true,
  revision: 4,
};

function reply(data: object | null, revision: number | null) {
  const meta = {
    requestId: id(3),
    serverTime: "2026-12-03T09:00:00Z",
    revision,
    nextCursor: null,
    hasMore: false,
    operationId: null,
  };
  return Response.json({ data, meta }, { headers: { "X-Request-ID": meta.requestId } });
}

test("同一儿童的档案可以读取实际版本，家长返回的私人来源字段不会进入页面状态", async (t) => {
  const guardianProfile = {
    ...summary,
    active: false,
    activeVersion: 2,
    sourceSampleIds: [id(4)],
    consentId: id(5),
    canEnable: true,
    verifiedAt: "2026-12-03T08:00:00Z",
    unavailableReason: null,
  };
  t.mock.method(globalThis, "fetch", async (path: string, request: RequestInit) => {
    assert.equal(path, `/api/v1/children/${childId}/recognition-profile`);
    assert.equal(request.method ?? "GET", "GET");
    return reply(guardianProfile, 4);
  });
  assert.deepEqual(await readCollectionProfile(childId, new AbortController().signal), {
    profileId: id(2),
    version: 3,
    status: "ready",
    activeVersion: 2,
  });
});

test("区分使用中、停用、候选、无档案及失权，停用仍保留实际版本", async (t) => {
  const responses = [
    reply(summary, 4),
    reply({ ...summary, status: "disabled", active: false }, 4),
    reply({ ...summary, active: false }, 4),
    reply(null, null),
    reply({ ...summary, status: "revoked", active: false }, 4),
  ];
  t.mock.method(globalThis, "fetch", async () => responses.shift());
  const signal = new AbortController().signal;
  for (const expected of [
    { status: "active", version: 3 },
    { status: "disabled", version: 3 },
    { status: "candidate", version: 3 },
    { status: "missing" },
    { status: "unavailable" },
  ]) {
    assert.deepEqual(profileState(await readCollectionProfile(childId, signal)), expected);
  }
});

test("拒绝其他儿童的档案、与回执不符的版本以及矛盾的启用状态", async (t) => {
  const responses = [
    reply({ ...summary, childId: id(9) }, 4),
    reply(summary, 5),
    reply({ ...summary, activeVersion: 2 }, 4),
  ];
  t.mock.method(globalThis, "fetch", async () => responses.shift());
  const signal = new AbortController().signal;
  for (let index = 0; index < 3; index++) {
    await assert.rejects(readCollectionProfile(childId, signal));
  }
});

test("查看档案后可以回到同一适配任务，家长来源仍返回原儿童的管理页", (t) => {
  const jobUrl = new URL("https://shenban.test/recognition-collection");
  jobUrl.search = new URLSearchParams({
    childId,
    source: "H07",
    view: "adaptation",
    collectionId: id(6),
    jobId: id(7),
  }).toString();
  const before = { collectionPlanFor: childId, collectionFrom: "samples" };
  let current: { state: object; url: URL } = { state: before, url: jobUrl };
  const browserHistory = {
    get state() {
      return current.state;
    },
    pushState(state: object, _title: string, url: URL) {
      current = { state, url };
    },
    back() {
      current = { state: before, url: jobUrl };
    },
  };
  const browserLocation = {
    get href() {
      return current.url.href;
    },
    get search() {
      return current.url.search;
    },
    replace(path: string) {
      current.url = new URL(path, current.url);
    },
  };
  Object.defineProperties(globalThis, {
    history: { configurable: true, value: browserHistory },
    location: { configurable: true, value: browserLocation },
  });
  t.after(() => {
    Reflect.deleteProperty(globalThis, "history");
    Reflect.deleteProperty(globalThis, "location");
  });

  openCollectionProfile(childId);
  assert.equal(current.url.search, `?childId=${childId}&source=H07&view=profile`);
  assert.equal(profileFromAdaptation(childId), true);
  assert.equal(profileFromAdaptation(id(8)), false);

  history.back();
  assert.equal(current.url.href, jobUrl.href);
  assert.equal(collectionOrigin(childId), "samples");
  returnToCollectionSource(childId, true);
  assert.equal(
    current.url.pathname + current.url.search,
    `/recognition-profile?childId=${childId}`,
  );
});
