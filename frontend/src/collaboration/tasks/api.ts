import {
  isList,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  nullable,
  sameId,
} from "../../grants/api/primitives.ts";
import { PlanError, request } from "../../plans/api.ts";
import { isDay, object } from "../../plans/contracts.ts";
import type { TaskAddress } from "./routes.ts";

export type Status = "open" | "in_progress" | "closed";
export const statusLabels: Record<Status, string> = {
  open: "待处理",
  in_progress: "处理中",
  closed: "已关闭",
};
type OwnerStatus = "eligible" | "unavailable" | "unknown";

export interface Child {
  readonly childId: string;
  readonly nickname: string;
}

export interface Assignee {
  readonly userId: string;
  readonly displayName: string;
  readonly role: "collaborator" | "teacher" | "therapist";
}

export interface Context {
  readonly orgId: string;
  readonly name: string;
  readonly timezone: string;
  readonly today: string;
  readonly canWrite: boolean;
  readonly child: Child | null;
}

export interface State {
  readonly ownerId: string;
  readonly ownerName: string;
  readonly deadline: string;
  readonly status: Status;
  readonly result: string | null;
}

export interface Collaboration extends State {
  readonly collaborationId: string;
  readonly orgId: string;
  readonly childId: string;
  readonly childName: string;
  readonly title: string;
  readonly note: string | null;
  readonly ownerStatus: OwnerStatus;
  readonly overdue: boolean;
  readonly revision: number;
  readonly createdAt: string;
  readonly updatedAt: string;
}

export interface Change {
  readonly revision: number;
  readonly actorId: string;
  readonly actorName: string;
  readonly occurredAt: string;
  readonly before: State | null;
  readonly after: State;
  readonly changeReason: string | null;
}

export interface Scope extends TaskAddress {
  readonly orgId: string;
  readonly csrf: string;
  readonly userId: string;
}

export interface TaskOperationReference {
  readonly operationId: string;
  readonly childId: string;
  readonly collaborationId: string | null;
}

export interface Create {
  readonly orgId: string;
  readonly childId: string;
  readonly title: string;
  readonly ownerId: string;
  readonly deadline: string;
  readonly note: string | null;
}

export interface Update {
  readonly ownerId?: string;
  readonly deadline?: string;
  readonly status?: Status;
  readonly result?: string | null;
  readonly changeReason?: string;
  readonly expectedRevision: number;
}

export interface Page<T> {
  readonly data: readonly T[];
  readonly cursor: string | null;
}

export function isStatus(value: unknown): value is Status {
  return value === "open" || value === "in_progress" || value === "closed";
}

function text(value: unknown): value is string {
  return typeof value === "string";
}

function isChild(value: unknown): value is Child {
  return object(value) && isUuid(value.childId) && text(value.nickname);
}

function isContext(value: unknown): value is Context {
  return (
    object(value) &&
    isUuid(value.orgId) &&
    text(value.name) &&
    text(value.timezone) &&
    isDay(value.today) &&
    typeof value.canWrite === "boolean" &&
    nullable(value.child, isChild)
  );
}

function isAssignee(value: unknown): value is Assignee {
  return (
    object(value) &&
    isUuid(value.userId) &&
    text(value.displayName) &&
    (value.role === "collaborator" || value.role === "teacher" || value.role === "therapist")
  );
}

function isState(value: unknown): value is State {
  return (
    object(value) &&
    isUuid(value.ownerId) &&
    text(value.ownerName) &&
    isDay(value.deadline) &&
    isStatus(value.status) &&
    nullable(value.result, text)
  );
}

function isCollaboration(value: unknown): value is Collaboration {
  return (
    object(value) &&
    isState(value) &&
    isUuid(value.collaborationId) &&
    isUuid(value.orgId) &&
    isUuid(value.childId) &&
    text(value.childName) &&
    text(value.title) &&
    nullable(value.note, text) &&
    (value.ownerStatus === "eligible" ||
      value.ownerStatus === "unavailable" ||
      value.ownerStatus === "unknown") &&
    typeof value.overdue === "boolean" &&
    isPositiveInteger(value.revision) &&
    isTimestamp(value.createdAt) &&
    isTimestamp(value.updatedAt)
  );
}

function isChange(value: unknown): value is Change {
  return (
    object(value) &&
    isPositiveInteger(value.revision) &&
    isUuid(value.actorId) &&
    text(value.actorName) &&
    isTimestamp(value.occurredAt) &&
    nullable(value.before, isState) &&
    isState(value.after) &&
    nullable(value.changeReason, text)
  );
}

function badReply(): PlanError {
  return new PlanError("无法核对当前机构、儿童或事项版本。");
}

function params(scope: TaskAddress): URLSearchParams {
  const values = new URLSearchParams();
  if (scope.orgId) values.set("orgId", scope.orgId);
  if (scope.groupId) values.set("groupId", scope.groupId);
  return values;
}

const base = "/collaborations";

export async function readContext(scope: TaskAddress, signal: AbortSignal): Promise<Context> {
  const values = params(scope);
  if (scope.childId) values.set("childId", scope.childId);
  const { data, meta } = await request(`${base}/context?${values}`, scope.orgId, signal);
  if (
    meta.hasMore ||
    !isContext(data) ||
    (scope.orgId && !sameId(data.orgId, scope.orgId)) ||
    (scope.childId
      ? !data.child || !sameId(data.child.childId, scope.childId)
      : data.child !== null)
  )
    throw badReply();
  return data;
}

async function readPage<T>(
  path: string,
  scope: Scope,
  valid: (value: unknown) => value is T,
  signal: AbortSignal,
): Promise<Page<T>> {
  const { data, meta } = await request(path, scope.orgId, signal);
  if (!isList(data, valid) || Boolean(meta.nextCursor) !== meta.hasMore) throw badReply();
  return { data, cursor: meta.nextCursor };
}

function scoped(task: Collaboration, scope: Scope): boolean {
  return sameId(task.orgId, scope.orgId) && (!scope.childId || sameId(task.childId, scope.childId));
}

export function readTasks(
  scope: Scope,
  q: string,
  status: Status | "",
  cursor: string | null,
  signal: AbortSignal,
) {
  const values = params(scope);
  if (scope.childId) values.set("childId", scope.childId);
  if (status) values.set("status", status);
  if (q) values.set("q", q);
  if (cursor) values.set("cursor", cursor);
  return readPage(
    `${base}?${values}`,
    scope,
    (item): item is Collaboration => isCollaboration(item) && scoped(item, scope),
    signal,
  );
}

export function readChildren(scope: Scope, q: string, cursor: string | null, signal: AbortSignal) {
  const values = params(scope);
  if (q) values.set("q", q);
  if (cursor) values.set("cursor", cursor);
  return readPage(`${base}/children?${values}`, scope, isChild, signal);
}

export function readAssignees(
  scope: Scope,
  child: string,
  cursor: string | null,
  signal: AbortSignal,
) {
  const values = params(scope);
  values.set("childId", child);
  if (cursor) values.set("cursor", cursor);
  return readPage(`${base}/assignees?${values}`, scope, isAssignee, signal);
}

export async function readAssignee(
  scope: Scope,
  child: string,
  owner: string,
  signal: AbortSignal,
) {
  if (!isUuid(child) || !isUuid(owner)) throw badReply();
  const values = params(scope);
  values.set("childId", child);
  values.set("ownerId", owner);
  const { data, cursor } = await readPage(`${base}/assignees?${values}`, scope, isAssignee, signal);
  const [person] = data;
  if (cursor !== null || data.length > 1 || (person && !sameId(person.userId, owner)))
    throw badReply();
  return person ?? null;
}

export async function readTask(scope: Scope, id: string, signal: AbortSignal) {
  const { data, meta } = await request(`${base}/${id}?${params(scope)}`, scope.orgId, signal);
  if (
    !isCollaboration(data) ||
    !scoped(data, scope) ||
    data.collaborationId !== id ||
    data.revision !== meta.revision
  )
    throw badReply();
  return data;
}

export function readHistory(scope: Scope, id: string, cursor: string | null, signal: AbortSignal) {
  const values = params(scope);
  if (cursor) {
    if (!/^[1-9][0-9]*$/.test(cursor)) throw badReply();
    values.set("beforeRevision", cursor);
  }
  return readPage(`${base}/${id}/history?${values}`, scope, isChange, signal);
}

export async function readTaskOperation(
  scope: Scope,
  reference: TaskOperationReference,
  signal: AbortSignal,
): Promise<Collaboration> {
  const { operationId, childId, collaborationId } = reference;
  if (
    !isUuid(operationId) ||
    !isUuid(childId) ||
    (collaborationId !== null && !isUuid(collaborationId)) ||
    (scope.childId && !sameId(scope.childId, childId))
  )
    throw badReply();
  const { data, meta } = await request(
    `${base}/operations/${operationId}?${params(scope)}`,
    scope.orgId,
    signal,
  );
  if (
    !object(data) ||
    !isList(data.history, isChange) ||
    !isCollaboration(data.collaboration) ||
    !scoped(data.collaboration, { ...scope, childId }) ||
    (collaborationId !== null && !sameId(data.collaboration.collaborationId, collaborationId)) ||
    meta.hasMore ||
    meta.operationId !== operationId ||
    meta.revision !== data.collaboration.revision
  )
    throw badReply();
  return data.collaboration;
}

async function write(
  scope: Scope,
  body: Create | Update,
  key: string,
  signal: AbortSignal,
  id?: string,
): Promise<Collaboration> {
  const endpoint = id ? `${base}/${id}` : base;
  const reply = await request(
    `${endpoint}?${params(scope)}`,
    scope.orgId,
    signal,
    {
      method: id ? "PATCH" : "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": scope.csrf,
        "Idempotency-Key": key,
      },
      body: JSON.stringify(body),
    },
    id ? 200 : 201,
  );
  const { data, meta } = reply;
  if (id && !(object(data) && isList(data.history, isChange))) throw badReply();
  const value = id && object(data) ? data.collaboration : data;
  if (
    !isCollaboration(value) ||
    !scoped(value, scope) ||
    value.revision !== meta.revision ||
    meta.operationId !== key ||
    (id && value.collaborationId !== id) ||
    ("childId" in body && value.childId !== body.childId)
  )
    throw badReply();
  return value;
}

export function createTask(scope: Scope, body: Create, key: string, signal: AbortSignal) {
  return write(scope, body, key, signal);
}

export function updateTask(
  scope: Scope,
  id: string,
  body: Update,
  key: string,
  signal: AbortSignal,
) {
  return write(scope, body, key, signal, id);
}
