import { AccountError } from "../account/api.ts";
import type { IdentityResponse, Membership } from "../account/contracts.ts";
import { isUuid, sameId } from "../grants/api/primitives.ts";
import { childDetail, listChildren, PlanError } from "../plans/api.ts";
import type { ChildSummary } from "../plans/contracts.ts";
import { sameSession } from "../plans/navigation.ts";
import { invalidReport, readReportVersion } from "../professional-reports/api.ts";
import type { ReportScope, ReportVersion } from "../professional-reports/contracts.ts";
import { readIdentity } from "../therapist-assessments/access.ts";

const readPermission = "report.read";
const workPermission = "assessment.write";

export interface ReportContext {
  readonly identity: IdentityResponse;
  readonly scope: ReportScope;
  readonly child: ChildSummary;
  readonly signedOnly: boolean;
  readonly signal: AbortSignal;
}

export function reportOrganizations(identity: IdentityResponse): readonly Membership[] {
  const now = Date.parse(identity.meta.serverTime);
  if (
    identity.data.status !== "active" ||
    identity.data.roles.includes("child") ||
    Date.parse(identity.meta.sessionExpiresAt) <= now
  )
    return [];
  return identity.data.memberships.filter(
    (member) =>
      (member.role === "therapist" ||
        member.role === "teacher" ||
        member.role === "collaborator") &&
      member.status === "active" &&
      isUuid(member.orgId) &&
      Date.parse(member.expiresAt) > now &&
      member.actions.includes(readPermission),
  );
}

function canRead(child: ChildSummary): boolean {
  return child.scopes?.includes(readPermission) === true;
}

export async function reportChildren(
  orgId: string,
  signal: AbortSignal,
): Promise<readonly ChildSummary[]> {
  signal.throwIfAborted();
  const children = await listChildren(orgId, signal);
  signal.throwIfAborted();
  return children.filter(canRead);
}

export function canManage(member: Membership, child: ChildSummary): boolean {
  return (
    member.role === "therapist" &&
    member.actions.includes(workPermission) &&
    child.scopes?.includes(workPermission) === true
  );
}

export function canExportReport(context: ReportContext): boolean {
  return (
    reportOrganizations(context.identity).find((item) => sameId(item.orgId, context.scope.orgId))
      ?.role === "therapist"
  );
}

async function currentMembership(context: ReportContext, signal: AbortSignal) {
  const identity = await readIdentity(signal);
  if (!sameSession(context.identity, identity))
    throw new PlanError("账号会话已更换，请重新核对机构和儿童。", 401);
  const member = reportOrganizations(identity).find((item) =>
    sameId(item.orgId, context.scope.orgId),
  );
  if (!member) throw new PlanError("当前机构的报告权限已失效。", 403);
  return { identity, member };
}

async function currentAuthority(context: ReportContext, signal: AbortSignal) {
  const { scope } = context;
  const { identity, member } = await currentMembership(context, signal);
  const child = await childDetail({ organizationId: scope.orgId, childId: scope.childId }, signal);
  signal.throwIfAborted();
  return { identity, member, child };
}

export async function verifyReportReadScope(
  context: ReportContext,
  report: ReportVersion,
  signal: AbortSignal,
): Promise<void> {
  await currentMembership(context, signal);
  const current = await readReportVersion(report.reportVersionId, {
    ...context.scope,
    signedOnly: context.signedOnly,
    signal,
  });
  if (!sameId(current.reportId, report.reportId)) throw invalidReport();
}

export async function verifyReportScope(context: ReportContext): Promise<string> {
  const { identity, member, child } = await currentAuthority(context, context.signal);
  if (context.signedOnly || !canRead(child) || !canManage(member, child))
    throw new PlanError("当前儿童的报告编辑与复核权限已失效。", 403);
  return identity.meta.csrfToken;
}

export async function verifyReportExportScope(
  context: ReportContext,
  signal: AbortSignal,
): Promise<string> {
  const { identity, member, child } = await currentAuthority(context, signal);
  if (!canRead(child) || member.role !== "therapist")
    throw new PlanError("当前机构或儿童的报告导出权限已失效。", 403);
  return identity.meta.csrfToken;
}

export function lostReportAccess(error: unknown): boolean {
  return (
    (error instanceof AccountError || error instanceof PlanError) &&
    [401, 403, 410].includes(error.status)
  );
}
