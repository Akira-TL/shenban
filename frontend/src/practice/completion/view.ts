import { companionPath } from "../../companion/routes.ts";
import type { TrainingReward } from "../../rewards/api.ts";
import { control } from "../../training-delivery/page.ts";
import { ui } from "../view.ts";
import type { CompletionReceipt } from "./api.ts";

export interface ResumePractice {
  readonly href: string;
  readonly label: string;
}

interface Actions {
  readonly confirm?: boolean;
  readonly check?: string;
  readonly resume?: ResumePractice | null;
}

const seconds = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });

function duration(milliseconds: number): string {
  const minutes = Math.floor(milliseconds / 60_000);
  const remainder = milliseconds % 60_000;
  const tail = `${seconds.format(remainder / 1_000)} 秒`;
  if (minutes === 0) return tail;
  return remainder ? `${minutes} 分 ${tail}` : `${minutes} 分钟`;
}

export class CompletionView {
  readonly confirm = control("completion-confirm", HTMLButtonElement);
  readonly check = control("completion-check", HTMLButtonElement);
  private readonly panel = control("practice-completion", HTMLElement);
  private readonly hero = control("completion-hero", HTMLDivElement);
  private readonly heading = control("completion-title", HTMLHeadingElement);
  private readonly message = control("completion-message", HTMLParagraphElement);
  private readonly summary = control("completion-summary", HTMLDivElement);
  private readonly duration = control("completion-duration", HTMLElement);
  private readonly items = control("completion-items", HTMLElement);
  private readonly streak = control("completion-streak", HTMLElement);
  private readonly date = control("completion-date", HTMLTimeElement);
  private readonly required = control("completion-required", HTMLElement);
  private readonly skipped = control("completion-skipped", HTMLElement);
  private readonly reward = control("completion-reward", HTMLElement);
  private readonly lesson = control("completion-lesson", HTMLElement);
  private readonly practiced = control("completion-practiced", HTMLElement);
  private readonly review = control("completion-review", HTMLElement);
  private readonly lessonRow = control("completion-lesson-row", HTMLElement);
  private readonly practicedRow = control("completion-practiced-row", HTMLElement);
  private readonly reviewRow = control("completion-review-row", HTMLElement);
  private readonly resume = control("completion-resume", HTMLAnchorElement);
  private readonly companion = control("completion-companion", HTMLAnchorElement);
  private readonly home = control("completion-home", HTMLAnchorElement);

  reset(): void {
    this.panel.hidden = this.hero.hidden = this.summary.hidden = true;
    delete this.hero.dataset.celebrate;
    this.message.textContent = "";
    for (const entry of [
      this.duration,
      this.items,
      this.streak,
      this.date,
      this.required,
      this.skipped,
      this.reward,
    ])
      entry.textContent = "";
    this.date.removeAttribute("datetime");
    this.companion.hidden = true;
    this.companion.href = "/companion";
    this.home.href = "/training";
    this.home.textContent = "返回训练中心";
    this.setResume(null);
    this.showRecap("", [], []);
  }

  show(heading: string, message: string, actions: Actions = {}): void {
    this.heading.textContent = heading;
    this.message.textContent = message;
    this.confirm.hidden = !actions.confirm;
    this.check.hidden = !actions.check;
    if (actions.check) this.check.textContent = actions.check;
    this.setResume(actions.resume ?? null);
    this.companion.hidden = true;
    this.home.classList.toggle("practice-primary", !actions.confirm && !actions.check);
    ui.status.hidden = true;
    this.panel.hidden = false;
  }

  focus(): void {
    this.heading.focus({ preventScroll: true });
  }

  showReceipt(receipt: CompletionReceipt, celebrate: boolean): void {
    this.show(
      "太棒了！",
      receipt.taskStatus === "completed" ? "训练任务已完成并同步。" : "自由练习已完成并同步。",
    );
    const summary = receipt.summary;
    this.duration.textContent = duration(summary.effectiveDurationMs);
    this.items.textContent = `${summary.completedItemCount} 题`;
    this.streak.textContent = `${summary.consecutiveTrainingDays} 天`;
    this.date.textContent = this.date.dateTime = summary.completedOn;
    this.required.textContent = `${summary.requiredItemCount} 题`;
    this.skipped.textContent = `${summary.skippedItemCount} 题`;
    this.reward.textContent = "正在核对";
    this.companion.href = companionPath(receipt.childId);
    this.companion.hidden = false;
    if (celebrate) this.hero.dataset.celebrate = "true";
    this.hero.hidden = this.summary.hidden = false;
  }

  showReward(result?: TrainingReward): void {
    switch (result?.status) {
      case "credited":
        this.reward.textContent = `已到账 ${result.stars} 颗星星`;
        break;
      case "pending":
        this.reward.textContent = "待同步";
        break;
      case "daily_limit":
        this.reward.textContent = "已达到今日奖励上限";
        break;
      case "ineligible":
        this.reward.textContent = "本次练习没有奖励";
        break;
      case "unavailable":
        this.reward.textContent = "奖励规则暂未开放";
        break;
      default:
        this.reward.textContent = "暂时无法核对到账状态";
    }
  }

  showRecap(lesson: string, practiced: readonly string[], review: readonly string[]): void {
    this.lesson.textContent = lesson;
    this.practiced.textContent = practiced.join("、");
    this.review.textContent = review.join("、");
    this.lessonRow.hidden = !lesson;
    this.practicedRow.hidden = practiced.length === 0;
    this.reviewRow.hidden = review.length === 0;
  }

  returnToScenarios(path: string): void {
    this.home.href = path;
    this.home.textContent = "回情景列表";
    ui.back.href = path;
    ui.back.setAttribute("aria-label", "回情景列表");
  }

  showNextTraining(path: string, label: string): void {
    this.resume.href = path;
    this.resume.textContent = label;
    this.resume.hidden = false;
  }

  private setResume(target: ResumePractice | null): void {
    this.resume.hidden = !target;
    ui.back.href = this.resume.href = target?.href ?? "/training";
    if (target) this.resume.textContent = target.label;
    ui.back.setAttribute("aria-label", target?.label ?? "返回训练中心");
  }
}
