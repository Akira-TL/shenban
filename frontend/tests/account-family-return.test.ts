import assert from "node:assert/strict";
import { test } from "node:test";
import { onboardingReturnPath } from "../src/account/return.ts";

const child = "11111111-1111-4111-8111-111111111111";
const subject = "22222222-2222-4222-8222-222222222222";
const search = (path: string) => `?next=${encodeURIComponent(path)}`;

test("家庭授权返回只保留固定路径和有效资源选择", () => {
  for (const path of [
    "/family",
    `/family?childId=${child}`,
    `/family?childId=${child}&subjectType=person&subjectId=${subject}&orgId=${subject}`,
  ])
    assert.equal(onboardingReturnPath(search(path)), path);
});

test("拒绝外域、权限注入、重复选择和不完整对象", () => {
  for (const path of [
    "//external.invalid/family",
    "https://external.invalid/family",
    "/family#secret",
    "/family/../team",
    `/family?childId=${child}&childId=${child}`,
    "/family?role=admin",
    `/family?subjectType=person&subjectId=${subject}`,
    "/family?childId=invalid",
  ])
    assert.equal(onboardingReturnPath(search(path)), null);
});
