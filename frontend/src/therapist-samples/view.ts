import { sameId } from "../grants/api/primitives.ts";
import type { SampleAudio } from "./audio.ts";
import type { Annotation, Detail, Inference, Segment } from "./contracts.ts";
import { annotationStatuses, annotationTypes, sources } from "./contracts.ts";
import { button, dateTime, element, link } from "./elements.ts";

const models = { general: "共用识别模型", personal: "个人适配模型", unknown: "识别模型" } as const;
const quality = {
  quality_pending: "正在检查样本质量",
  quality_failed: "质量检查未完成",
  accepted: "质量检查通过",
  rejected: "质量检查未通过",
} as const;

export function sampleTitle(detail: Detail): string {
  const { sample, mediaAccess } = detail;
  const facts = [
    sources[sample.source],
    dateTime(sample.createdAt),
    `样本 ${sample.sampleId.slice(-8)}`,
  ];
  if (mediaAccess.durationMs !== null) facts.push(`${mediaAccess.durationMs / 1000} 秒`);
  if (sample.qualityStatus) facts.push(quality[sample.qualityStatus]);
  if (sample.confirmed) facts.push("采集已确认");
  if (sample.dataOrigin === "synthetic") facts.push("合成档案环境");
  return facts.join(" · ");
}

export function inferences(
  detail: Detail,
  chosenId: string | null,
  annotationPath?: (inferenceId: string) => string,
): HTMLElement {
  const region = element("section");
  region.append(element("h3", "模型原始输出（只读）"));
  if (!detail.inferences.length) {
    const message =
      detail.inferenceStatus === "pending"
        ? "识别任务正在处理，稍后可以刷新样本。"
        : "当前样本没有可核验的识别输出。";
    region.append(element("p", message, "sample-message"));
    return region;
  }
  const grid = element("div", "", "sample-models");
  for (const inference of detail.inferences) {
    const item = element("article", "", "sample-model");
    if (chosenId && sameId(chosenId, inference.inferenceId))
      item.classList.add("sample-model-selected");
    const score =
      inference.confidence !== null
        ? `置信度 ${inference.confidence.toLocaleString("zh-CN", { maximumFractionDigits: 4 })}`
        : "置信度未知";
    item.append(
      element("h4", models[inference.modelKind]),
      element("p", inference.rawText, "sample-verbatim"),
      element("p", score, "sample-message"),
      element("p", `版本 ${inference.modelVersionId}`, "sample-model-version"),
      element("p", dateTime(inference.createdAt), "sample-model-version"),
    );
    if (annotationPath) item.append(link("按此版本纠错", annotationPath(inference.inferenceId)));
    grid.append(item);
  }
  region.append(grid);
  return region;
}

function describeSegment(segment: Segment): string {
  return `/${segment.phoneme}/ · ${segment.startMs / 1000}–${segment.endMs / 1000} 秒`;
}

export function segments(
  detail: Detail,
  audio: SampleAudio,
  annotationPath: (inferenceId?: string) => string,
): HTMLElement {
  const panel = element("section", "", "plan-card sample-card");
  panel.append(element("h2", "发音片段"));
  if (detail.mediaAccess.status !== "available") {
    panel.append(element("p", "获得原音访问权限后，可查看来源提供的时间片。", "sample-message"));
  } else if (!detail.inferences.some((result) => result.segments.length > 0)) {
    panel.append(
      element("p", "当前没有可核验的音素时间片。可在原音上选择时间段试听。", "sample-message"),
    );
  } else {
    const list = element("ul", "", "sample-list");
    for (const result of detail.inferences) {
      for (const segment of result.segments)
        list.append(segmentItem(audio, result, segment, annotationPath));
    }
    panel.append(list);
  }
  panel.append(link("转人工标注", annotationPath(), true));
  return panel;
}

function segmentItem(
  audio: SampleAudio,
  result: Inference,
  segment: Segment,
  annotationPath: (id: string) => string,
): HTMLLIElement {
  const row = element("li");
  const dialog = element("dialog", "", "plan-dialog sample-dialog");
  const title = element("h3", "音素片段");
  title.id = `segment-${crypto.randomUUID()}`;
  dialog.setAttribute("aria-labelledby", title.id);
  const entry = button(describeSegment(segment), () => dialog.showModal());
  entry.setAttribute("aria-haspopup", "dialog");
  const target = link("转人工标注", annotationPath(result.inferenceId), true);
  target.addEventListener("click", () => dialog.close());
  const actions = element("div", "", "sample-actions");
  actions.append(
    button("关闭", () => dialog.close()),
    button("试听片段", () => audio.play(segment)),
    button("停止片段", () => audio.stop()),
    target,
  );
  dialog.append(
    title,
    element("p", describeSegment(segment)),
    element("p", result.modelVersionId),
    actions,
  );
  dialog.addEventListener("close", () => audio.stop());
  row.append(entry, dialog);
  return row;
}

export function annotationText(item: Annotation, userId: string): HTMLElement {
  const section = element("section", "", "sample-revision");
  const title = `修订 ${item.revision} · ${annotationStatuses[item.status]}`;
  section.append(
    element("h3", title),
    element("p", item.confirmedText, "sample-verbatim"),
    element(
      "p",
      item.types.map((type) => annotationTypes[type]).join("、") || "未标记错误类型",
      "sample-message",
    ),
    element(
      "p",
      `${sameId(item.authorId, userId) ? "本人标注" : "同机构标注"} · ${dateTime(item.createdAt)}`,
      "sample-message",
    ),
  );
  if (item.note) section.append(element("p", item.note, "sample-verbatim"));
  if (item.reviewedAt) {
    section.append(
      element(
        "p",
        `${item.reviewerId && sameId(item.reviewerId, userId) ? "本人复核" : "同机构复核"} · ${dateTime(item.reviewedAt)}`,
        "sample-message",
      ),
    );
  }
  if (item.status === "approved" && item.approvalEventId) {
    section.append(element("p", `批准事件 ${item.approvalEventId}`, "sample-message"));
  }
  if (item.reviewReason) {
    section.append(
      element("strong", item.status === "returned" ? "退回理由" : "复核说明"),
      element("p", item.reviewReason, "sample-verbatim"),
    );
  }
  return section;
}
