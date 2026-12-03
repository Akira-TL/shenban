import type { GrantContext, GrantOperation, GrantView } from "./contracts.ts";
import {
  authorizationWithin,
  configurationFields,
  configurationKeys,
  isConfiguration,
  sameConfiguration,
} from "./configuration.ts";
import { isGrantPolicy, isGrantSubject } from "./policy.ts";
import {
  isConsentPurpose,
  isGrantScope,
  isList,
  isObject,
  isOrigin,
  isPositiveInteger,
  isSubjectType,
  isText,
  isTimestamp,
  isUuid,
  noLaterThan,
  nullable,
  onlyKeys,
  sameId,
  subset,
  unique,
  uniqueIds,
} from "./primitives.ts";

const viewKeys = [
  ...configurationKeys,
  "grantId",
  "childId",
  "guardianId",
  "subjectType",
  "subjectId",
  "subject",
  "authorization",
  "status",
  "effectiveStatus",
  "effectivePurposes",
  "effectiveScopes",
  "needsConfirmation",
  "revision",
  "grantVersion",
  "revocationEventId",
  "policyVersion",
  "createdAt",
  "updatedAt",
  "dataOrigin",
];

function validEffects(value: GrantView): boolean {
  const auth = value.authorization;
  if (auth === null)
    return (
      value.status !== "active" &&
      value.effectiveStatus === value.status &&
      !value.effectiveScopes.length &&
      !value.effectivePurposes.length &&
      value.needsConfirmation === (value.status === "configured")
    );
  if (
    value.status !== "active" ||
    !authorizationWithin(value, auth) ||
    value.needsConfirmation === sameConfiguration(value, auth) ||
    !subset(value.effectiveScopes, auth.scopes) ||
    !subset(value.effectivePurposes, auth.purposes)
  )
    return false;
  return value.effectiveStatus === "blocked"
    ? !value.effectiveScopes.length && !value.effectivePurposes.length
    : value.effectiveStatus === "active" &&
        value.effectiveScopes.length > 0 &&
        value.effectivePurposes.includes("service");
}

function isGrantShape(value: unknown): value is GrantView {
  return (
    configurationFields(value) &&
    onlyKeys(value, viewKeys) &&
    "grantId" in value &&
    isUuid(value.grantId) &&
    "childId" in value &&
    isUuid(value.childId) &&
    "guardianId" in value &&
    isUuid(value.guardianId) &&
    "subjectType" in value &&
    isSubjectType(value.subjectType) &&
    "subjectId" in value &&
    isUuid(value.subjectId) &&
    "subject" in value &&
    isGrantSubject(value.subject) &&
    value.subject.subjectType === value.subjectType &&
    sameId(value.subject.subjectId, value.subjectId) &&
    sameId(value.subject.orgId, value.orgId) &&
    "authorization" in value &&
    nullable(value.authorization, isConfiguration) &&
    "status" in value &&
    (value.status === "configured" ||
      value.status === "active" ||
      value.status === "revoked" ||
      value.status === "expired") &&
    "effectiveStatus" in value &&
    (value.effectiveStatus === value.status || value.effectiveStatus === "blocked") &&
    "effectivePurposes" in value &&
    isList(value.effectivePurposes, isConsentPurpose) &&
    unique(value.effectivePurposes) &&
    "effectiveScopes" in value &&
    isList(value.effectiveScopes, isGrantScope) &&
    unique(value.effectiveScopes) &&
    "needsConfirmation" in value &&
    typeof value.needsConfirmation === "boolean" &&
    "revision" in value &&
    isPositiveInteger(value.revision) &&
    "grantVersion" in value &&
    isPositiveInteger(value.grantVersion) &&
    value.grantVersion <= value.revision &&
    (!("revocationEventId" in value) ||
      (value.status === "revoked" && isUuid(value.revocationEventId))) &&
    "policyVersion" in value &&
    nullable(value.policyVersion, isText) &&
    "createdAt" in value &&
    isTimestamp(value.createdAt) &&
    "updatedAt" in value &&
    isTimestamp(value.updatedAt) &&
    noLaterThan(value.createdAt, value.updatedAt) &&
    "dataOrigin" in value &&
    isOrigin(value.dataOrigin)
  );
}

export function isGrantView(value: unknown): value is GrantView {
  return isGrantShape(value) && validEffects(value);
}

export function isGrantViews(value: unknown): value is readonly GrantView[] {
  return (
    isList(value, isGrantView) &&
    uniqueIds(value.map((grant) => grant.grantId)) &&
    unique(value.map((grant) => `${grant.subjectType}:${grant.subjectId.toLowerCase()}`))
  );
}

export function isGrantContext(value: unknown): value is GrantContext {
  if (
    !isObject(value) ||
    !onlyKeys(value, ["policy", "currentGrant"]) ||
    !("policy" in value) ||
    !isGrantPolicy(value.policy) ||
    !("currentGrant" in value) ||
    !nullable(value.currentGrant, isGrantView)
  )
    return false;
  const grant = value.currentGrant;
  return (
    grant === null ||
    (grant.dataOrigin === value.policy.dataOrigin &&
      grant.subjectType === value.policy.subject.subjectType &&
      sameId(grant.subjectId, value.policy.subject.subjectId))
  );
}

export function isGrantOperation(value: unknown): value is GrantOperation {
  return (
    isObject(value) &&
    onlyKeys(value, ["operationId", "childId", "status", "result"]) &&
    "operationId" in value &&
    isUuid(value.operationId) &&
    "childId" in value &&
    isUuid(value.childId) &&
    "status" in value &&
    value.status === "completed" &&
    "result" in value &&
    isGrantView(value.result) &&
    sameId(value.childId, value.result.childId)
  );
}
