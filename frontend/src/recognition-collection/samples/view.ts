import { sameId } from "../../grants/api/primitives.ts";
import { action, el, icon } from "../../reading/ui/dom.ts";
import type { CaptureContext, SampleView } from "../capture/contracts.ts";
import { controls } from "../view.ts";
import "./styles.css";

const seconds = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 });
const time = new Intl.DateTimeFormat("zh-CN", { dateStyle: "short", timeStyle: "medium" });

export function sampleSummary(sample: SampleView): string {
  const status = sample.confirmed ? "已确认" : "合格待确认";
  return sample.quality
    ? `${status} · ${seconds.format(sample.quality.metrics.durationMs / 1000)} 秒`
    : status;
}

export function sampleVersion(sample: SampleView): string {
  return `${sampleSummary(sample)} · ${time.format(new Date(sample.createdAt))} · 版本 ${sample.revision}`;
}

export function normalizedReason(value: string): string {
  return value
    .replace(/^[\p{White_Space}\u001c-\u001f]+|[\p{White_Space}\u001c-\u001f]+$/gu, "")
    .normalize("NFC");
}

export function validReason(reason: string): boolean {
  return reason.length > 0 && [...reason].length <= 2000 && !/[\u0000\p{Surrogate}]/u.test(reason);
}

export class SampleList {
  private readonly count = el("p");
  private readonly list = el("ul", undefined, "sample-list");
  private readonly empty = el("p", "这份草稿还没有可查看的合格样本。", "surface sample-empty");
  private readonly notice = el("p", undefined, "sample-notice");
  private readonly availability = el("p", undefined, "sample-notice");

  constructor(root: HTMLElement) {
    const intro = el("div", undefined, "intro samples-intro");
    intro.append(el("h2", "采集样本"), this.count);
    this.count.setAttribute("role", "status");
    this.notice.setAttribute("role", "status");
    this.list.setAttribute("aria-label", "可查看的合格样本");
    const limit = el("p", "适配任务服务尚未接入，最低样本条件仍待批准。", "sample-notice");
    root.replaceChildren(intro, this.list, this.empty, this.notice, this.availability, limit);
  }

  show(context: CaptureContext, inspect: (sample: SampleView) => void): void {
    const samples = context.samples.filter((sample) => sample.status === "accepted");
    const focused = this.list.contains(document.activeElement)
      ? (document.activeElement as HTMLButtonElement).dataset.sampleId
      : undefined;
    let restore: HTMLButtonElement | undefined;
    this.list.replaceChildren();
    for (const item of context.plan.items) {
      for (const sample of samples.filter((candidate) => sameId(candidate.itemId, item.itemId))) {
        const row = el("li");
        const button = action("", () => inspect(sample), "entry sample-entry");
        const symbol = icon("play");
        symbol.classList.add("entry-icon");
        const text = el("span", item.text, "entry-label");
        text.append(el("small", sampleSummary(sample)));
        const link = el("span", "试听", "sample-link");
        link.append(icon("caret-right"));
        button.dataset.sampleId = sample.sampleId;
        button.setAttribute("aria-haspopup", "dialog");
        button.append(symbol, text, link);
        row.append(button);
        this.list.append(row);
        if (sample.sampleId === focused) restore = button;
      }
    }
    this.empty.hidden = samples.length > 0;
    const confirmed = context.collection.confirmedItemIds.length;
    const total = context.plan.items.length;
    this.count.textContent = `已确认 ${confirmed} / ${total} 题 · 可查看的合格样本 ${samples.length} 条`;
    const remaining = confirmed < total;
    this.availability.textContent = !total
      ? "这份计划暂无题目。"
      : !remaining
        ? "这份计划的题目已全部确认。"
        : context.recordingAvailable
          ? ""
          : (context.unavailableReason ?? "当前录音条件不可用，可以稍后继续。");
    this.availability.hidden = !this.availability.textContent;
    if (focused) (restore ?? controls.heading).focus({ preventScroll: true });
  }

  feedback(message: string): void {
    this.notice.hidden = !message;
    if (this.notice.textContent !== message) this.notice.textContent = message;
  }

  focus(sampleId: string): void {
    const row = this.list.querySelector<HTMLButtonElement>(`[data-sample-id="${sampleId}"]`);
    (row ?? controls.heading).focus({ preventScroll: true });
  }
}
