import assert from "node:assert/strict";
import test from "node:test";
import { parseRecipientLink, recipientLink } from "./recipient.ts";
import type { RecipientTarget } from "./recipient.ts";

const origin = "https://shengban.example";
const person = "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA";
const organization = "BBBBBBBB-BBBB-4BBB-8BBB-BBBBBBBBBBBB";
const personLink = `${origin}/family?subjectType=person&subjectId=${person}&orgId=${organization}`;

test("同源真人链接规范化对象标识，链接中的孩子仅校验而不进入目标", () => {
  const expected = {
    subjectType: "person",
    subjectId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    orgId: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
  };
  for (const child of [
    "CCCCCCCC-CCCC-4CCC-8CCC-CCCCCCCCCCCC",
    "DDDDDDDD-DDDD-4DDD-8DDD-DDDDDDDDDDDD",
  ]) {
    assert.deepEqual(
      parseRecipientLink(
        `${origin}/family?subjectType=person&subjectId=${person}&orgId=${organization}&childId=${child}`,
        origin,
      ),
      expected,
    );
  }
});

test("机构链接允许空机构或绑定自身，同源HTTP同样可用", () => {
  const site = "http://shengban.example:8080";
  const link = `${site}/family?subjectType=organization&subjectId=${organization}`;
  const expected = {
    subjectType: "organization",
    subjectId: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    orgId: null,
  };
  assert.deepEqual(parseRecipientLink(link, site), expected);
  assert.deepEqual(parseRecipientLink(`${link}&orgId=`, site), expected);
  assert.deepEqual(parseRecipientLink(`${link}&orgId=${organization}`, site), {
    ...expected,
    orgId: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
  });
  assert.throws(() => parseRecipientLink(`${link}&orgId=${person}`, site));
});

test("外域、不同协议端口及错误路由不能作为本页协同对象", () => {
  for (const link of [
    personLink.replace(origin, "https://other.example"),
    personLink.replace(origin, "https://shengban.example.other.example"),
    personLink.replace(origin, "http://shengban.example"),
    personLink.replace(origin, "https://shengban.example:8443"),
    personLink.replace("/family?", "/children?"),
    personLink.replace("/family?", "/family/?"),
    personLink.replace("/family?", "/else/../family?"),
    personLink.replace("/family?", "/%66amily?"),
    personLink.replace("https:", "javascript:"),
  ])
    assert.throws(() => parseRecipientLink(link, origin), link);
});

test("含用户信息、密码、片段或空片段的链接一律拒绝", () => {
  for (const link of [
    personLink.replace("https://", "https://user:password@"),
    personLink.replace("https://", "https://@"),
    `${personLink}#details`,
    `${personLink}#`,
    personLink.replace("/family?", "/fa\nmily?"),
    personLink.replace("/family?", "\\family?"),
  ])
    assert.throws(() => parseRecipientLink(link, origin));
});

test("重复参数及角色权限令牌注入均拒绝，包括编码后重名", () => {
  for (const suffix of [
    "&subjectType=person",
    `&subjectId=${person}`,
    `&orgId=${organization}`,
    `&childId=${person}&childId=${person}`,
    `&%73ubjectId=${person}`,
    "&role=admin",
    "&scopes=audio.read",
    "&token=never-authorize",
  ])
    assert.throws(() => parseRecipientLink(`${personLink}${suffix}`, origin));
});

test("坏标识和不完整真人绑定不能解析或生成有效对象链接", () => {
  for (const link of [
    `${origin}/family?subjectType=person&subjectId=${person}`,
    `${origin}/family?subjectType=person&subjectId=${person}&orgId=`,
    personLink.replace(person, "bad-subject"),
    personLink.replace(organization, "bad-organization"),
    `${personLink}&childId=bad-child`,
    personLink.replace("subjectType=person", "subjectType=guardian"),
  ])
    assert.throws(() => parseRecipientLink(link, origin));
  const invalidTargets: readonly RecipientTarget[] = [
    { subjectType: "person", subjectId: person, orgId: null },
    { subjectType: "person", subjectId: person, orgId: "" },
    { subjectType: "organization", subjectId: organization, orgId: person },
    { subjectType: "organization", subjectId: "bad-subject", orgId: null },
  ];
  for (const target of invalidTargets) assert.throws(() => recipientLink(target, origin));
});

test("生成器拒绝带用户信息、查询、片段或非根路径的站点地址", () => {
  const target: RecipientTarget = {
    subjectType: "organization",
    subjectId: organization,
    orgId: null,
  };
  for (const site of [
    "ftp://shengban.example",
    "https://user:password@shengban.example",
    "https://@shengban.example",
    `${origin}?token=secret`,
    `${origin}#`,
    `${origin}/other`,
  ])
    assert.throws(() => recipientLink(target, site));
});

test("生成规范小写同源链接，只包含对象与明确机构信息", () => {
  assert.equal(
    recipientLink(
      { subjectType: "person", subjectId: person, orgId: organization },
      "HTTPS://SHENGBAN.EXAMPLE:443/",
    ),
    "https://shengban.example/family?subjectType=person" +
      "&subjectId=aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" +
      "&orgId=bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
  );
  assert.equal(
    recipientLink({ subjectType: "organization", subjectId: organization, orgId: null }, origin),
    "https://shengban.example/family?subjectType=organization&subjectId=bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
  );
});
