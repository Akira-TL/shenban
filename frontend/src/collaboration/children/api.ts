import { AccountError } from "../../account/api.ts";
import type { IdentityResponse, Membership } from "../../account/contracts.ts";
import {
  isList,
  isPositiveInteger,
  isRevision,
  isUuid,
  sameId,
} from "../../grants/api/primitives.ts";
import { samePeriod, type Period } from "../../parent-overview/contracts.ts";
import { PlanError, listPlans, request } from "../../plans/api.ts";
import {
  isChildSummary,
  isDay,
  object,
  type ChildSummary,
  type Plan,
} from "../../plans/contracts.ts";
import { readReports } from "../../professional-reports/api.ts";
import { isOrganizationMetrics, type OrganizationMetrics } from "../overview/contracts.ts";

interface Group {
  readonly groupId: string;
  readonly name: string;
  readonly revision: number;
}

interface Organization {
  readonly orgId: string;
  readonly name: string;
  readonly today: string;
  readonly timezone: string;
  readonly groups: readonly Group[];
}

export interface ChildTarget {
  readonly orgId: string;
  readonly groupId?: string | null;
  readonly childId: string;
}

interface StaffChild extends ChildSummary {
  readonly scopes: readonly string[];
}

interface ProfileSummary {
  readonly version: number;
  readonly active: boolean;
  readonly status: "ready" | "disabled" | "revoked";
  readonly modelVersionId: string | null;
}

export type PlanSummary = Pick<Plan, "version" | "status" | "startDate" | "endDate">;

export type Reading<T> =
  { readonly kind: "loading" | "denied" | "error" } | { readonly kind: "ready"; readonly data: T };

export function staffOrganizations(identity: IdentityResponse): readonly Membership[] {
  const now = Date.parse(identity.meta.serverTime);
  if (
    identity.data.status !== "active" ||
    identity.data.roles.includes("child") ||
    Date.parse(identity.meta.sessionExpiresAt) <= now
  )
    return [];
  const eligible = identity.data.memberships.filter(
    (member) =>
      (member.role === "therapist" ||
        member.role === "teacher" ||
        member.role === "collaborator") &&
      member.status === "active" &&
      sameId(member.userId, identity.data.userId) &&
      isUuid(member.orgId) &&
      Date.parse(member.expiresAt) > now,
  );
  return [...new Map(eligible.map((member) => [member.orgId.toLowerCase(), member])).values()];
}

export function responseStatus(error: unknown): number {
  return error instanceof PlanError || error instanceof AccountError ? error.status : 0;
}

export function accessDenied(error: unknown): boolean {
  return [403, 404, 410].includes(responseStatus(error));
}

export async function readPart<T>(
  read: () => Promise<T>,
  signal: AbortSignal,
): Promise<Reading<T>> {
  try {
    const data = await read();
    signal.throwIfAborted();
    return { kind: "ready", data };
  } catch (error) {
    signal.throwIfAborted();
    if (responseStatus(error) === 401) throw error;
    return { kind: accessDenied(error) ? "denied" : "error" };
  }
}

function named(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isGroup(value: unknown): value is Group {
  return object(value) && isUuid(value.groupId) && named(value.name) && isRevision(value.revision);
}

export async function readOrganization(orgId: string, signal: AbortSignal): Promise<Organization> {
  const { data } = await request(`/organizations/${orgId}/groups`, orgId, signal);
  if (
    !object(data) ||
    !isUuid(data.orgId) ||
    !sameId(data.orgId, orgId) ||
    !named(data.name) ||
    !named(data.timezone) ||
    !isDay(data.today) ||
    !isList(data.groups, isGroup) ||
    data.groups.length !== new Set(data.groups.map(({ groupId }) => groupId.toLowerCase())).size
  ) {
    throw new PlanError("机构或班组资料未能核对。");
  }
  return {
    orgId,
    name: data.name,
    today: data.today,
    timezone: data.timezone,
    groups: data.groups,
  };
}

function isStaffChild(value: unknown): value is StaffChild {
  return isChildSummary(value) && value.scopes !== undefined;
}

export async function readChildren(
  orgId: string,
  groupId: string | null,
  search: string,
  cursor: string | null,
  signal: AbortSignal,
) {
  const query = new URLSearchParams({ q: search, limit: "20" });
  if (cursor) query.set("cursor", cursor);
  if (groupId) query.set("groupId", groupId);
  const { data, meta } = await request(`/children?${query}`, orgId, signal);
  if (!isList(data, isStaffChild)) throw new PlanError("授权儿童目录未能核对。");
  return { children: data, nextCursor: meta.nextCursor };
}

export async function readArchive(
  { orgId, groupId, childId }: ChildTarget,
  signal: AbortSignal,
): Promise<StaffChild> {
  const query = groupId ? `?${new URLSearchParams({ groupId })}` : "";
  const { data } = await request(`/children/${childId}${query}`, orgId, signal);
  if (!isStaffChild(data) || !sameId(data.childId, childId)) {
    throw new PlanError("档案与所选儿童不一致。");
  }
  return data;
}

export async function readProfile(
  { orgId, childId }: ChildTarget,
  signal: AbortSignal,
): Promise<ProfileSummary | null> {
  const { data, meta } = await request(`/children/${childId}/recognition-profile`, orgId, signal);
  if (data === null) return null;
  if (
    !object(data) ||
    !isUuid(data.profileId) ||
    !isUuid(data.childId) ||
    !sameId(data.childId, childId) ||
    !named(data.modelVersionId) ||
    !isPositiveInteger(data.version) ||
    !isRevision(data.revision) ||
    (meta.revision != null && meta.revision !== data.revision) ||
    (data.status !== "ready" && data.status !== "disabled" && data.status !== "revoked") ||
    typeof data.active !== "boolean" ||
    (data.active && data.status !== "ready")
  ) {
    throw new PlanError("个体模型与所选儿童不一致。");
  }
  const { active, status, version, modelVersionId } = data;
  return { active, status, version, modelVersionId: active ? modelVersionId : null };
}

export async function readCurrentPlan(
  { orgId, childId }: ChildTarget,
  signal: AbortSignal,
): Promise<PlanSummary | null> {
  const { plans } = await listPlans({ organizationId: orgId, childId }, signal);
  const current =
    plans.find(({ status }) => status === "active") ??
    plans.find(({ status }) => status === "published") ??
    plans[0];
  if (!current) return null;
  const { version, status, startDate, endDate } = current;
  return { version, status, startDate, endDate };
}

export async function readProgress(
  { orgId, groupId, childId }: ChildTarget,
  period: Period,
  signal: AbortSignal,
): Promise<Pick<OrganizationMetrics, "period" | "metrics">> {
  const query = new URLSearchParams({
    start: period.start,
    end: period.end,
    childId,
    granularity: "month",
  });
  if (groupId) query.set("groupId", groupId);
  const { data } = await request(`/organizations/${orgId}/metrics?${query}`, orgId, signal);
  if (
    !isOrganizationMetrics(data) ||
    data.childId !== childId ||
    !sameId(data.orgId, orgId) ||
    data.groupId !== (groupId ?? null) ||
    !samePeriod(data.period, period) ||
    data.authorizedChildCount !== 1
  ) {
    throw new PlanError("未能核对当前儿童、班组或训练统计周期。");
  }
  return { period: data.period, metrics: data.metrics };
}

export async function readSignedReports({ orgId, childId }: ChildTarget, signal: AbortSignal) {
  const { reports, nextCursor } = await readReports(childId, {
    orgId,
    signedOnly: true,
    status: "signed",
    limit: 20,
    signal,
  });
  return {
    reports: reports.map(({ reportVersionId, version, scoreSource, period }) => ({
      reportVersionId,
      version,
      title: scoreSource.scaleTitle,
      period,
    })),
    hasMore: nextCursor !== null,
  };
}
