import {
  isList,
  isRevision,
  isTimestamp,
  isUuid,
  sameId,
  uniqueIds,
} from "../../grants/api/primitives.ts";
import { control } from "../../training-delivery/page.ts";
import { PlanError, request } from "../api.ts";
import { isDay, object } from "../contracts.ts";

interface Entry {
  readonly completionEventId: string;
  readonly endedAt: string;
  readonly completedOn: string;
  readonly kind: "plan" | "free";
  readonly effectiveDurationMs: number;
  readonly completedItemCount: number;
  readonly skippedItemCount: number;
}

const panel = control("therapist-training-history", HTMLDetailsElement);
const rows = control("therapist-history-rows", HTMLUListElement);
const status = control("therapist-history-status", HTMLParagraphElement);
const more = control("therapist-history-more", HTMLButtonElement);
const duration = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });

function entry(value: unknown): value is Entry {
  return (
    object(value) &&
    isUuid(value.completionEventId) &&
    isTimestamp(value.endedAt) &&
    isDay(value.completedOn) &&
    (value.kind === "plan" || value.kind === "free") &&
    isRevision(value.effectiveDurationMs) &&
    isRevision(value.completedItemCount) &&
    isRevision(value.skippedItemCount)
  );
}

function row(value: Entry, clock: Intl.DateTimeFormat): HTMLLIElement {
  const item = document.createElement("li");
  const time = document.createElement("time");
  time.dateTime = value.endedAt;
  time.textContent = `${value.completedOn} ${clock.format(new Date(value.endedAt))}`;
  const summary = document.createElement("span");
  const kind = value.kind === "plan" ? "计划训练" : "自由练习";
  const elapsed = value.effectiveDurationMs;
  const length =
    elapsed >= 60_000
      ? `${duration.format(elapsed / 60_000)} 分钟`
      : `${duration.format(elapsed / 1_000)} 秒`;
  const skipped = value.skippedItemCount ? `，跳过 ${value.skippedItemCount} 题` : "";
  summary.textContent = `${kind} · 有效时长 ${length} · 完成 ${value.completedItemCount} 题${skipped}`;
  item.append(time, summary);
  return item;
}

export function clearTrainingHistory(): void {
  panel.open = false;
  panel.hidden = true;
  rows.replaceChildren();
  status.textContent = "";
  more.hidden = true;
}

export function showTrainingHistory(orgId: string, childId: string, signal: AbortSignal): void {
  if (signal.aborted) return;
  panel.hidden = false;
  const seen = new Set<string>();
  let cursor: string | null = null;
  let busy = false;
  let loaded = false;

  async function load(): Promise<void> {
    if (busy || signal.aborted) return;
    busy = more.disabled = true;
    status.textContent = "正在读取训练流水…";
    const query = new URLSearchParams({ limit: "20" });
    if (cursor) query.set("after", cursor);
    try {
      const { data, meta } = await request(
        `/children/${childId}/training-history?${query}`,
        orgId,
        signal,
      );
      signal.throwIfAborted();
      if (
        !object(data) ||
        !isUuid(data.childId) ||
        !sameId(data.childId, childId) ||
        !isUuid(data.orgId) ||
        !sameId(data.orgId, orgId) ||
        typeof data.timezone !== "string" ||
        !isList(data.entries, entry) ||
        data.entries.length > 20
      )
        throw new PlanError("无法核对当前儿童的训练流水。");
      const ids = data.entries.map((item) => item.completionEventId.toLowerCase());
      const next = meta.nextCursor;
      if (
        !uniqueIds(ids) ||
        ids.some((id) => seen.has(id)) ||
        (next !== null && (!isUuid(next) || !sameId(ids.at(-1) ?? "", next)))
      )
        throw new PlanError("无法核对训练流水的翻页位置。");
      const clock = new Intl.DateTimeFormat("zh-CN", {
        timeZone: data.timezone,
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23",
      });
      rows.append(...data.entries.map((item) => row(item, clock)));
      for (const id of ids) seen.add(id);
      cursor = next;
      loaded = true;
      status.textContent = seen.size ? "" : "这个儿童还没有已完成的训练。";
      more.textContent = "加载更早的训练";
      more.hidden = next === null;
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof PlanError && [401, 403, 404].includes(error.status)) {
        rows.replaceChildren();
        status.textContent = "当前权限无法读取该儿童的训练流水。";
        loaded = more.hidden = true;
      } else {
        if (error instanceof PlanError && error.status === 422 && cursor) {
          cursor = null;
          seen.clear();
          rows.replaceChildren();
        }
        status.textContent = "暂时无法读取训练流水。";
        more.textContent = "重试";
        more.hidden = false;
      }
    } finally {
      if (!signal.aborted) busy = more.disabled = false;
    }
  }

  panel.addEventListener(
    "toggle",
    () => {
      if (panel.open && !loaded) void load();
    },
    { signal },
  );
  more.addEventListener("click", () => void load(), { signal });
}
