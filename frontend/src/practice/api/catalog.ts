import {
  isList,
  isOrigin,
  isPositiveInteger,
  isRevision,
  isTimestamp,
  isUuid,
  nullable,
  sameId,
  uniqueIds,
} from "../../grants/api/primitives.ts";
import { object } from "../../plans/contracts.ts";
import { practiceKind } from "../routes.ts";
import type { PracticeKind } from "../routes.ts";
import { PracticeError, request } from "./transport.ts";

export interface ContentVersion {
  readonly type: string;
  readonly category: string;
  readonly versionId: string;
  readonly version: number;
  readonly title: string;
  readonly itemCount: number;
  readonly dataOrigin: "real" | "synthetic";
  readonly reviewStatus: "approved";
  readonly available: boolean;
}

export interface WordBlock {
  readonly blockId: string;
  readonly text: string;
}

interface Item {
  readonly kind: "phoneme" | "word" | "sentence";
  readonly itemId: string;
  readonly text: string;
  readonly pinyin: string;
  readonly mouthHint: string;
  readonly audioAssetId: string;
  readonly imageAssetId: string;
  readonly mouthImageAssetId: string | null;
  readonly wordBlocks?: readonly WordBlock[];
}

interface ScenarioStep {
  readonly kind: "scenario";
  readonly itemId: string;
  readonly prompt: string;
  readonly referenceExpressions: readonly string[];
  readonly acceptedResponseRule: string;
  readonly allowSkip: boolean;
  readonly audioAssetId: string;
  readonly imageAssetId: string | null;
}

interface Asset {
  readonly assetId: string;
  readonly versionId: string;
  readonly mime: "audio/wav" | "image/jpeg" | "image/png" | "image/webp";
  readonly url: string;
  readonly byteSize?: unknown;
}

export interface ScenarioIllustrationSource {
  readonly url: string;
  readonly mime: Exclude<Asset["mime"], "audio/wav">;
  readonly byteSize: number;
}

interface ContentDetail extends ContentVersion {
  readonly items: readonly (Item | ScenarioStep)[];
  readonly assetRefs: readonly Asset[];
  readonly expiresAt?: string | null;
}

interface Media {
  readonly audioUrl: string | null;
  readonly imageUrl: string | null;
  readonly mouthImageUrl: string | null;
}

type PreparedScenarioStep = ScenarioStep & {
  readonly text: string;
  readonly pinyin: string;
  readonly mouthHint: string;
  readonly mouthImageAssetId: null;
  readonly illustration?: ScenarioIllustrationSource;
};
export type PracticeItem = (Item | PreparedScenarioStep) & Media;

export interface PracticeContent extends ContentVersion {
  readonly kind: PracticeKind;
  readonly items: readonly PracticeItem[];
}

function text(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0 && !value.includes("\0");
}

function version(value: unknown): value is ContentVersion {
  return (
    object(value) &&
    text(value.type) &&
    text(value.category) &&
    isUuid(value.versionId) &&
    isPositiveInteger(value.version) &&
    text(value.title) &&
    isRevision(value.itemCount) &&
    isOrigin(value.dataOrigin) &&
    value.reviewStatus === "approved" &&
    typeof value.available === "boolean"
  );
}

function item(value: unknown): value is Item | ScenarioStep {
  if (!object(value) || !isUuid(value.itemId) || !isUuid(value.audioAssetId)) return false;
  if (value.kind === "scenario") {
    return (
      text(value.prompt) &&
      isList(value.referenceExpressions, text) &&
      value.referenceExpressions.length > 0 &&
      text(value.acceptedResponseRule) &&
      typeof value.allowSkip === "boolean" &&
      nullable(value.imageAssetId, isUuid)
    );
  }
  return (
    (value.kind === "phoneme" || value.kind === "word" || value.kind === "sentence") &&
    text(value.text) &&
    text(value.pinyin) &&
    text(value.mouthHint) &&
    isUuid(value.imageAssetId) &&
    nullable(value.mouthImageAssetId, isUuid) &&
    (value.kind !== "sentence" ||
      (isList(value.wordBlocks, block) &&
        value.wordBlocks.length > 0 &&
        uniqueIds(value.wordBlocks.map((entry) => entry.blockId))))
  );
}

function block(value: unknown): value is WordBlock {
  return object(value) && isUuid(value.blockId) && text(value.text);
}

function asset(value: unknown): value is Asset {
  return (
    object(value) &&
    isUuid(value.assetId) &&
    isUuid(value.versionId) &&
    (value.mime === "audio/wav" ||
      value.mime === "image/jpeg" ||
      value.mime === "image/png" ||
      value.mime === "image/webp") &&
    value.url === `/api/v1/contents/${value.versionId}/assets/${value.assetId}`
  );
}

function detail(value: unknown): value is ContentDetail {
  return (
    object(value) &&
    isList(value.items, item) &&
    isList(value.assetRefs, asset) &&
    version(value) &&
    (value.expiresAt === undefined || nullable(value.expiresAt, isTimestamp)) &&
    value.items.length === value.itemCount &&
    uniqueIds(value.items.map((entry) => entry.itemId)) &&
    uniqueIds(value.assetRefs.map((entry) => entry.assetId)) &&
    value.items.every((entry) => entry.kind === value.type) &&
    value.assetRefs.every((entry) => sameId(entry.versionId, value.versionId))
  );
}

export async function catalogPage(kind: PracticeKind, cursor: string | null, signal: AbortSignal) {
  const types = {
    initials: "phoneme",
    finals: "phoneme",
    syllables: "phoneme",
    words: "word",
    sentences: "sentence",
    scenarios: "scenario",
  } satisfies Readonly<Record<PracticeKind, string>>;
  const type = types[kind];
  const query = new URLSearchParams({ type, locale: "zh-CN" });
  if (cursor) query.set("cursor", cursor);
  const reply = await request(`/contents?${query}`, 200, (value) => isList(value, version), signal);
  if (
    !uniqueIds(reply.data.map((entry) => entry.versionId)) ||
    (reply.cursor !== null && (reply.cursor === cursor || !reply.data.length))
  )
    throw new PracticeError("无法核对审核内容目录的版本或翻页资料。");
  return {
    versions: reply.data.filter((entry) => practiceKind(entry.type, entry.category) === kind),
    cursor: reply.cursor,
  };
}

export async function readContentVersion(
  versionId: string,
  signal: AbortSignal,
): Promise<ContentVersion> {
  const { data } = await request(`/contents/${versionId}`, 200, version, signal);
  if (!sameId(data.versionId, versionId)) throw new PracticeError("课程版本与任务绑定不一致。");
  return data;
}

export async function readPracticeContent(
  versionId: string,
  signal: AbortSignal,
): Promise<PracticeContent> {
  return (await readPracticeContentReply(versionId, signal)).content;
}

export async function readPracticeContentReply(versionId: string, signal: AbortSignal) {
  const { data, serverTime } = await request(`/contents/${versionId}`, 200, detail, signal);
  const kind = practiceKind(data.type, data.category);
  if (!sameId(data.versionId, versionId) || !kind)
    throw new PracticeError("课程版本或分类与本次练习不一致。");
  if (!data.available) throw new PracticeError("这个版本的题目资源暂时不可用。");
  const assets = new Map(data.assetRefs.map((entry) => [entry.assetId.toLowerCase(), entry]));
  function media(id: string | null, audio: boolean): string | null {
    const entry = id ? assets.get(id.toLowerCase()) : undefined;
    return entry && (audio ? entry.mime === "audio/wav" : entry.mime.startsWith("image/"))
      ? entry.url
      : null;
  }
  const content: PracticeContent = {
    ...data,
    kind,
    items: data.items.map((entry) => {
      const audioUrl = media(entry.audioAssetId, true);
      const imageUrl = media(entry.imageAssetId, false);
      if (entry.kind === "scenario") {
        const image = entry.imageAssetId ? assets.get(entry.imageAssetId.toLowerCase()) : undefined;
        const illustration =
          image && image.mime !== "audio/wav" && isPositiveInteger(image.byteSize)
            ? { url: image.url, mime: image.mime, byteSize: image.byteSize }
            : undefined;
        return {
          ...entry,
          text: entry.prompt,
          pinyin: "",
          mouthHint: entry.acceptedResponseRule,
          mouthImageAssetId: null,
          audioUrl,
          imageUrl,
          mouthImageUrl: null,
          illustration,
        };
      }
      return { ...entry, audioUrl, imageUrl, mouthImageUrl: media(entry.mouthImageAssetId, false) };
    }),
  };
  return { content, expiresAt: data.expiresAt, serverTime };
}
