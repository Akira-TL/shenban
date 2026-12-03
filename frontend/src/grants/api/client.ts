import type {
  GrantContextReply,
  GrantOperationOptions,
  GrantOperationReply,
  GrantPageOptions,
  GrantPageReply,
  GrantReadReply,
  GrantReply,
  GrantView,
  GrantWriteReply,
  ListGrantOptions,
  ReadGrantOptions,
  SaveGrantOptions,
} from "./contracts.ts";
import { grantMatches, grantTime, pageMatches, savedMatches, subjectMatches } from "./binding.ts";
import { sameConfiguration } from "./configuration.ts";
import { invalidGrantReply, invalidInput } from "./errors.ts";
import { isGrantContext, isGrantOperation, isGrantView, isGrantViews } from "./guards.ts";
import { putRequest, readRequest } from "./http.ts";
import { pageOptions, submittedGrant, target } from "./input.ts";
import { isEmptyGrantMeta, isGrantPageMeta, isGrantReadMeta } from "./metadata.ts";
import { isObject, isRevision, isUuid, noLaterThan, onlyKeys, sameId } from "./primitives.ts";

function minimum(value: number | undefined): number {
  if (value !== undefined && !isRevision(value)) throw invalidInput("请提供有效的最低授权版本。");
  return value ?? 0;
}

export async function readGrantContext(options: ReadGrantOptions): Promise<GrantContextReply> {
  const binding = target(options, ["minimumRevision"]);
  const revision = minimum(options.minimumRevision);
  const query = new URLSearchParams({
    subjectType: binding.subjectType,
    subjectId: binding.subjectId,
  });
  if (binding.orgId) query.set("orgId", binding.orgId);
  const reply = await readRequest(
    `/children/${binding.childId}/grant-context?${query}`,
    isGrantContext,
    isEmptyGrantMeta,
    binding.signal,
  );
  const { policy, currentGrant } = reply.data;
  if (
    !subjectMatches(policy.subject, binding) ||
    (policy.approvedAt !== null && !noLaterThan(policy.approvedAt, reply.meta.serverTime)) ||
    (policy.available &&
      (policy.validUntil === null || noLaterThan(policy.validUntil, reply.meta.serverTime))) ||
    (currentGrant === null
      ? revision > 0
      : !grantMatches(currentGrant, {
          ...binding,
          orgId:
            binding.subjectType === "person" && binding.orgId != null
              ? currentGrant.orgId
              : policy.subject.orgId,
        }) ||
        !grantTime(currentGrant, reply.meta.serverTime) ||
        currentGrant.revision < revision)
  )
    throw invalidGrantReply(reply.meta.requestId);
  return reply;
}

export async function readGrant(options: ReadGrantOptions): Promise<GrantReadReply> {
  const binding = target(options, ["minimumRevision"]);
  const revision = minimum(options.minimumRevision);
  const query = new URLSearchParams({ subjectType: binding.subjectType });
  const reply = await readRequest(
    `/children/${binding.childId}/grants/${binding.subjectId}?${query}`,
    isGrantView,
    isGrantReadMeta,
    binding.signal,
  );
  if (
    !grantMatches(reply.data, binding) ||
    !grantTime(reply.data, reply.meta.serverTime) ||
    reply.meta.revision !== reply.data.revision ||
    reply.data.revision < revision
  )
    throw invalidGrantReply(reply.meta.requestId);
  return reply;
}

export async function readGrantPage(options: GrantPageOptions): Promise<GrantPageReply> {
  const selected = pageOptions(options);
  const query = new URLSearchParams({ limit: String(selected.limit) });
  if (selected.cursor) query.set("cursor", selected.cursor);
  const reply = await readRequest(
    `/children/${selected.childId}/grants?${query}`,
    isGrantViews,
    isGrantPageMeta,
    selected.signal,
  );
  if (
    !pageMatches(reply.data, selected, reply.meta.serverTime) ||
    reply.data.length > selected.limit ||
    (reply.meta.hasMore && (!reply.data.length || reply.meta.nextCursor === selected.cursor))
  )
    throw invalidGrantReply(reply.meta.requestId);
  return reply;
}

export async function listGrants(
  options: ListGrantOptions,
): Promise<GrantReply<readonly GrantView[]>> {
  if (
    !isObject(options) ||
    !onlyKeys(options, ["childId", "expectedGuardianId", "signal", "limit"])
  )
    throw invalidInput("完整授权读取须从首个分页开始。");
  const selected = pageOptions(options);
  const grants: GrantView[] = [];
  const ids = new Set<string>();
  const subjects = new Set<string>();
  const cursors = new Set<string>();
  let cursor: string | undefined;
  let observed: string | null = null;
  for (;;) {
    const page = await readGrantPage({ ...selected, cursor });
    if (observed !== null && !noLaterThan(observed, page.meta.serverTime))
      throw invalidGrantReply(page.meta.requestId);
    observed = page.meta.serverTime;
    for (const grant of page.data) {
      const id = grant.grantId.toLowerCase();
      const subject = `${grant.subjectType}:${grant.subjectId.toLowerCase()}`;
      if (ids.has(id) || subjects.has(subject)) throw invalidGrantReply(page.meta.requestId);
      ids.add(id);
      subjects.add(subject);
      grants.push(grant);
    }
    if (!page.meta.hasMore) return { data: grants, meta: page.meta };
    cursor = page.meta.nextCursor;
    if (cursors.has(cursor)) throw invalidGrantReply(page.meta.requestId);
    cursors.add(cursor);
  }
}

export async function saveGrant(options: SaveGrantOptions): Promise<GrantWriteReply> {
  const binding = target(options, ["body", "idempotencyKey", "csrfToken"]);
  const body = submittedGrant(options.body);
  if (
    body.subjectType !== binding.subjectType ||
    (binding.orgId != null && body.orgId != null && !sameId(binding.orgId, body.orgId))
  )
    throw invalidInput();
  const bound = { ...binding, orgId: binding.orgId ?? body.orgId };
  if (body.status === "active" && body.scopes.includes("plan.write") && !body.confirmPlanWrite)
    throw invalidInput("计划修改权限需要单独明确确认后才能启用。");
  if (
    body.status === "active" &&
    body.scopes.includes("assessment.write") &&
    !body.confirmAssessmentWrite
  )
    throw invalidInput("评估任务权限需要单独明确确认后才能启用。");
  const key = options.idempotencyKey;
  const csrf = options.csrfToken;
  const reply = await putRequest(
    `/children/${bound.childId}/grants/${bound.subjectId}`,
    body,
    key,
    csrf,
    bound.signal,
  );
  const value = reply.data;
  if (
    !grantMatches(value, bound) ||
    !grantTime(value, reply.meta.serverTime) ||
    !sameId(reply.meta.operationId, key) ||
    reply.meta.revision !== value.revision ||
    value.revision !== body.expectedRevision + 1 ||
    (body.status === "revoked"
      ? value.status !== "revoked"
      : !savedMatches(value, body) ||
        noLaterThan(body.expiresAt, value.updatedAt) ||
        (body.status === "configured" &&
          value.status !== "configured" &&
          value.status !== "active") ||
        (body.status === "active" &&
          (value.status !== "active" ||
            value.authorization === null ||
            !sameConfiguration(value, value.authorization) ||
            value.needsConfirmation)))
  )
    throw invalidGrantReply(reply.meta.requestId, true);
  return reply;
}

export async function readGrantOperation(
  options: GrantOperationOptions,
): Promise<GrantOperationReply> {
  const binding = target(options, ["operationId", "expectedRevision"]);
  if (
    !isUuid(options.operationId) ||
    (options.expectedRevision !== undefined &&
      (!isRevision(options.expectedRevision) ||
        options.expectedRevision >= Number.MAX_SAFE_INTEGER))
  )
    throw invalidInput();
  const operationId = options.operationId.toLowerCase();
  const expected = options.expectedRevision;
  const query = new URLSearchParams({
    subjectType: binding.subjectType,
    subjectId: binding.subjectId,
  });
  const reply = await readRequest(
    `/children/${binding.childId}/grant-operations/${operationId}?${query}`,
    isGrantOperation,
    isEmptyGrantMeta,
    binding.signal,
  );
  if (
    !sameId(reply.data.operationId, operationId) ||
    !sameId(reply.data.childId, binding.childId) ||
    !grantMatches(reply.data.result, binding) ||
    !grantTime(reply.data.result, reply.meta.serverTime) ||
    (expected !== undefined && reply.data.result.revision !== expected + 1)
  )
    throw invalidGrantReply(reply.meta.requestId);
  return reply;
}
