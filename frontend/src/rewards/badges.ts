import { isForbidden } from "./api.ts";
import { claimBadgeCelebration, claimUnavailable } from "./badge-celebration.ts";
import { rewardPath } from "./context.ts";
import { badgeCategories, type Badge, code, type Condition } from "./models.ts";
import {
  art,
  button,
  describe,
  element,
  filters,
  formatDay,
  glyph,
  link,
  type PageView,
  progress,
} from "./view.ts";

const groups = { "": "全部", ...badgeCategories };

function state(badge: Badge): string {
  if (badge.retired) return "◆ 已获得 · 历史版本";
  return badge.unlockedAt ? "◆ 已获得" : "◇ 未获得";
}

function badgeArt(view: PageView, badge: Badge): HTMLElement {
  const face = element("div", undefined, "rewards-badge-art");
  const icon = glyph("medal");
  face.classList.toggle("rewards-badge-pending", !badge.unlockedAt);
  if (badge.assetId) {
    icon.classList.add("rewards-art-fallback");
    face.append(icon, art(view.scope, badge.assetId));
  } else {
    face.append(icon);
  }
  return face;
}

function currentCategory(): string {
  const selections = new URLSearchParams(location.search).getAll("category");
  const first = selections[0];
  return selections.length === 1 && first && Object.hasOwn(groups, first) ? first : "";
}

export function wall(view: PageView): void {
  const { scope, result, root, back } = view;
  back.href = rewardPath("companion", scope.childId);
  const badges = result.data.badges;
  const awarded = new Set(badges.filter((badge) => badge.unlockedAt).map((badge) => badge.badgeId))
    .size;
  const configured = badges.some((badge) => !badge.retired);
  let category = currentCategory();
  const categories = filters(groups, category, select, "勋章分类");
  const choices = categories.querySelectorAll("button");
  const grid = element("div", undefined, "rewards-grid rewards-badges-grid");
  const empty = element("div", undefined, "rewards-badges-empty");
  const notice = describe("");
  notice.setAttribute("role", "status");
  const all = button("查看全部", () => {
    select("");
    categories.querySelector<HTMLButtonElement>('[aria-pressed="true"]')?.focus();
  });
  empty.append(notice, all);

  function select(next: string): void {
    if (scope.signal.aborted || next === category) return;
    category = next;
    history.replaceState(history.state, "", rewardPath("badges", scope.childId, { category }));
    for (const choice of choices)
      choice.setAttribute("aria-pressed", String(choice.value === category));
    render();
  }

  function render(): void {
    const matching = category ? badges.filter((badge) => badge.category === category) : badges;
    empty.hidden = matching.length > 0;
    grid.hidden = !matching.length;
    all.hidden = !category;
    notice.textContent = category ? "这个分类还没有勋章。" : "勋章规则暂未开放。";
    const cards = matching.map((badge) => {
      const card = link(
        badge.name,
        "badge",
        scope,
        {
          badgeId: badge.badgeId,
          ruleVersionId: badge.ruleVersionId,
          category,
        },
        "rewards-item rewards-medal",
      );
      card.prepend(badgeArt(view, badge));
      card.append(element("small", state(badge)));
      return card;
    });
    grid.replaceChildren(...cards);
  }

  const count = element("p", `已获得 ${awarded} 枚勋章`, "rewards-panel rewards-badge-count");
  count.hidden = !configured && !awarded;
  root.replaceChildren(count, categories, grid, empty);
  render();
}

function nextAction(view: PageView, condition: Condition): HTMLElement {
  const expression = condition.metric.includes("expression");
  const node = element("a", expression ? "去对话" : "去训练", "rewards-button");
  node.href = `${expression ? "/" : "/training"}?${new URLSearchParams({ childId: view.scope.childId })}`;
  return node;
}

function showCelebration(
  view: PageView,
  badge: Badge,
  display: HTMLElement,
  status: HTMLElement,
  returnToWall: HTMLAnchorElement,
): void {
  if (!badge.unlockedAt || badge.retired) return;
  const { scope } = view;
  const retry = button("重新核对庆祝", () => void check());
  let checking = false;
  let checkAgain = false;
  let complete = false;
  let leaving = false;

  for (const anchor of [view.back, returnToWall]) {
    anchor.addEventListener(
      "click",
      (event) => {
        if (
          !event.defaultPrevented &&
          event.button === 0 &&
          !event.ctrlKey &&
          !event.metaKey &&
          !event.shiftKey &&
          !event.altKey
        )
          leaving = true;
      },
      { signal: scope.signal },
    );
  }

  function visible(): boolean {
    return !leaving && !scope.signal.aborted && !document.hidden && display.isConnected;
  }

  function present(): boolean {
    if (complete || !visible()) return false;
    complete = true;
    status.textContent = "新勋章已点亮！";
    display.classList.add("rewards-celebrate");
    returnToWall.textContent = "收下勋章";
    return true;
  }

  function offerRetry(): void {
    if (!visible()) return;
    status.textContent = "首次庆祝待核对。";
    status.after(retry);
  }

  async function check(): Promise<void> {
    if (complete || !visible()) return;
    if (checking) {
      checkAgain = true;
      return;
    }
    checking = true;
    retry.remove();
    status.textContent = "";
    try {
      complete = (await claimBadgeCelebration(scope, badge, { visible, present })) !== "deferred";
      if (!complete) offerRetry();
    } catch (error) {
      if (complete || !visible()) return;
      if (isForbidden(error)) {
        complete = true;
        view.fail(error);
      } else if (claimUnavailable(error)) {
        complete = true;
        status.textContent = "这枚勋章的庆祝当前不可用。";
      } else {
        offerRetry();
      }
    } finally {
      checking = false;
      if (checkAgain) {
        checkAgain = false;
        void check();
      }
    }
  }

  document.addEventListener("visibilitychange", () => void check(), { signal: scope.signal });
  void check();
}

export function detail(view: PageView): void {
  const { scope, result, back, root } = view;
  const category = currentCategory();
  back.href = rewardPath("badges", scope.childId, { category });
  const query = new URLSearchParams(location.search);
  const ids = query.getAll("badgeId");
  const versions = query.getAll("ruleVersionId");
  const badge =
    ids.length === 1 && code(ids[0]) && versions.length <= 1
      ? result.data.badges.find(
          (item) =>
            item.badgeId === ids[0] &&
            (versions.length === 0 || item.ruleVersionId === versions[0]),
        )
      : undefined;
  if (!badge) {
    root.append(
      describe("这枚勋章当前不可查看。"),
      link("返回勋章墙", "badges", scope, { category }),
    );
    return;
  }
  const display = element("section", undefined, "rewards-badge-display");
  display.append(badgeArt(view, badge), element("h2", badge.name), element("p", badge.description));
  const award = element("section", undefined, "rewards-panel rewards-badge-status");
  award.classList.toggle("rewards-awarded", Boolean(badge.unlockedAt));
  award.append(element("h2", state(badge)));
  if (badge.unlockedAt) {
    const stamp = element("time", formatDay(badge.unlockedAt, result.data.timezone));
    stamp.dateTime = badge.unlockedAt;
    const date = element("p", "获得日期 ");
    date.append(stamp);
    award.append(date);
  }
  const celebration = element("p", "", "rewards-celebration");
  celebration.setAttribute("role", "status");
  display.append(celebration);
  root.append(display);
  const progressPanel = element("section", undefined, "rewards-panel");
  progressPanel.append(element("h2", "达成进度"));
  const conditions = element("section", undefined, "rewards-panel");
  conditions.append(element("h2", "获得条件"));
  if (badge.retired) conditions.append(describe("该版本的勋章已停止解锁。"));
  const requirements = element("ul", undefined, "rewards-badge-conditions");
  for (const condition of badge.conditions) {
    const block = element("div", undefined, "rewards-condition");
    const readout = element("div", undefined, "rewards-condition-readout");
    readout.append(element("p", condition.label));
    block.append(readout);
    const requirement = element("li");
    requirement.append(element("span", condition.label));
    if (condition.current === null) {
      readout.append(element("p", `目标 ${condition.target}，当前进度不可用`));
    } else {
      const reached = condition.current >= condition.target;
      readout.append(element("p", `${condition.current} / ${condition.target}`));
      block.append(progress(condition.label, condition.current, condition.target));
      if (reached) requirement.append(element("small", "已达成"));
      if (!reached && !badge.unlockedAt) requirement.append(nextAction(view, condition));
    }
    progressPanel.append(block);
    requirements.append(requirement);
  }
  const returnToWall = link("返回勋章墙", "badges", scope, { category }, "rewards-primary");
  if (badge.conditions.length) {
    root.append(progressPanel);
    conditions.append(requirements);
  }
  root.append(award);
  if (badge.conditions.length || badge.retired) root.append(conditions);
  root.append(returnToWall);
  showCelebration(view, badge, display, celebration, returnToWall);
}
