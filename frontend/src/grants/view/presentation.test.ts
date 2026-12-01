import assert from "node:assert/strict";
import test from "node:test";
import type { Consent, GrantView } from "./contracts.ts";
import {
  consentStatus,
  familyDate,
  grantAvailable,
  grantStatus,
  sensitiveState,
} from "./presentation.ts";

function grant(overrides: Partial<GrantView> = {}): GrantView {
  const configuration = {
    scopes: ["report.read"],
    purposes: ["service"],
    consentId: "service-consent",
    purposeConsents: [
      { purpose: "service", consentId: "service-consent", policyVersion: "test-policy" },
    ],
    expiresAt: "2030-02-01T16:00:00Z",
    orgId: "organization",
  } as const;
  return {
    ...configuration,
    grantId: "grant",
    childId: "child",
    guardianId: "guardian",
    subjectType: "person",
    subjectId: "subject",
    subject: {
      subjectType: "person",
      subjectId: "subject",
      displayName: "边界测试对象",
      orgId: "organization",
      organizationName: "边界测试机构",
      role: "therapist",
      membershipId: "membership",
      membershipRevision: 1,
    },
    authorization: configuration,
    status: "active",
    effectiveStatus: "active",
    effectiveScopes: ["report.read"],
    effectivePurposes: ["service"],
    needsConfirmation: false,
    revision: 1,
    grantVersion: 1,
    policyVersion: "test-policy",
    createdAt: "2030-01-01T00:00:00Z",
    updatedAt: "2030-01-01T00:00:00Z",
    dataOrigin: "synthetic",
    ...overrides,
  };
}

test("受阻的启用记录不能显示当前可访问或原音开启", () => {
  const base = grant();
  const blocked = grant({
    scopes: ["report.read", "audio.read"],
    authorization: { ...base.authorization!, scopes: ["report.read", "audio.read"] },
    effectiveStatus: "blocked",
    effectiveScopes: [],
    effectivePurposes: [],
  });
  assert.equal(grantAvailable(blocked), false);
  assert.equal(grantStatus(blocked).text, "当前不可访问");
  assert.equal(sensitiveState(blocked, "audio.read"), "当前不可用");
});

test("新增配置中的原音与模型改进在确认前只能显示待确认", () => {
  const pending = grant({
    scopes: ["report.read", "audio.read"],
    purposes: ["service", "model_improvement"],
    needsConfirmation: true,
  });
  assert.equal(grantAvailable(pending), true);
  assert.equal(sensitiveState(pending, "audio.read"), "待确认");
  assert.equal(sensitiveState(pending, "model_improvement"), "待确认");
  assert.equal(sensitiveState(pending, "voice_synthesis"), "关闭");
});

test("没有确认授权或必要服务用途时不能显示为可访问", () => {
  assert.equal(grantAvailable(grant({ authorization: null })), false);
  assert.equal(grantAvailable(grant({ effectiveScopes: [] })), false);
  assert.equal(grantAvailable(grant({ effectivePurposes: ["recognition_adaptation"] })), false);
});

test("保存配置与到期撤回记录不被当作已启用", () => {
  const configured = grant({
    authorization: null,
    status: "configured",
    effectiveStatus: "configured",
    effectiveScopes: [],
    effectivePurposes: [],
    needsConfirmation: true,
  });
  assert.equal(grantAvailable(configured), false);
  assert.equal(grantStatus(configured).text, "已配置 · 未启用");
  assert.equal(sensitiveState(configured, "audio.read"), "关闭");
  assert.equal(sensitiveState(configured, "voice_synthesis"), "关闭");
  assert.equal(sensitiveState(configured, "model_improvement"), "关闭");
  for (const status of ["expired", "revoked"] as const) {
    const inactive = grant({
      ...configured,
      status,
      effectiveStatus: status,
      needsConfirmation: false,
    });
    assert.equal(grantAvailable(inactive), false);
    assert.equal(grantStatus(inactive).text, status === "expired" ? "已到期" : "已撤回");
  }
});

test("家庭日期将当地次日零点的排他截止显示为前一有效日期", () => {
  assert.equal(familyDate("2030-01-01T16:00:00Z", true, "Asia/Shanghai"), "2030-01-01");
  assert.equal(familyDate("2030-01-01T16:00:00Z", false, "Asia/Shanghai"), "2030-01-02 00:00");
  assert.equal(familyDate("not-a-date", true, "Asia/Shanghai"), "期限待核对");
});

test("非默认家庭时区的日界线按该家庭计算，日内截止显示实际时间", () => {
  assert.equal(familyDate("2030-01-01T23:00:00Z", true, "Europe/Paris"), "2030-01-01");
  assert.equal(familyDate("2030-07-01T22:00:00Z", true, "Europe/Paris"), "2030-07-01");
  assert.equal(familyDate("2030-01-01T16:00:00Z", true, "Europe/Paris"), "2030-01-01 17:00");
});

test("零点后一微秒属于新一天，前一微秒保留实际日期和精确时刻", () => {
  assert.equal(familyDate("2030-01-01T23:00:00.000000Z", true, "Europe/Paris"), "2030-01-01");
  assert.equal(
    familyDate("2030-01-01T23:00:00.000001Z", true, "Europe/Paris"),
    "2030-01-02 00:00:00.000001",
  );
  assert.equal(
    familyDate("2030-01-01T22:59:59.999999Z", true, "Europe/Paris"),
    "2030-01-01 23:59:59.999999",
  );
  assert.equal(
    familyDate("2030-01-02T00:00:00.000001+01:00", true, "Europe/Paris"),
    "2030-01-02 00:00:00.000001",
  );
});

test("未核对家庭时区或时间缺少偏移时不推断浏览器时区", () => {
  assert.equal(familyDate("2030-01-01T16:00:00Z", true, null), "家庭时区待核对");
  assert.equal(familyDate("2030-01-01T16:00:00Z", true, "No/Such_Zone"), "期限待核对");
  assert.equal(familyDate("2030-01-01T17:00:00", true, "Europe/Paris"), "期限待核对");
});

test("用途同意在截止时刻即显示到期，缺少可靠时间不显示有效", () => {
  const consent: Consent = {
    consentId: "consent",
    childId: "child",
    guardianId: "guardian",
    purpose: "service",
    policyVersion: "test-policy",
    evidenceRef: "test-evidence",
    grantedAt: "2030-01-01T00:00:00Z",
    expiresAt: "2030-01-01T16:00:00Z",
    revokedAt: null,
    revision: 1,
    createdAt: "2030-01-01T00:00:00Z",
    updatedAt: "2030-01-01T00:00:00Z",
    createdBy: "guardian",
    dataOrigin: "synthetic",
  };
  assert.equal(consentStatus(consent, "2030-01-01T15:59:59.999Z"), "已同意");
  assert.equal(consentStatus(consent, "2030-01-01T16:00:00Z"), "已到期");
  assert.equal(consentStatus(consent, "unknown"), "状态待核对");
  assert.equal(
    consentStatus({ ...consent, revokedAt: "2030-01-01T12:00:00Z" }, "unknown"),
    "已撤回",
  );
});
