export type Tool = "readAlong" | "question" | "expression" | "creation";
export const tools: readonly Tool[] = ["readAlong", "question", "expression", "creation"];
export const toolNames = {
  readAlong: "跟读",
  question: "问答",
  expression: "说一说",
  creation: "创编",
};

export interface Book {
  type: "book";
  contentId: string;
  versionId: string;
  version: number;
  title: string;
  category: string;
  locale: string;
  coverAssetId: string;
  assets: readonly string[];
  pageCount: number;
  available: boolean;
  dataOrigin: "synthetic" | "real";
  unavailableAssetIds: readonly string[];
  publishedAt: string;
  validFrom: string;
  expiresAt: string | null;
}
export interface Page {
  pageId: string;
  pageIndex: number;
  text: string;
  imageAssetId: string;
  audioAssetId: string;
  prompts: { readAlong: string; question: string; expression: string; creation: string };
}
export interface Asset {
  assetId: string;
  versionId: string;
  mime: string;
  byteSize: number;
  sha256: string;
  url: string;
}
export interface BookDetail extends Book {
  pages: readonly Page[];
  assetRefs: readonly Asset[];
}
export interface DraftEdit {
  pageId: string;
  tool: Tool;
  text: string;
}
export interface Draft extends DraftEdit {
  pageIndex: number;
}
export interface Progress {
  childId: string;
  actorId: string;
  bookVersionId: string;
  revision: number;
  pageCount: number;
  pageIndex: number;
  toolDraft: { entries: readonly Draft[] } | null;
  createdAt: string | null;
  updatedAt: string | null;
  createdBy: string | null;
}
export interface Save {
  pageIndex: number;
  expectedRevision: number;
  toolDraft?: DraftEdit;
}
export interface ShelfBook {
  childId: string;
  actorId: string;
  bookVersionId: string;
  pageIndex: number;
  pageCount: number;
  revision: number;
  updatedAt: string;
  title: string | null;
  coverAssetId: string | null;
  status: "available" | "unavailable";
  reason: string | null;
}
export interface Meta {
  requestId: string;
  serverTime: string;
  revision: number | null;
  operationId: string | null;
  hasMore: boolean;
  nextCursor: string | null;
}
export interface Reply<T> {
  data: T;
  meta: Meta;
  cacheUntil?: string;
}
export interface Subject {
  childId: string;
  actorId: string;
}
