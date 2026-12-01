import type { ApiResponse } from "../../member-invitations/contracts.ts";
import { MemberInvitationError, memberInvitationRequest } from "../../member-invitations/http.ts";
import { isUuid, noLaterThan } from "../../member-invitations/primitives.ts";
import type { AuditDetailResponse, AuditView, ReadAuditDetailOptions } from "./contracts.ts";
import { isAuditDetail, isAuditDetailMeta, isAuditMeta, isAuditViews } from "./guards.ts";

export function auditFailure(error: unknown): MemberInvitationError {
  if (!(error instanceof MemberInvitationError))
    return new MemberInvitationError("变更记录读取失败，请核对网络后重新读取。", {
      kind: "network",
    });
  const message =
    error.status === 401
      ? "会话已失效，请重新登录后查看变更记录。"
      : error.status === 403
        ? "当前账号无权读取变更详情，需要当前机构的成员读取和审计读取权限。"
        : error.status === 404
          ? "此变更记录不存在，或不在当前账号可读取的机构范围内。请核对机构和权限。"
          : error.kind === "contract"
            ? "变更记录的范围、版本或响应格式未通过核对，请重新读取。"
            : error.status === 429
              ? "变更记录读取过于频繁，请稍后重试。"
              : error.kind === "timeout"
                ? "变更记录读取超时，请重新读取。"
                : error.kind === "aborted"
                  ? "已取消读取变更记录。"
                  : "变更记录暂时无法读取，请稍后重试。";
  return new MemberInvitationError(message, {
    status: error.status,
    kind: error.kind,
    details: error.details,
    requestId: error.requestId,
    retryAt: error.retryAt,
  });
}

function invalidReply(): MemberInvitationError {
  return new MemberInvitationError("变更记录不属于本次读取的机构或事件。", { kind: "contract" });
}

export async function readAuditDetail(
  options: ReadAuditDetailOptions,
): Promise<AuditDetailResponse> {
  if (!isUuid(options.orgId) || !isUuid(options.auditId))
    throw new MemberInvitationError("请选择有效机构和变更记录。", { kind: "input" });
  try {
    const reply = await memberInvitationRequest(
      `/audit-events/${options.auditId}`,
      isAuditDetail,
      new Headers({ "X-Organization-ID": options.orgId }),
      options.signal,
      undefined,
      { metaGuard: isAuditDetailMeta },
    );
    const event = reply.data.event;
    if (
      event.orgId !== options.orgId ||
      event.auditId !== options.auditId ||
      !noLaterThan(event.serverTime, reply.meta.serverTime)
    )
      throw invalidReply();
    return reply;
  } catch (error: unknown) {
    throw auditFailure(error);
  }
}

export async function readAuditPage(
  orgId: string,
  cursor: string | null,
  signal: AbortSignal,
): Promise<ApiResponse<readonly AuditView[]>> {
  const query = new URLSearchParams({ limit: "20" });
  if (cursor) query.set("cursor", cursor);
  try {
    const reply = await memberInvitationRequest(
      `/audit-events?${query}`,
      isAuditViews,
      new Headers({ "X-Organization-ID": orgId }),
      signal,
      undefined,
      { metaGuard: isAuditMeta },
    );
    if (
      reply.data.some(
        (event) => event.orgId !== orgId || !noLaterThan(event.serverTime, reply.meta.serverTime),
      )
    )
      throw invalidReply();
    return reply;
  } catch (error: unknown) {
    throw auditFailure(error);
  }
}
