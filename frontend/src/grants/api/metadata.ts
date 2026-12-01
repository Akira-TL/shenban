import type { ApiMeta } from "../../member-invitations/contracts.ts";
import { isMemberInvitationApiResponse } from "../../member-invitations/guards.ts";
import type {
  EmptyGrantMeta,
  GrantPageMeta,
  GrantReadMeta,
  GrantReply,
  GrantWriteMeta,
} from "./contracts.ts";
import {
  isCursor,
  isObject,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  onlyKeys,
} from "./primitives.ts";

function isMetadata(value: unknown): value is ApiMeta {
  return (
    isObject(value) &&
    onlyKeys(value, [
      "requestId",
      "serverTime",
      "revision",
      "operationId",
      "nextCursor",
      "hasMore",
    ]) &&
    "requestId" in value &&
    isUuid(value.requestId) &&
    "serverTime" in value &&
    isTimestamp(value.serverTime) &&
    "revision" in value &&
    (value.revision === null || isPositiveInteger(value.revision)) &&
    "operationId" in value &&
    (value.operationId === null || isUuid(value.operationId)) &&
    "hasMore" in value &&
    "nextCursor" in value &&
    ((value.hasMore === true && isCursor(value.nextCursor)) ||
      (value.hasMore === false && value.nextCursor === null))
  );
}

export function isEmptyGrantMeta(value: unknown): value is EmptyGrantMeta {
  return (
    isMetadata(value) &&
    value.revision === null &&
    value.operationId === null &&
    value.nextCursor === null &&
    value.hasMore === false
  );
}

export function isGrantPageMeta(value: unknown): value is GrantPageMeta {
  return isMetadata(value) && value.revision === null && value.operationId === null;
}

export function isGrantReadMeta(value: unknown): value is GrantReadMeta {
  return (
    isMetadata(value) &&
    isPositiveInteger(value.revision) &&
    value.operationId === null &&
    value.nextCursor === null &&
    value.hasMore === false
  );
}

export function isGrantWriteMeta(value: unknown): value is GrantWriteMeta {
  return (
    isMetadata(value) &&
    isPositiveInteger(value.revision) &&
    isUuid(value.operationId) &&
    value.nextCursor === null &&
    value.hasMore === false
  );
}

export function isGrantReply<T, M extends ApiMeta>(
  value: unknown,
  guard: (data: unknown) => data is T,
  metaGuard: (meta: unknown) => meta is M,
): value is GrantReply<T, M> {
  return isMemberInvitationApiResponse(value, guard, metaGuard) && metaGuard(value.meta);
}
