import { categories } from "./api.ts";
import type { ExpressionRecord } from "./api.ts";

export function element<T extends HTMLElement = HTMLElement>(id: string): T {
  const node = document.getElementById(id);
  if (!node) throw new Error(`缺少表达记录页面元素 ${id}`);
  return node as T;
}

export function notice(node: HTMLElement, message: string): void {
  node.textContent = message;
  node.hidden = !message;
}

const seconds = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 });

export function datesIn(timeZone: string): Intl.DateTimeFormat {
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
}

export function recordMetadata(record: ExpressionRecord, dates: Intl.DateTimeFormat): string[] {
  const parts = dates.formatToParts(new Date(record.occurredAt));
  const date = ["year", "month", "day"].map(
    (type) => parts.find((part) => part.type === type)?.value,
  );
  const values = [date.join("-"), categories[record.category]];
  if (record.durationMs !== null) values.push(`${seconds.format(record.durationMs / 1000)} 秒`);
  return values;
}

function icon(classes: string): HTMLElement {
  const node = document.createElement("i");
  node.className = `ph-bold ${classes}`;
  node.setAttribute("aria-hidden", "true");
  return node;
}

export function recordRow(
  record: ExpressionRecord,
  dates: Intl.DateTimeFormat,
  open: (record: ExpressionRecord, opener: HTMLButtonElement) => void,
): HTMLLIElement {
  const row = document.createElement("li");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "record-card";
  button.setAttribute("aria-haspopup", "dialog");

  const leading = document.createElement("span");
  leading.className = "record-icon";
  leading.append(icon("ph-chat-text"));

  const summary = document.createElement("span");
  summary.className = "record-summary";
  const title = document.createElement("span");
  title.className = "record-text";
  title.textContent = record.confirmedText;
  const metadata = document.createElement("span");
  metadata.className = "record-meta";
  const [date, ...labels] = recordMetadata(record, dates);
  const time = document.createElement("time");
  time.dateTime = record.occurredAt;
  time.textContent = date ?? "";
  metadata.append(time, ` · ${labels.join(" · ")}`);
  summary.append(title, metadata);

  const arrow = document.createElement("span");
  arrow.className = "record-arrow";
  arrow.append(icon("ph-caret-right"));
  button.append(leading, summary, arrow);
  button.addEventListener("click", () => open(record, button));
  row.append(button);
  return row;
}
