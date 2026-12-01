import type { GrantConfiguration, PurposeConsent } from "./contracts.ts";
import {
  isConsentPurpose,
  isGrantScope,
  isList,
  isObject,
  isText,
  isTimestamp,
  isUuid,
  onlyKeys,
  sameId,
  sameInstant,
  sameSet,
  unique,
  uniqueIds,
  noLaterThan,
  subset,
} from "./primitives.ts";

export const configurationKeys = [
  "scopes",
  "purposes",
  "consentId",
  "purposeConsents",
  "expiresAt",
  "orgId",
];

function isPurposeConsent(value: unknown): value is PurposeConsent {
  return (
    isObject(value) &&
    onlyKeys(value, ["purpose", "consentId", "policyVersion"]) &&
    "purpose" in value &&
    isConsentPurpose(value.purpose) &&
    "consentId" in value &&
    isUuid(value.consentId) &&
    "policyVersion" in value &&
    isText(value.policyVersion)
  );
}

export function configurationFields(value: unknown): value is GrantConfiguration {
  if (
    !isObject(value) ||
    !("scopes" in value) ||
    !isList(value.scopes, isGrantScope) ||
    !value.scopes.length ||
    !unique(value.scopes) ||
    !("purposes" in value) ||
    !isList(value.purposes, isConsentPurpose) ||
    !value.purposes.includes("service") ||
    !unique(value.purposes) ||
    !("consentId" in value) ||
    !isUuid(value.consentId) ||
    !("purposeConsents" in value) ||
    !isList(value.purposeConsents, isPurposeConsent) ||
    !("expiresAt" in value) ||
    !isTimestamp(value.expiresAt) ||
    !("orgId" in value) ||
    !isUuid(value.orgId)
  )
    return false;
  const bindings = value.purposeConsents;
  const serviceId = value.consentId;
  return (
    unique(bindings.map((item) => item.purpose)) &&
    uniqueIds(bindings.map((item) => item.consentId)) &&
    sameSet(
      bindings.map((item) => item.purpose),
      value.purposes,
    ) &&
    bindings.some((item) => item.purpose === "service" && sameId(item.consentId, serviceId))
  );
}

export function isConfiguration(value: unknown): value is GrantConfiguration {
  return configurationFields(value) && onlyKeys(value, configurationKeys);
}

function sameBinding(left: PurposeConsent, right: PurposeConsent): boolean {
  return (
    left.purpose === right.purpose &&
    sameId(left.consentId, right.consentId) &&
    left.policyVersion === right.policyVersion
  );
}

export function authorizationWithin(
  saved: GrantConfiguration,
  confirmed: GrantConfiguration,
): boolean {
  return (
    sameId(saved.orgId, confirmed.orgId) &&
    sameId(saved.consentId, confirmed.consentId) &&
    subset(confirmed.scopes, saved.scopes) &&
    subset(confirmed.purposes, saved.purposes) &&
    noLaterThan(confirmed.expiresAt, saved.expiresAt) &&
    confirmed.purposeConsents.every((binding) =>
      saved.purposeConsents.some((item) => sameBinding(item, binding)),
    )
  );
}

export function sameConfiguration(left: GrantConfiguration, right: GrantConfiguration): boolean {
  return (
    authorizationWithin(left, right) &&
    sameSet(left.scopes, right.scopes) &&
    sameSet(left.purposes, right.purposes) &&
    sameInstant(left.expiresAt, right.expiresAt)
  );
}
