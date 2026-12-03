import { sameId } from "../grants/api/primitives.ts";
import { PlanError } from "../plans/api.ts";
import { invalidReport, readReportDraft, readReportVersion } from "../professional-reports/api.ts";
import type { ReportAction, ReportVersion } from "../professional-reports/contracts.ts";
import { sameRevision, writeReport } from "../professional-reports/writes.ts";
import type { ReportCommand } from "../professional-reports/writes.ts";
import { verifyReportScope } from "./scope.ts";
import type { ReportContext } from "./scope.ts";

export function mayAct(report: ReportVersion, action: ReportAction): boolean {
  if (!report.actions.includes(action)) return false;
  if (action === "sign")
    return (
      report.status === "approved" && report.snapshotHash !== null && !!report.conclusion?.trim()
    );
  return true;
}

export function validateText(value: string, field: "结论" | "退回理由", limit: number): string {
  const text = value.trim().normalize("NFC");
  if (!text) throw new PlanError(`请填写${field}。`, 422);
  if ([...text].length > limit) throw new PlanError(`${field}最多可填 ${limit} 个字符。`, 422);
  if (/[\p{Cc}\p{Cs}]/u.test(text.replace(/[\n\t]/g, "")))
    throw new PlanError(`请删除${field}中的无效字符。`, 422);
  return text;
}

export async function verifyReportRevision(
  context: ReportContext,
  report: ReportVersion,
  action: ReportAction,
): Promise<ReportVersion> {
  const { scope, signal } = context;
  if (!sameId(report.childId, scope.childId) || !sameId(report.orgId, scope.orgId))
    throw invalidReport();
  const changed = new PlanError(
    "报告版本或可用操作已变化，请读取最新报告后核对。",
    409,
    "REVISION_CONFLICT",
  );
  const current = await readReportDraft(scope, report.reportId, signal);
  if (!sameRevision(current, report) || !mayAct(current, action)) throw changed;
  if (action !== "sign") return current;
  const exact = await readReportVersion(report.reportVersionId, { ...scope, signal });
  if (!sameRevision(exact, current)) throw changed;
  return { ...exact, actions: current.actions };
}

export class ReportSubmission {
  private readonly operationId = crypto.randomUUID();
  private sent = false;
  private signedReceipt: ReportVersion | null = null;

  constructor(
    private readonly context: ReportContext,
    private readonly target: ReportVersion,
    private readonly command: ReportCommand,
  ) {
    if (context.signedOnly || !mayAct(target, command.action))
      throw new PlanError("当前版本不允许此操作。", 409, "STATE_TRANSITION_INVALID");
  }

  get action(): ReportAction {
    return this.command.action;
  }

  async send(): Promise<ReportVersion> {
    const { signal, scope } = this.context;
    const csrfToken = await verifyReportScope(this.context);
    if (!this.sent) await verifyReportRevision(this.context, this.target, this.action);
    if (!this.signedReceipt) {
      signal.throwIfAborted();
      this.sent = true;
      const result = await writeReport(
        this.target,
        this.command,
        {
          csrfToken,
          operationId: this.operationId,
        },
        signal,
      );
      if (this.action !== "sign") return result;
      this.signedReceipt = result;
    }
    const receipt = this.signedReceipt;
    const exact = await readReportVersion(this.target.reportVersionId, { ...scope, signal });
    if (!sameRevision(exact, receipt) || exact.notificationEventId !== receipt.notificationEventId)
      throw invalidReport();
    return { ...exact, actions: receipt.actions };
  }
}
