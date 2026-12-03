import { remainingOfflineTime, type AccessClock } from "../../child-context/offline-access.ts";
import { sameId } from "../../grants/api/primitives.ts";
import type { PracticeContent, PracticeItem } from "../api/catalog.ts";
import type { ChildBinding } from "../api/transport.ts";
import { ScenarioIllustrations, uncachedIllustration } from "./illustrations.ts";

type ScenarioScope = ChildBinding & Pick<PracticeContent, "dataOrigin">;
type ScenarioItem = Extract<PracticeItem, { readonly kind: "scenario" }>;

interface Entry {
  readonly child: ChildBinding;
  readonly content: PracticeContent;
  readonly deadline: AccessClock;
  readonly drafts: Map<string, Map<string, string>>;
  readonly illustrations: ScenarioIllustrations;
}

interface TrainingRef {
  readonly contentVersionId: string;
  readonly trainingSessionId: string | null;
  readonly taskInstanceId: string | null;
}

export interface ScenarioDrafts {
  read(itemId: string): string | undefined;
  write(itemId: string, text: string): void;
}

function snapshot(content: PracticeContent): PracticeContent {
  const {
    kind,
    type,
    category,
    versionId,
    version,
    title,
    itemCount,
    dataOrigin,
    reviewStatus,
    available,
  } = content;
  const items = content.items.filter((item): item is ScenarioItem => item.kind === "scenario");
  return {
    kind,
    type,
    category,
    versionId,
    version,
    title,
    itemCount,
    dataOrigin,
    reviewStatus,
    available,
    items: items.map((item) => ({
      kind: "scenario",
      itemId: item.itemId,
      prompt: item.prompt,
      referenceExpressions: [...item.referenceExpressions],
      acceptedResponseRule: item.acceptedResponseRule,
      allowSkip: item.allowSkip,
      audioAssetId: item.audioAssetId,
      imageAssetId: item.imageAssetId,
      text: item.prompt,
      pinyin: "",
      mouthHint: item.acceptedResponseRule,
      mouthImageAssetId: null,
      audioUrl: null,
      imageUrl: null,
      mouthImageUrl: null,
    })),
  };
}

export class ScenarioOfflineCache {
  private readonly entries = new Map<string, Entry>();
  private timer: number | undefined;

  constructor(private readonly expired: () => void) {}

  private visible(entry: Entry, child: ChildBinding): boolean {
    return (
      sameId(entry.child.childId, child.childId) &&
      sameId(entry.child.sessionId, child.sessionId) &&
      remainingOfflineTime(entry.deadline) > 0
    );
  }

  private entry(child: ChildBinding, versionId: string): Entry | undefined {
    const entry = this.entries.get(versionId.toLowerCase());
    return entry && this.visible(entry, child) ? entry : undefined;
  }

  list(child: ChildBinding | undefined): readonly PracticeContent[] {
    if (!child) return [];
    return Array.from(this.entries.values())
      .filter((entry) => this.visible(entry, child))
      .map((entry) => entry.content);
  }

  remember(child: ScenarioScope, content: PracticeContent, deadline: AccessClock | null): void {
    if (
      !deadline ||
      remainingOfflineTime(deadline) <= 0 ||
      content.kind !== "scenarios" ||
      content.dataOrigin !== child.dataOrigin ||
      !content.available ||
      content.reviewStatus !== "approved" ||
      content.items.length === 0 ||
      content.items.some((item) => item.kind !== "scenario")
    ) {
      this.forget(content.versionId);
      return;
    }
    const key = content.versionId.toLowerCase();
    const previous = this.entry(child, content.versionId);
    const reusable =
      previous &&
      previous.content.version === content.version &&
      previous.content.dataOrigin === child.dataOrigin
        ? previous
        : undefined;
    if (!reusable) this.remove(key);
    this.entries.set(key, {
      child: { childId: child.childId, sessionId: child.sessionId },
      content: snapshot(content),
      deadline,
      drafts: reusable?.drafts ?? new Map(),
      illustrations: new ScenarioIllustrations(content.items, reusable?.illustrations),
    });
    this.watchForLeaving();
    this.schedule();
  }

  cover(child: ChildBinding | undefined, versionId: string): string | null {
    return child ? (this.entry(child, versionId)?.illustrations.cover() ?? null) : null;
  }

  illustration(child: ChildBinding, versionId: string, assetId: string | null): string | null {
    return this.entry(child, versionId)?.illustrations.url(assetId) ?? null;
  }

  loadIllustration(child: ChildBinding, versionId: string, assetId: string, signal: AbortSignal) {
    const entry = this.entry(child, versionId);
    return entry
      ? entry.illustrations.load(assetId, signal, () => this.entry(child, versionId) === entry)
      : Promise.resolve(uncachedIllustration);
  }

  clearIllustrations(child: ChildBinding, versionId: string): void {
    this.entry(child, versionId)?.illustrations.dispose();
  }

  drafts(child: ChildBinding, training: TrainingRef, verified = false): ScenarioDrafts | undefined {
    const { contentVersionId, trainingSessionId, taskInstanceId } = training;
    if (!trainingSessionId) return;
    const key = `${trainingSessionId.toLowerCase()}:${taskInstanceId?.toLowerCase() ?? ""}`;
    const entry = this.entry(child, contentVersionId);
    if (!entry) return;
    const group = entry.drafts.get(key) ?? (verified ? new Map<string, string>() : undefined);
    if (!group) return;
    entry.drafts.set(key, group);
    const active = () => this.entry(child, contentVersionId)?.drafts.get(key) === group;
    return {
      read: (itemId) => (active() ? group.get(itemId.toLowerCase()) : undefined),
      write: (itemId, text) => {
        if (!active()) return;
        const itemKey = itemId.toLowerCase();
        if (text.trim() && text.length <= 2000) group.set(itemKey, text);
        else group.delete(itemKey);
        this.watchForLeaving();
      },
    };
  }

  private remove(key: string): void {
    const entry = this.entries.get(key);
    entry?.illustrations.dispose();
    for (const group of entry?.drafts.values() ?? []) group.clear();
    entry?.drafts.clear();
    this.entries.delete(key);
  }

  forget(versionId: string): void {
    this.remove(versionId.toLowerCase());
    this.watchForLeaving();
    this.schedule();
  }

  clear(): void {
    for (const key of this.entries.keys()) this.remove(key);
    this.watchForLeaving();
    this.schedule();
  }

  private schedule(): void {
    window.clearTimeout(this.timer);
    let next = Infinity;
    for (const entry of this.entries.values())
      next = Math.min(next, remainingOfflineTime(entry.deadline));
    if (next === Infinity) return;
    this.timer = window.setTimeout(
      () => {
        for (const [key, entry] of this.entries)
          if (remainingOfflineTime(entry.deadline) <= 0) this.remove(key);
        this.watchForLeaving();
        this.schedule();
        this.expired();
      },
      Math.max(1, Math.ceil(next)),
    );
  }

  private hasDrafts(): boolean {
    for (const entry of this.entries.values()) {
      if (remainingOfflineTime(entry.deadline) <= 0) continue;
      for (const group of entry.drafts.values()) if (group.size > 0) return true;
    }
    return false;
  }

  private readonly warn = (event: BeforeUnloadEvent): void => {
    if (!this.hasDrafts()) return;
    event.preventDefault();
    event.returnValue = "当前情景有尚未提交的文字。";
  };

  private watchForLeaving(): void {
    if (this.hasDrafts()) window.addEventListener("beforeunload", this.warn);
    else window.removeEventListener("beforeunload", this.warn);
  }
}
