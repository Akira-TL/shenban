import { isUuid, sameId } from "../grants/api/primitives.ts";
import { invalidReport, reportRequest, versionFromReply } from "./api.ts";
import type {
  DraftChanges,
  ReportStatus,
  ReportVersion,
  ReportWrite,
  ReviewAction,
} from "./contracts.ts";

export type ReportCommand =
  | ({ readonly action: "edit" } & DraftChanges)
  | { readonly action: "return"; readonly reason: string }
  | { readonly action: "submit" | "approve" | "sign" };

const resultStatus: Record<ReportCommand["action"], ReportStatus> = {
  edit: "draft",
  submit: "in_review",
  approve: "approved",
  return: "returned",
  sign: "signed",
};

function requestBody(command: ReportCommand, report: ReportVersion) {
  const { action } = command;
  const expectedRevision = report.revision;
  if (action === "edit") {
    const { conclusion, scoresRef } = command;
    return { conclusion, expectedRevision, scoresRef };
  }
  const { version } = report;
  if (action === "sign") {
    if (!report.snapshotHash) throw invalidReport();
    return { version, expectedRevision, snapshotHash: report.snapshotHash };
  }
  const review: {
    version: number;
    expectedRevision: number;
    action: ReviewAction;
    reason?: string;
  } = { version, expectedRevision, action };
  if (action === "return") review.reason = command.reason;
  return review;
}

export function sameVersion(a: ReportVersion, b: ReportVersion): boolean {
  return sameId(a.reportVersionId, b.reportVersionId) && a.version === b.version;
}

export function sameRevision(a: ReportVersion, b: ReportVersion): boolean {
  return (
    sameId(a.reportId, b.reportId) &&
    sameVersion(a, b) &&
    a.revision === b.revision &&
    a.status === b.status &&
    a.snapshotHash === b.snapshotHash
  );
}

export async function writeReport(
  report: ReportVersion,
  command: ReportCommand,
  receipt: ReportWrite,
  signal: AbortSignal,
): Promise<ReportVersion> {
  if (!isUuid(receipt.operationId)) throw invalidReport();
  const { action } = command;
  const endpoint = action === "edit" ? "draft" : action === "sign" ? "sign" : "review";
  const path = `/reports/${encodeURIComponent(report.reportId)}/${endpoint}`;
  const options = { orgId: report.orgId, childId: report.childId, signal };
  const reply = await reportRequest(path, options, {
    method: action === "edit" ? "PATCH" : "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": receipt.csrfToken,
      "Idempotency-Key": receipt.operationId,
    },
    body: JSON.stringify(requestBody(command, report)),
  });
  const result = versionFromReply(reply, options);
  const forked = action === "edit" && report.status === "signed";
  const unchanged =
    action === "edit" &&
    !forked &&
    command.conclusion === report.conclusion &&
    result.revision === report.revision &&
    result.status === report.status;
  const matchesUpdate = forked
    ? result.version === report.version + 1 &&
      !sameId(result.reportVersionId, report.reportVersionId)
    : sameVersion(result, report) && (unchanged || result.revision > report.revision);
  if (
    reply.meta.operationId !== receipt.operationId ||
    !sameId(result.reportId, report.reportId) ||
    !sameId(result.assessmentId, report.assessmentId) ||
    (!unchanged && result.status !== resultStatus[action]) ||
    !matchesUpdate ||
    (action === "edit" && result.conclusion !== command.conclusion) ||
    (action === "return" && result.returnReason !== command.reason) ||
    (action === "sign" && result.snapshotHash !== report.snapshotHash)
  )
    throw invalidReport();
  return result;
}
