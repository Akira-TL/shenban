import assert from "node:assert/strict";
import { test } from "node:test";
import { onboardingReturnPath } from "../src/account/return.ts";

test("报告登录返回校验儿童与精确版本，拒绝重复或混用的报告标识", () => {
  const childId = "019b24cc-47da-722e-8fb9-a064ad68e629";
  const orgId = "bf24fba7-3cd8-4653-af9b-28b8372b08a7";
  const reportVersionId = "8eea1793-e487-445d-b486-8e2d9d8bed44";
  const parent = `/parent/reports?${new URLSearchParams({ childId, reportVersionId })}`;
  const staff = `/therapist/reports?${new URLSearchParams({ orgId, childId, reportVersionId })}`;
  const back = (target: string) =>
    onboardingReturnPath("?" + new URLSearchParams({ next: target }));
  assert.equal(back(parent), parent);
  assert.equal(back(staff), staff);
  assert.equal(back(`${parent}&reportVersionId=${reportVersionId}`), null);
  assert.equal(back(`/parent/reports?reportVersionId=${reportVersionId}`), null);
  assert.equal(back(`${staff}&reportId=${reportVersionId}`), null);
  assert.equal(
    back(`/therapist/reports?childId=${childId}&reportVersionId=${reportVersionId}`),
    null,
  );
});

test("账号登录后可返回本站引导", () => {
  assert.equal(onboardingReturnPath("?next=/onboarding"), "/onboarding");
});

test("成长趋势和音节分析返回保留合法儿童和日期并拒绝歧义", () => {
  const child = "019b24cc-47da-722e-8fb9-a064ad68e629";
  const back = (path: string) => onboardingReturnPath(`?next=${encodeURIComponent(path)}`);
  for (const page of ["/parent/trends", "/parent/analysis"]) {
    const target = `${page}?childId=${child}&start=2026-12-01&end=2026-12-03`;
    assert.equal(back(target), target);
    assert.equal(back(page), page);
    for (const path of [
      target + "&end=2026-12-03",
      target + "&nickname=小星",
      target.replace("2026-12-01", "2026-02-30"),
      target.replace("2026-12-01", "2026-12-04"),
      `${page}?childId=${child}&start=2026-12-01`,
      target.replace("/parent/", "/parent/../parent/"),
    ])
      assert.equal(back(path), null, path);
  }
});

test("成长报告返回只保留儿童和明确的家庭周", () => {
  const child = "019b24cc-47da-722e-8fb9-a064ad68e629";
  const page = "/parent/reports";
  const target = `${page}?childId=${child}&week=previous`;
  const back = (path: string) => onboardingReturnPath(`?next=${encodeURIComponent(path)}`);
  assert.equal(back(target), target);
  assert.equal(back(page), page);
  for (const path of [
    `${target}&week=current`,
    `${page}?childId=invalid`,
    `${page}?week=all`,
    `${target}&source=H01`,
    `//example.invalid${page}`,
  ])
    assert.equal(back(path), null, path);
});

test("只传回引导中已经选定的角色", () => {
  assert.equal(onboardingReturnPath("?next=/onboarding&role=child"), "/onboarding?role=child");
  assert.equal(
    onboardingReturnPath("?next=/onboarding&role=guardian"),
    "/onboarding?role=guardian",
  );
  assert.equal(
    onboardingReturnPath("?role=therapist&next=%2Fonboarding"),
    "/onboarding?role=therapist",
  );
});

test("外站、协议地址和含用户信息的地址均不能作为返回目标", () => {
  const targets = [
    "https://example.com/onboarding",
    "http://127.0.0.1:8765/onboarding",
    "//example.com/onboarding",
    "//user:password@example.com/onboarding",
    "https://user:password@localhost/onboarding",
    "javascript:alert(1)",
    "data:text/html,example",
    "\\\\example.com\\onboarding",
    "/\\example.com/onboarding",
    "/onboarding/../account",
    "/onboarding/",
    "/onboarding?nickname=小星",
    "/onboarding#credential=secret",
    "/onboarding\r\nhttps://example.com",
    "/onboarding\u0000",
    " /onboarding",
    "%2Fonboarding",
  ];
  for (const target of targets) {
    assert.equal(onboardingReturnPath(`?next=${encodeURIComponent(target)}`), null, target);
  }
});

test("不接受重复参数、未经允许的角色或敏感资料", () => {
  const queries = [
    "",
    "?role=guardian",
    "?next=",
    "?next=/onboarding&next=/onboarding",
    "?next=/onboarding&next=//example.com",
    "?next=/onboarding&n%65xt=/onboarding",
    "?next=/onboarding&role=guardian&role=guardian",
    "?next=/onboarding&role=",
    "?next=/onboarding&role=admin",
    "?next=/onboarding&role=collaborator",
    "?next=/onboarding&role=Guardian",
    "?next=/onboarding&role=guardian%26credential%3Dsecret",
    "?next=/onboarding&credential=secret",
    "?next=/onboarding&sessionId=secret",
    "?next=/onboarding&userId=private",
    "?next=/onboarding&nickname=小星&ageYears=6",
    "?next=/onboarding&redirect=/account",
    "?next=/onboarding&role=guardian&verificationRef=private",
  ];
  for (const query of queries) assert.equal(onboardingReturnPath(query), null, query);
});

test("孩子管理及新增后的返回仅接受固定站内目标", () => {
  assert.equal(onboardingReturnPath("?next=/children"), "/children");
  assert.equal(
    onboardingReturnPath("?next=/onboarding&role=child&returnTo=children"),
    "/onboarding?role=child&returnTo=children",
  );
});

test("管理返回不接收额外资料或任意跳转地址", () => {
  for (const query of [
    "?next=/children&role=guardian",
    "?next=/children&childId=private",
    "?next=/onboarding&returnTo=https://example.com",
    "?next=/onboarding&returnTo=children&returnTo=children",
    "?next=/children&next=/onboarding",
    "?next=/children/",
    "?next=/children?nickname=private",
  ]) {
    assert.equal(onboardingReturnPath(query), null, query);
  }
});

test("成员与接受邀请仅可返回固定页面，不携带邀请或身份材料", () => {
  assert.equal(onboardingReturnPath("?next=%2Fteam"), "/team");
  assert.equal(onboardingReturnPath("?next=%2Finvitations%2Faccept"), "/invitations/accept");
  for (const query of [
    "?next=/team&orgId=private",
    "?next=/invitations/accept&token=secret",
    "?next=/invitations/accept&identityProofRef=secret",
    "?next=/team&next=/team",
    "?next=%2Finvitations%2Faccept%23token%3Dsecret",
  ])
    assert.equal(onboardingReturnPath(query), null, query);
});

test("家长首页返回只接受精确路径和单个有效儿童标识", () => {
  const childId = "b22c1a20-869c-4b7e-8d73-50c4fe28499e";
  const target = `/parent?childId=${childId}`;
  const search = (path: string) => "?" + new URLSearchParams({ next: path });
  assert.equal(onboardingReturnPath(search("/parent")), "/parent");
  assert.equal(onboardingReturnPath(search(target)), target);

  for (const path of [
    "/parent/",
    "/%70arent",
    "/parent/me/..",
    "/parent#home",
    "/parent?childId=invalid",
    `/parent?%63hildId=${childId}`,
    `${target}&childId=${childId}`,
    `${target}&role=guardian`,
    `${target}&credential=private`,
    "//example.com/parent",
    "https://example.com/parent",
  ]) {
    assert.equal(onboardingReturnPath(search(path)), null, path);
  }
  for (const extra of [
    "&next=/parent",
    "&n%65xt=/parent",
    "&role=guardian",
    "&sessionId=private",
  ]) {
    assert.equal(onboardingReturnPath(search(target) + extra), null, extra);
  }
});

test("家长我的返回只保留本站页面及一个合法儿童标识", () => {
  const childId = "b22c1a20-869c-4b7e-8d73-50c4fe28499e";
  const search = (target: string) => "?" + new URLSearchParams({ next: target });
  for (const target of ["/parent/me", `/parent/me?childId=${childId}`]) {
    assert.equal(onboardingReturnPath(search(target)), target);
  }
  for (const target of [
    `/parent/me?childId=${childId}&childId=${childId}`,
    "/parent/me?childId=other",
    "/parent/me?orgId=other",
    "/parent/me#childId=other",
    "/parent/me/extra",
    "//example.com/parent/me",
    "https://example.com/parent/me",
  ]) {
    assert.equal(onboardingReturnPath(search(target)), null);
  }
  assert.equal(onboardingReturnPath(search("/parent/me") + "&role=guardian"), null);
});

test("计划工作区返回只接收明确的本站页面及儿童和机构标识", () => {
  const child = "b22c1a20-869c-4b7e-8d73-50c4fe28499e";
  const org = "bf24fba7-3cd8-4653-af9b-28b8372b08a7";
  const version = "8eea1793-e487-445d-b486-8e2d9d8bed44";
  const search = (target: string) => "?" + new URLSearchParams({ next: target });
  for (const target of [
    `/parent/training?childId=${child}`,
    `/parent/training?childId=${child}&planVersionId=${version}`,
    "/parent/messages",
    "/training",
    "/therapist",
    `/therapist/children?orgId=${org}`,
    `/therapist/plans?childId=${child}&orgId=${org}`,
    `/therapist/plans?childId=${child}&orgId=${org}&planVersionId=${version}`,
  ])
    assert.equal(onboardingReturnPath(search(target)), target);
  for (const target of [
    `/parent/training?orgId=${org}`,
    `/parent/training?planVersionId=${version}`,
    `/parent/training?childId=${child}&planVersionId=${version}&planVersionId=${version}`,
    `/parent/messages?planVersionId=${version}`,
    `/therapist/children?childId=${child}&planVersionId=${version}`,
    `/therapist/plans?orgId=${org}&orgId=${org}`,
    "/therapist/plans?childId=non-uuid",
    "/therapist/plans?role=therapist",
    "/therapist/plans#token=test",
    "/therapist/extra",
    "//example.com/therapist",
  ])
    assert.equal(onboardingReturnPath(search(target)), null);
});

test("评估任务回跳只能携带完整且唯一的机构、儿童和任务标识", () => {
  const childId = "b22c1a20-869c-4b7e-8d73-50c4fe28499e";
  const orgId = "bf24fba7-3cd8-4653-af9b-28b8372b08a7";
  const assessmentId = "8eea1793-e487-445d-b486-8e2d9d8bed44";
  const list = `/therapist/assessments?${new URLSearchParams({ childId, orgId })}`;
  const task = `/therapist/assessments/task?${new URLSearchParams({ childId, orgId, assessmentId })}`;
  const back = (path: string) => onboardingReturnPath("?" + new URLSearchParams({ next: path }));
  assert.equal(back(list), list);
  assert.equal(back(task), task);
  assert.equal(back(`${list}&assessmentId=${assessmentId}`), null);
  assert.equal(back(task.replace(`&orgId=${orgId}`, "")), null);
  assert.equal(back(`${task}&childId=${childId}`), null);
  assert.equal(back(`${task}#details`), null);
});
