import { readConsentOperation, ConsentError } from "../../../consents/api.ts";
import type { ConsentBinding, ConsentPending, RecoveryResult } from "./contracts.ts";
import { readLatestServiceWithdrawal } from "./impact-job.ts";
import { isPendingServiceWithdrawal } from "./pending.ts";
import { contract, metadata, sameConsent, verifyConsent } from "./requests.ts";

export async function recover(
  pending: ConsentPending,
  binding: ConsentBinding,
  signal: AbortSignal,
): Promise<RecoveryResult> {
  if (
    pending.actorId !== binding.scope.userId ||
    pending.childId !== binding.scope.childId ||
    pending.purpose !== binding.purpose
  )
    throw contract();
  if (pending.action === "create") {
    try {
      const reply = await readConsentOperation(pending.operationId, pending.childId, signal);
      metadata(reply.meta, null, null);
      verifyConsent(reply.data.result, binding, reply.meta.serverTime);
      if (reply.data.operationId !== pending.operationId || reply.data.status !== "completed")
        throw contract(reply.meta.requestId);
      return {
        resolved: true,
        consentId: reply.data.result.consentId,
        message: "已找到本人的原同意操作；将重新读取当前用途状态，历史回执不恢复资格。",
      };
    } catch (error: unknown) {
      if (error instanceof ConsentError && error.status === 404)
        return {
          resolved: false,
          message: "尚未查到本人可读取的原操作，不能据此认定提交已取消。请保留原标识稍后核对。",
        };
      throw error;
    }
  }
  if (!pending.consentId) throw contract();
  if (isPendingServiceWithdrawal(pending)) {
    const job = await readLatestServiceWithdrawal(binding.scope, pending.consentId, signal);
    return job
      ? { resolved: true, message: "已核对这份必要服务同意的原处置任务。", impactJobId: job.jobId }
      : { resolved: false, message: "尚未查到这份同意的原处置任务，撤回结果待核对。" };
  }
  const current = await sameConsent(binding, pending.consentId, signal);
  if (current && current.revokedAt !== null && current.revision > pending.expectedRevision)
    return {
      resolved: true,
      message:
        "已重新读取同一同意：当前已撤回。此结果只确认当前事实，不证明原操作或后续处置任务已经完成。",
    };
  return {
    resolved: false,
    message: "尚未核对到这项同意的撤回事实。保留原提交标识，不自动重发或改用新标识。",
  };
}
