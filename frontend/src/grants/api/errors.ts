import { consentErrorDetails } from "../../consents/guards.ts";
import type {
  GrantErrorField,
  GrantErrorOptions,
  GrantFailureKind,
  GrantFieldError,
  GrantInterruption,
} from "./contracts.ts";
import { isObject, isRevision, isUuid, onlyKeys } from "./primitives.ts";

const uncertain = "提交结果尚未确认，请保留原提交标识和相同内容，查询原操作后重新读取当前授权。";

export class GrantError extends Error {
  readonly kind: GrantFailureKind;
  readonly status: number;
  readonly requestId: string | null;
  readonly code: string | null;
  readonly currentRevision: number | null;
  readonly retryable: boolean;
  readonly retryAt: number | null;
  readonly outcomeUnknown: boolean;
  readonly interruption: GrantInterruption;
  readonly fieldErrors: readonly GrantFieldError[];

  constructor(message: string, options: GrantErrorOptions) {
    super(message + (options.outcomeUnknown ? uncertain : ""));
    this.name = "GrantError";
    this.kind = options.kind;
    this.status = options.status ?? 0;
    this.requestId = options.requestId ?? null;
    this.code = options.code ?? null;
    this.currentRevision = options.currentRevision ?? null;
    this.retryable = options.retryable ?? false;
    this.retryAt = options.retryAt ?? null;
    this.outcomeUnknown = options.outcomeUnknown ?? false;
    this.interruption = options.interruption ?? null;
    this.fieldErrors = options.fieldErrors ?? [];
  }
}

export function invalidInput(
  message = "授权参数不完整或无效，请核对儿童、对象、机构和版本。",
): GrantError {
  return new GrantError(message, { kind: "input" });
}

export function invalidGrantReply(requestId: string | null, write = false): GrantError {
  return new GrantError("授权响应的对象、配置、版本或元数据未通过核对，请重新读取。", {
    kind: "contract",
    requestId,
    outcomeUnknown: write,
  });
}

export function responseMessage(status: number, code: string | null): string {
  if (code === "IDEMPOTENCY_MISMATCH") return "原提交标识已用于不同的授权内容，请核对原操作。";
  if (code === "REVISION_CONFLICT") return "当前授权版本已有变化，请保留草稿并重新读取。";
  if (code === "STATE_TRANSITION_INVALID")
    return "授权状态已有变化，请重新读取；保存配置后须另行确认启用。";
  if (status === 401) return "会话已失效，请重新登录后核对授权。";
  if (status === 403) return "当前账号、监护关系、用途同意或对象权限不允许此操作。";
  if (status === 404) return "没有当前账号在所选儿童和机构内可读取的授权或原操作。";
  if (status === 410) return "当前授权或验证已过期，请重新读取。";
  if (status === 422 || status === 400) return "授权参数未通过服务端校验，请核对标出的字段。";
  if (status === 429) return "授权请求过于频繁，请稍后核对原操作。";
  return "授权服务暂时不可用，请稍后重新读取。";
}

function field(value: string): GrantErrorField {
  switch (value) {
    case "subjectType":
    case "subjectId":
    case "childId":
    case "scopes":
    case "purposes":
    case "consentId":
    case "expiresAt":
    case "status":
    case "expectedRevision":
    case "orgId":
    case "confirmPlanWrite":
    case "confirmAssessmentWrite":
    case "operationId":
    case "cursor":
      return value;
    default:
      return "request";
  }
}

export function grantErrorDetails(value: unknown, headerId: string | null) {
  if (
    !isObject(value) ||
    !onlyKeys(value, ["error"]) ||
    !("error" in value) ||
    !isObject(value.error) ||
    !onlyKeys(value.error, [
      "code",
      "message",
      "fieldErrors",
      "retryable",
      "requestId",
      "currentRevision",
    ])
  )
    return null;
  const details = consentErrorDetails(value);
  if (
    !details ||
    !isUuid(details.requestId) ||
    (headerId !== null && details.requestId !== headerId) ||
    (details.currentRevision !== null &&
      details.currentRevision !== undefined &&
      !isRevision(details.currentRevision))
  )
    return null;
  return {
    code: details.code,
    requestId: details.requestId,
    retryable: details.retryable,
    currentRevision: details.currentRevision ?? null,
    fieldErrors: details.fieldErrors.map((item): GrantFieldError => ({
      field: field(item.field),
      code: item.code,
      message: "请检查此项授权参数。",
    })),
  };
}
