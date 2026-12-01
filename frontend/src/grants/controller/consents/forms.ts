import type { CreateConsentBody } from "../../../consents/contracts.ts";
import { expiryFromDate } from "../../dates.ts";
import { readablePolicy } from "./requests.ts";
import type { ConsentForm } from "./contracts.ts";

export function createBody(form: ConsentForm, now: number): CreateConsentBody {
  const policy = form.context;
  if (!policy || !readablePolicy(policy) || !policy.policyVersion)
    throw new Error("完整用途文档尚不可用，请重新读取后再确认。");
  if (!form.confirmed) throw new Error("请先阅读完整文档，并主动勾选本次用途的确认。");
  const code = form.code;
  if (!code || code !== code.trim() || code.length > 256 || /[\u0000-\u001f\u007f]/.test(code))
    throw new Error("请填写受信渠道提供的本次授权确认码，不能包含首尾空白。");
  const expiresAt = form.expiresDate ? expiryFromDate(form.expiresDate, form.timezone) : null;
  if (expiresAt !== null && Date.parse(expiresAt) <= now)
    throw new Error("请选择尚未到期的家庭日期。");
  return {
    purpose: form.purpose,
    policyVersion: policy.policyVersion,
    evidenceRef: code,
    expiresAt,
  };
}

export function revokeReason(form: ConsentForm): string {
  if (!form.confirmed) throw new Error("请先主动勾选，确认撤回当前孩子的这一用途。");
  const reason = form.reason.trim().normalize("NFC");
  if ([...reason].length < 1 || [...reason].length > 2000)
    throw new Error("请填写1至2000字的撤回原因。");
  return reason;
}

export function clearPrivate(form: ConsentForm): void {
  form.code = "";
  form.reason = "";
  form.confirmed = false;
}

export function busy(form: ConsentForm): boolean {
  return ["loading", "validating", "submitting", "querying"].includes(form.phase);
}
