import { isUuid } from "../../children/contracts.ts";

export interface RecipientTarget {
  readonly subjectType: "person" | "organization";
  readonly subjectId: string;
  readonly orgId: string | null;
}

const allowedParameters: ReadonlySet<string> = new Set([
  "subjectType",
  "subjectId",
  "orgId",
  "childId",
]);

function invalidLink(): Error {
  return new Error("协同链接格式不正确，请向提供方重新获取声伴协同链接。");
}

function checkedUrl(value: string): URL {
  const text = value.trim();
  const authority = /^https?:\/\/[^/?#]+/iu.exec(text);
  if (
    !authority ||
    authority[0].includes("@") ||
    /[\u0000-\u0020\u007f\\]/u.test(text) ||
    text.includes("#")
  )
    throw invalidLink();
  let url: URL;
  try {
    url = new URL(text);
  } catch {
    throw invalidLink();
  }
  const path = text.slice(authority[0].length).split("?", 1)[0] ?? "";
  if (
    (url.protocol !== "https:" && url.protocol !== "http:") ||
    url.username ||
    url.password ||
    url.pathname !== (path || "/")
  )
    throw invalidLink();
  return url;
}

function trustedOrigin(origin: string): string {
  const url = checkedUrl(origin);
  if (url.pathname !== "/" || url.href.includes("?")) throw invalidLink();
  return url.origin;
}

function normalizedTarget(
  subjectType: string | null,
  subjectId: string | null,
  orgId: string | null,
): RecipientTarget {
  if ((subjectType !== "person" && subjectType !== "organization") || !isUuid(subjectId))
    throw invalidLink();
  const subject = subjectId.toLowerCase();
  const organization = orgId === "" ? null : orgId;
  if (organization !== null && !isUuid(organization)) throw invalidLink();
  const org = organization?.toLowerCase() ?? null;
  if (subjectType === "person" ? org === null : org !== null && org !== subject)
    throw invalidLink();
  return { subjectType, subjectId: subject, orgId: org };
}

export function parseRecipientLink(value: string, origin: string): RecipientTarget {
  const site = trustedOrigin(origin);
  const url = checkedUrl(value);
  if (url.origin !== site || url.pathname !== "/family")
    throw new Error("请使用当前声伴站点的家庭协同链接。");
  const seen = new Set<string>();
  for (const key of url.searchParams.keys()) {
    if (!allowedParameters.has(key) || seen.has(key)) throw invalidLink();
    seen.add(key);
  }
  const childId = url.searchParams.get("childId");
  if (childId !== null && !isUuid(childId)) throw invalidLink();
  return normalizedTarget(
    url.searchParams.get("subjectType"),
    url.searchParams.get("subjectId"),
    url.searchParams.get("orgId"),
  );
}

export function recipientLink(target: RecipientTarget, origin: string): string {
  const value = normalizedTarget(target.subjectType, target.subjectId, target.orgId);
  const url = new URL("/family", trustedOrigin(origin));
  url.searchParams.set("subjectType", value.subjectType);
  url.searchParams.set("subjectId", value.subjectId);
  if (value.orgId !== null) url.searchParams.set("orgId", value.orgId);
  return url.href;
}
