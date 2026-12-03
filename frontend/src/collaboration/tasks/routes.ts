import { isUuid } from "../../grants/api/primitives.ts";
import { PlanError } from "../../plans/api.ts";
import { archivePath, readAddress, type ChildrenAddress } from "../children/routes.ts";

export type TaskIntent = "new" | "transfer";
type TaskSource = "therapist" | "therapist-children";

export interface TaskAddress extends ChildrenAddress {
  readonly collaborationId?: string | null;
  readonly assignmentRevision?: string | null;
  readonly from?: TaskSource | null;
}

const route = "/collaboration/tasks";
const allowed = new Set([
  "orgId",
  "groupId",
  "childId",
  "start",
  "end",
  "collaborationId",
  "assignmentRevision",
  "from",
  "intent",
]);

export function readTaskEntry(search: string): { address: TaskAddress; intent: TaskIntent | null } {
  const query = new URLSearchParams(search);
  const keys = [...query.keys()];
  if (new Set(keys).size !== keys.length || keys.some((key) => !allowed.has(key)))
    throw new PlanError("事项链接包含重复或不支持的参数。", 422);

  const address = readAddress(search);
  const collaborationId = query.get("collaborationId");
  if (collaborationId !== null && (!address.orgId || !isUuid(collaborationId)))
    throw new PlanError("请指定有效的事项及其所属机构。", 422);
  const assignmentRevision = query.get("assignmentRevision");
  if (
    assignmentRevision !== null &&
    (!collaborationId ||
      !/^[1-9]\d*$/.test(assignmentRevision) ||
      !Number.isSafeInteger(Number(assignmentRevision)))
  )
    throw new PlanError("链接中的事项分派版本无效。", 422);

  const from = query.get("from");
  if (from !== null && from !== "therapist" && from !== "therapist-children")
    throw new PlanError("事项链接的来源无效。", 422);
  if ((from && !address.orgId) || (from === "therapist-children" && !address.childId))
    throw new PlanError("请从有访问权的机构或儿童档案重新打开事项。", 422);

  const intent = query.get("intent");
  if (intent !== null && intent !== "new" && intent !== "transfer")
    throw new PlanError("事项链接的操作无效。", 422);
  if (intent) {
    const expectedSource = intent === "transfer" ? "therapist-children" : null;
    if (!address.childId || collaborationId || from !== expectedSource)
      throw new PlanError("事项链接的来源、儿童或操作不一致。", 422);
  }

  return {
    address: {
      ...address,
      collaborationId: collaborationId?.toLowerCase() ?? null,
      assignmentRevision,
      from,
    },
    intent,
  };
}

export function tasksPath(address: TaskAddress, intent: TaskIntent | null = null): string {
  const query = new URLSearchParams();
  if (address.orgId) query.set("orgId", address.orgId);
  if (address.groupId) query.set("groupId", address.groupId);
  if (address.childId) query.set("childId", address.childId);
  if (address.collaborationId) {
    query.set("collaborationId", address.collaborationId);
    if (address.assignmentRevision) query.set("assignmentRevision", address.assignmentRevision);
  }
  if (address.dates) {
    query.set("start", address.dates.start);
    query.set("end", address.dates.end);
  }
  if (address.from) query.set("from", address.from);
  if (intent) query.set("intent", intent);
  return query.size ? `${route}?${query}` : route;
}

export function therapistReturn(address: TaskAddress): string | null {
  if (!address.orgId) return null;
  if (address.from === "therapist")
    return `/therapist?${new URLSearchParams({ orgId: address.orgId })}`;
  if (address.from === "therapist-children" && address.childId)
    return archivePath(address.orgId, address.childId);
  return null;
}
