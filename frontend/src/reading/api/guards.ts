import {
  isList,
  isOrigin,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  noLaterThan,
  nullable,
  unique,
} from "../../member-invitations/primitives.ts";
import { isRevision, uniqueIds } from "../../grants/api/primitives.ts";
import type {
  Asset,
  Book,
  BookDetail,
  Draft,
  Meta,
  Page,
  Progress,
  ShelfBook,
  Tool,
} from "./types.ts";

export function object(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}
const text = (v: unknown): v is string => typeof v === "string" && !!v.trim() && !v.includes("\0");
const ids = (v: unknown): v is readonly string[] => isList(v, isUuid) && uniqueIds(v);
export const tool = (v: unknown): v is Tool =>
  v === "readAlong" || v === "question" || v === "expression" || v === "creation";

export function meta(v: unknown): v is Meta {
  return (
    object(v) &&
    isUuid(v.requestId) &&
    isTimestamp(v.serverTime) &&
    nullable(v.revision, isRevision) &&
    nullable(v.operationId, isUuid) &&
    ((v.hasMore === false && v.nextCursor === null) ||
      (v.hasMore === true && text(v.nextCursor) && v.nextCursor.length <= 2048))
  );
}

export function book(v: unknown): v is Book {
  if (!object(v) || !ids(v.assets)) return false;
  const assets = v.assets;
  return (
    object(v) &&
    v.type === "book" &&
    isUuid(v.contentId) &&
    isUuid(v.versionId) &&
    isPositiveInteger(v.version) &&
    text(v.title) &&
    text(v.category) &&
    text(v.locale) &&
    isOrigin(v.dataOrigin) &&
    ids(v.assets) &&
    isUuid(v.coverAssetId) &&
    v.assets.includes(v.coverAssetId) &&
    isPositiveInteger(v.pageCount) &&
    v.itemCount === 0 &&
    v.reviewStatus === "approved" &&
    isUuid(v.licenseRef) &&
    isUuid(v.reviewRef) &&
    text(v.licenseVersion) &&
    text(v.reviewVersion) &&
    isTimestamp(v.validFrom) &&
    nullable(v.expiresAt, isTimestamp) &&
    isTimestamp(v.publishedAt) &&
    ids(v.unavailableAssetIds) &&
    v.unavailableAssetIds.every((id) => assets.includes(id)) &&
    v.available === (v.unavailableAssetIds.length === 0)
  );
}

function page(v: unknown): v is Page {
  return (
    object(v) &&
    isUuid(v.pageId) &&
    isRevision(v.pageIndex) &&
    text(v.text) &&
    isUuid(v.imageAssetId) &&
    isUuid(v.audioAssetId) &&
    object(v.prompts) &&
    text(v.prompts.readAlong) &&
    text(v.prompts.question) &&
    text(v.prompts.expression) &&
    text(v.prompts.creation)
  );
}
function asset(v: unknown): v is Asset {
  return (
    object(v) &&
    isUuid(v.assetId) &&
    isUuid(v.versionId) &&
    (v.mime === "image/png" ||
      v.mime === "image/jpeg" ||
      v.mime === "image/webp" ||
      v.mime === "audio/wav") &&
    isPositiveInteger(v.byteSize) &&
    typeof v.sha256 === "string" &&
    /^[a-f0-9]{64}$/u.test(v.sha256) &&
    v.url === `/api/v1/contents/${v.versionId}/assets/${v.assetId}`
  );
}
export function detail(v: unknown): v is BookDetail {
  if (
    !object(v) ||
    !book(v) ||
    !v.available ||
    !("pages" in v) ||
    !("assetRefs" in v) ||
    !isList(v.pages, page) ||
    !isList(v.assetRefs, asset)
  )
    return false;
  const assets = v.assetRefs,
    pages = v.pages;
  const byId = new Map(assets.map((a) => [a.assetId, a]));
  return (
    pages.length === v.pageCount &&
    uniqueIds(pages.map((p) => p.pageId)) &&
    byId.size === assets.length &&
    assets.length === v.assets.length &&
    assets.every((a) => a.versionId === v.versionId && v.assets.includes(a.assetId)) &&
    byId.get(v.coverAssetId)?.mime.startsWith("image/") === true &&
    pages.every(
      (p, i) =>
        p.pageIndex === i &&
        byId.get(p.imageAssetId)?.mime.startsWith("image/") &&
        byId.get(p.audioAssetId)?.mime === "audio/wav",
    )
  );
}
function draft(v: unknown): v is Draft {
  return (
    object(v) &&
    isUuid(v.pageId) &&
    isRevision(v.pageIndex) &&
    tool(v.tool) &&
    text(v.text) &&
    [...v.text].length <= 2000
  );
}
export function progress(v: unknown): v is Progress {
  if (
    !object(v) ||
    !isUuid(v.childId) ||
    !isUuid(v.actorId) ||
    !isUuid(v.bookVersionId) ||
    !isPositiveInteger(v.pageCount) ||
    !isRevision(v.pageIndex) ||
    v.pageIndex >= v.pageCount ||
    !isRevision(v.revision)
  )
    return false;
  if (v.revision === 0)
    return (
      v.pageIndex === 0 &&
      v.toolDraft === null &&
      v.createdAt === null &&
      v.updatedAt === null &&
      v.createdBy === null
    );
  if (
    !isUuid(v.createdBy) ||
    !isTimestamp(v.createdAt) ||
    !isTimestamp(v.updatedAt) ||
    !noLaterThan(v.createdAt, v.updatedAt)
  )
    return false;
  const count = v.pageCount,
    d = v.toolDraft;
  return (
    d === null ||
    (object(d) &&
      isList(d.entries, draft) &&
      d.entries.every((x) => x.pageIndex < count) &&
      unique(d.entries.map((x) => `${x.pageId}/${x.tool}`)))
  );
}
export function shelfBook(v: unknown): v is ShelfBook {
  return (
    object(v) &&
    isUuid(v.childId) &&
    isUuid(v.actorId) &&
    isUuid(v.bookVersionId) &&
    isRevision(v.pageIndex) &&
    isPositiveInteger(v.pageCount) &&
    v.pageIndex < v.pageCount &&
    isPositiveInteger(v.revision) &&
    isTimestamp(v.updatedAt) &&
    ((v.status === "available" && text(v.title) && isUuid(v.coverAssetId) && v.reason === null) ||
      (v.status === "unavailable" && v.title === null && v.coverAssetId === null && text(v.reason)))
  );
}
