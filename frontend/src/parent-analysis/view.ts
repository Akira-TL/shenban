import { onboardingReturnPath } from "../account/return.ts";
import type { GuardianSession } from "../parent-overview/access.ts";
import { childPath } from "../parent-overview/selection.ts";
import { TrendChart } from "../parent-trends/chart.ts";
import type { Trends } from "../parent-trends/contracts.ts";
import { isDay } from "../plans/contracts.ts";
import type { ChildChoice } from "../recognition-profile/access.ts";
import { audioLabels, type AnalysisAudioScope, type AudioClip, type ExampleClip } from "./api.ts";
import {
  validDates,
  type AnalysisVersion,
  type Analysis,
  type AnalysisDates,
  type AnalysisExample,
} from "./contracts.ts";
import { errorRows, errorSummary, overall, phonemeRow, proof, summary } from "./metrics.ts";

export type NoticeAction = "retry" | "account" | "versions";

interface Actions {
  readonly select: (childId: string) => void;
  readonly dates: (dates: AnalysisDates | null) => void;
  readonly version: (version: string | null) => void;
  readonly tabChanged: () => void;
  readonly retry: () => void;
  readonly stop: () => void;
  readonly toggle: (clip: ExampleClip, control: (stoppable: boolean) => void) => void;
}

function control<T extends HTMLElement>(name: string, type: { new (): T }): T {
  const element = document.getElementById(`analysis-${name}`);
  if (!(element instanceof type)) throw new Error(`音节分析页面缺少控件 ${name}。`);
  return element;
}

const tabs = ["phonemes", "errors", "examples"] as const;

export class AnalysisView {
  private readonly selected = control("child", HTMLSelectElement);
  private readonly recent = control("recent", HTMLButtonElement);
  private readonly form = control("dates", HTMLFormElement);
  private readonly start = control("start", HTMLInputElement);
  private readonly end = control("end", HTMLInputElement);
  private readonly apply = control("apply", HTMLButtonElement);
  private readonly dateError = control("date-error", HTMLParagraphElement);
  private readonly tabButtons = tabs.map((name) => control(`${name}-tab`, HTMLButtonElement));
  private readonly panels = tabs.map((name) => control(name, HTMLElement));
  private readonly feedback = control("feedback", HTMLDivElement);
  private readonly message = control("notice", HTMLParagraphElement);
  private readonly retry = control("retry", HTMLButtonElement);
  private readonly account = control("account", HTMLAnchorElement);
  private readonly report = control("report", HTMLDivElement);
  private readonly period = control("period", HTMLParagraphElement);
  private readonly updated = control("updated", HTMLTimeElement);
  private readonly sampleCount = control("sample-count", HTMLElement);
  private readonly versionControl = control("version-control", HTMLLabelElement);
  private readonly versionPicker = control("version-picker", HTMLSelectElement);
  private readonly trendNotice = control("trend-status", HTMLParagraphElement);
  private readonly trendChart = new TrendChart(control("trend-chart", HTMLDivElement), "dialog");
  private readonly summary = control("summary", HTMLParagraphElement);
  private readonly overall = control("overall", HTMLParagraphElement);
  private readonly algorithm = control("algorithm", HTMLElement);
  private readonly calculation = control("calculation", HTMLElement);
  private readonly proof = control("proof", HTMLDetailsElement);
  private readonly proofList = control("proof-list", HTMLUListElement);
  private readonly phonemeList = control("phoneme-list", HTMLUListElement);
  private readonly phonemeNote = control("phoneme-note", HTMLParagraphElement);
  private readonly explain = control("explain", HTMLButtonElement);
  private readonly explanation = control("explanation", HTMLDialogElement);
  private readonly explanationPeriod = control("explanation-period", HTMLParagraphElement);
  private readonly explanationEvidence = control("explanation-evidence", HTMLParagraphElement);
  private readonly explanationPlan = control("explanation-plan", HTMLAnchorElement);
  private readonly errorNote = control("error-note", HTMLParagraphElement);
  private readonly errorList = control("error-list", HTMLUListElement);
  private readonly examples = control("example-list", HTMLUListElement);
  private readonly emptyExamples = control("example-empty", HTMLParagraphElement);
  private readonly playback = control("audio-status", HTMLParagraphElement);
  private readonly plan = control("plan", HTMLAnchorElement);
  private readonly links = [
    { element: control("back", HTMLAnchorElement), path: "/parent" },
    { element: control("home", HTMLAnchorElement), path: "/parent" },
    { element: control("training", HTMLAnchorElement), path: "/parent/training" },
    { element: control("reports", HTMLAnchorElement), path: "/parent/reports" },
    { element: control("messages", HTMLAnchorElement), path: "/parent/messages" },
    { element: control("me", HTMLAnchorElement), path: "/parent/me" },
  ];

  private tab = 0;
  private noticeAction: NoticeAction | undefined;

  constructor(private readonly actions: Actions) {
    this.selected.addEventListener("change", () => actions.select(this.selected.value));
    this.recent.addEventListener("click", () => actions.dates(null));
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (this.apply.disabled) return;
      const dates = validDates(this.start.value, this.end.value);
      if (dates) actions.dates(dates);
      else {
        this.dateIssue("请选择有效的开始和结束日期，结束日期须在开始日期当天或之后。");
        (isDay(this.start.value) ? this.end : this.start).focus();
      }
    });
    this.form.addEventListener("input", () => this.dateIssue(""));
    this.retry.addEventListener("click", () => {
      if (this.noticeAction === "versions") actions.version(null);
      else actions.retry();
    });
    this.versionPicker.addEventListener("change", () =>
      actions.version(this.versionPicker.value || null),
    );
    this.explain.addEventListener("click", () => this.explanation.showModal());
    for (const [index, button] of this.tabButtons.entries()) {
      button.addEventListener("click", () => this.selectTab(index));
      button.addEventListener("keydown", (event) => this.tabKey(event, index));
    }
  }

  private selectTab(index: number): void {
    if (this.tab === index) return;
    this.actions.stop();
    this.tab = index;
    this.tabButtons.forEach((button, position) => {
      button.tabIndex = position === index ? 0 : -1;
      button.setAttribute("aria-selected", String(position === index));
    });
    this.panels.forEach((panel, position) => (panel.hidden = position !== index));
    this.actions.tabChanged();
  }

  private tabKey(event: KeyboardEvent, index: number): void {
    const last = this.tabButtons.length - 1;
    const targets = {
      ArrowLeft: index === 0 ? last : index - 1,
      ArrowRight: index === last ? 0 : index + 1,
      Home: 0,
      End: last,
    } as const;
    const target = targets[event.key as keyof typeof targets];
    if (typeof target !== "number") return;
    event.preventDefault();
    this.selectTab(target);
    this.tabButtons[target]?.focus();
  }

  setDateInputs(query: URLSearchParams): void {
    const start = query.get("start");
    const end = query.get("end");
    this.start.value = isDay(start) ? start : "";
    this.end.value = isDay(end) ? end : "";
    this.dateIssue("");
  }

  setRecent(recent: boolean): void {
    this.recent.setAttribute("aria-pressed", String(recent));
  }

  dateIssue(message: string): void {
    this.dateError.textContent = message;
    this.start.setAttribute("aria-invalid", String(!!message));
    this.end.setAttribute("aria-invalid", String(!!message));
  }

  setDirectory(choices: readonly ChildChoice[], childId: string | null): void {
    this.selected.replaceChildren(
      new Option(choices.length ? "选择孩子" : "暂无可用孩子", ""),
      ...choices.map((child) => new Option(child.nickname, child.childId)),
    );
    this.selected.disabled = !choices.length;
    this.setChild(childId);
  }

  setChild(childId: string | null): void {
    this.selected.value = childId ?? "";
    this.apply.disabled = this.recent.disabled = childId === null;
    for (const { element, path } of this.links) element.href = childPath(path, childId);
    if (childId) this.plan.href = childPath("/parent/training", childId);
    else this.plan.removeAttribute("href");
  }

  notice(message: string, action?: NoticeAction): void {
    this.noticeAction = action;
    this.message.textContent = message;
    this.feedback.hidden = !message;
    this.retry.hidden = action !== "retry" && action !== "versions";
    this.retry.textContent = action === "versions" ? "查看当前周期" : "重新读取";
    this.account.hidden = action !== "account";
    if (action === "account") {
      const scope = new URLSearchParams(location.search);
      scope.delete("analysisVersion");
      const current = new URLSearchParams({
        next: location.pathname + (scope.size ? `?${scope}` : ""),
      });
      const next = onboardingReturnPath(current.toString()) ?? "/parent/analysis";
      this.account.href = `/account?${new URLSearchParams({ next })}`;
    }
  }

  audioStatus(message: string): void {
    this.playback.textContent = message;
  }

  get trendsVisible(): boolean {
    return this.tab === 0;
  }

  trendStatus(message: string): void {
    this.trendNotice.textContent = message;
  }

  clearTrends(): void {
    this.trendChart.clear(true);
    this.trendStatus("");
  }

  showTrends(data: Trends | null): void {
    if (data) {
      this.trendStatus("");
      this.trendChart.show(data);
    } else {
      this.trendChart.clear(true);
      this.trendStatus("此周期暂无可查看的签发评估数据。");
    }
  }

  clear(): void {
    if (this.explanation.open) this.explanation.close();
    this.explanationPeriod.textContent = this.explanationEvidence.textContent = "";
    this.explanationPlan.removeAttribute("href");
    this.report.hidden = this.plan.hidden = true;
    this.period.textContent = this.updated.textContent = this.sampleCount.textContent = "";
    this.updated.removeAttribute("datetime");
    this.examples.replaceChildren();
    this.summary.textContent =
      this.overall.textContent =
      this.algorithm.textContent =
      this.calculation.textContent =
        "";
    this.overall.hidden = this.proof.hidden = this.versionControl.hidden = true;
    this.proof.open = false;
    this.versionPicker.replaceChildren();
    this.proofList.replaceChildren();
    this.phonemeList.replaceChildren();
    this.errorNote.textContent = "";
    this.errorList.replaceChildren();
  }

  show(
    data: Analysis,
    session: GuardianSession,
    excluded?: AudioClip,
    requestedVersion: string | null = null,
  ): void {
    const { start, end, timezone } = data.period;
    const range = `练习提交日 ${start} 至 ${end} · ${timezone}`;
    this.period.textContent = this.explanationPeriod.textContent = range;
    const dates = new Intl.DateTimeFormat("zh-CN", {
      dateStyle: "medium",
      timeStyle: "short",
      timeZone: timezone,
    });
    this.updated.dateTime = data.updatedAt;
    this.updated.textContent = dates.format(new Date(data.updatedAt));
    const version = data.versions.find((item) => item.analysisVersion === data.analysisVersion);
    this.explanationEvidence.textContent = version
      ? `有效录音 ${data.sampleCount} 条 · ${version.modelLabel} · 分析版本 ${version.analysisVersion}`
      : summary(data);
    this.explanationPlan.href = childPath("/parent/training", data.childId);
    this.showMetrics(data, version, requestedVersion);
    this.errorNote.textContent = errorSummary(data);
    if (data.errorClassificationVersion) {
      this.errorNote.append(
        document.createElement("br"),
        `错误分类版本 ${data.errorClassificationVersion}`,
      );
    }
    this.errorList.replaceChildren(...errorRows(data.errors));

    const scope = {
      childId: data.childId,
      period: data.period,
      analysisVersion: data.analysisVersion,
      session,
    };
    const rows = data.examples
      .filter(
        (example) => excluded?.kind !== "original" || excluded.path !== example.originalAudioUrl,
      )
      .map((example) => this.example(example, dates, scope, excluded));
    this.examples.replaceChildren(...rows);
    this.emptyExamples.hidden = !!rows.length;
    this.report.hidden = this.plan.hidden = false;
  }

  private showMetrics(
    data: Analysis,
    version: AnalysisVersion | undefined,
    requestedVersion: string | null,
  ): void {
    this.summary.textContent = summary(data);
    this.sampleCount.textContent = version ? `${data.sampleCount} 条` : "暂无可汇总样本";
    this.algorithm.textContent = version
      ? `${version.modelLabel} · ${version.algorithmVersion.slice(-8)}`
      : "暂无";
    this.calculation.textContent = version?.analysisVersion ?? "暂无";
    this.overall.textContent = overall(data);
    this.overall.hidden = !this.overall.textContent;
    this.proof.hidden = !version;
    this.proofList.replaceChildren(...(version ? proof(data, version) : []));
    this.versionPicker.replaceChildren(
      new Option("自动判断可比性", ""),
      ...data.versions.map(
        (choice) =>
          new Option(
            `${choice.modelLabel} · ${choice.analysisVersion.slice(-8)} · ${choice.sampleCount} 条`,
            choice.analysisVersion,
          ),
      ),
    );
    this.versionPicker.value =
      data.versions.find(
        (choice) => choice.analysisVersion.toLowerCase() === requestedVersion?.toLowerCase(),
      )?.analysisVersion ?? "";
    this.versionControl.hidden = data.versions.length < 2 && requestedVersion === null;
    this.phonemeList.replaceChildren(...data.phonemes.map(phonemeRow));
    this.phonemeNote.textContent = data.phonemes.length
      ? "每条有效录音在同一音素中计一次。"
      : "当前范围暂无可比的片段评估。";
  }

  private example(
    example: AnalysisExample,
    dates: Intl.DateTimeFormat,
    scope: AnalysisAudioScope,
    excluded?: AudioClip,
  ): HTMLLIElement {
    const row = document.createElement("li");
    const summary = document.createElement("div");
    summary.className = "analysis-example-summary";
    const name = document.createElement("h3");
    name.textContent = example.itemLabel;
    const state = document.createElement("span");
    state.textContent = example.status === "scored" ? "已评估" : "暂无适用评分";
    summary.append(name, state);
    const time = document.createElement("time");
    time.dateTime = example.submittedAt;
    time.textContent = dates.format(new Date(example.submittedAt));
    const group = document.createElement("div");
    group.className = "analysis-audio-buttons";
    const { originalAudioUrl, referenceAudioUrl, syntheticReferenceText } = example;
    if (originalAudioUrl !== null) {
      group.append(
        this.audioButton({ kind: "original", path: originalAudioUrl }, example.itemLabel),
      );
    } else {
      const unavailable = document.createElement("span");
      unavailable.textContent = "练习原音不可用";
      group.append(unavailable);
    }
    const reference = referenceAudioUrl !== excluded?.path ? referenceAudioUrl : null;
    if (reference) {
      group.append(
        this.audioButton(
          { kind: "reference", path: reference, contentVersionId: example.contentVersionId },
          example.itemLabel,
        ),
      );
    }
    if (originalAudioUrl === null && syntheticReferenceText !== undefined) {
      const { attemptId, itemId, contentVersionId, itemLabel } = example;
      group.append(
        this.audioButton(
          {
            kind: "synthetic",
            attemptId,
            itemId,
            contentVersionId,
            text: syntheticReferenceText,
            scope,
          },
          itemLabel,
        ),
      );
    } else if (!reference) {
      const unavailable = document.createElement("span");
      unavailable.textContent = "暂无题目示范";
      group.append(unavailable);
    }
    row.append(summary, time, group);
    return row;
  }

  private audioButton(clip: ExampleClip, itemLabel: string): HTMLButtonElement {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "analysis-button";
    const label = audioLabels[clip.kind];
    const render = (stoppable: boolean) => {
      button.textContent = `${stoppable ? "停止" : "播放"}${label}`;
      button.setAttribute("aria-label", `${button.textContent} · ${itemLabel}`);
    };
    render(false);
    button.addEventListener("click", () => this.actions.toggle(clip, render));
    return button;
  }
}
