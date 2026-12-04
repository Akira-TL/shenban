import { boundChild } from "../practice/api/transport.ts";
import { errorMessage, isForbidden, snapshot } from "./api.ts";
import { claimLevelCelebration } from "./badge-celebration.ts";
import { type RewardSnapshot, startRewardPage } from "./context.ts";
import { describe, button, element, formatDay, glyph, link, progress, stage } from "./view.ts";
import "./style.css";

const rewards = document.getElementById("companion-rewards");
const appearance = document.getElementById("companion-appearance");
const original = document.getElementById("companion-brand");
const refresh = document.getElementById("companion-refresh");

if (rewards && appearance && original && refresh) {
  mount(rewards, appearance, original, refresh);
}

function mount(
  rewards: HTMLElement,
  appearance: HTMLElement,
  original: HTMLElement,
  refresh: HTMLElement,
): void {
  function reset(): void {
    rewards.replaceChildren();
    rewards.hidden = true;
    appearance.replaceChildren();
    appearance.hidden = true;
    original.hidden = false;
  }

  function failed(error: unknown): void {
    reset();
    if (isForbidden(error)) return;
    const status = describe(errorMessage(error));
    status.setAttribute("role", "status");
    rewards.append(status);
    rewards.hidden = false;
  }

  const reload = startRewardPage(
    "companion",
    reset,
    (scope, result, retry) => {
      const { data } = result;
      const navigation = element("nav", undefined, "rewards-companion-actions");
      navigation.setAttribute("aria-label", "伙伴与成长");
      const outfit = link("装扮伙伴", "outfit", scope);
      outfit.prepend(glyph("t-shirt"));
      const badges = link("勋章成就", "badges", scope);
      badges.prepend(glyph("medal"));
      navigation.append(outfit, badges);
      if (data.companionAssetId) {
        appearance.append(stage(scope, data, data.outfit.slots));
        appearance.hidden = false;
        original.hidden = true;
      }
      if (data.policyStatus === "unavailable") {
        rewards.append(describe("伙伴奖励规则暂未开放。今日任务和训练足迹仍可查看。"));
      } else if (data.level) {
        const level = element("section", undefined, "rewards-panel");
        level.append(element("h2", data.level.name));
        const { nextGrowth, growth, minimumGrowth, unlockedItemIds, celebrationId } = data.level;
        const readout = element("div", undefined, "rewards-level-readout");
        readout.append(
          element("strong", `${data.level.level} 级`, "rewards-level-number"),
          element(
            "p",
            nextGrowth === null ? `成长值 ${growth}` : `成长值 ${growth} / ${nextGrowth}`,
          ),
        );
        level.append(readout);
        if (nextGrowth !== null)
          level.append(
            progress("本级成长进度", growth - minimumGrowth, nextGrowth - minimumGrowth),
          );
        const status = element("p", "", "rewards-celebration");
        status.setAttribute("role", "status");
        level.append(status);
        rewards.append(level);
        if (data.policyVersion) {
          void claimLevelCelebration(scope, data.level, data.policyVersion)
            .then((show) => {
              if (!show || scope.signal.aborted || document.hidden || !level.isConnected) return;
              const unlocked = new Set(unlockedItemIds);
              const names = data.items
                .filter((item) => unlocked.has(item.itemId))
                .map((item) => item.name);
              status.textContent = names.length
                ? `伙伴升到新等级了！新装扮：${names.join("、")}。`
                : "伙伴升到新等级了！";
              level.classList.add("rewards-celebrate");
              if (!names.length) return;
              const actions = element("div", undefined, "rewards-actions");
              actions.append(
                link("去装扮伙伴", "outfit", scope, undefined, "rewards-primary"),
                button("稍后", () => {
                  actions.remove();
                  status.textContent = "";
                  level.classList.remove("rewards-celebrate");
                  outfit.focus();
                }),
              );
              level.append(actions);
            })
            .catch((error: unknown) => {
              if (scope.signal.aborted || !level.isConnected) return;
              if (isForbidden(error)) failed(error);
              else if (celebrationId || unlockedItemIds?.length) {
                status.textContent = "升级庆祝的回执暂未核对，可重新读取伙伴页。";
              }
            });
        }
      } else {
        rewards.append(describe("等级规则暂未开放。"));
      }
      rewards.append(navigation);
      if (data.balance !== null)
        rewards.append(element("p", `星星余额 ${data.balance}`, "rewards-balance"));
      if (data.settlementPending)
        rewards.append(describe("还有训练奖励待同步。"), button("继续同步", retry));
      if (data.ledger.length) {
        const details = element("details", undefined, "rewards-panel");
        details.append(element("summary", "查看星星与成长流水"));
        const list = element("ul", undefined, "rewards-ledger");
        const feedback = element("p", "", "rewards-live");
        feedback.setAttribute("role", "status");
        let cursor = result.cursor;
        function append(next: RewardSnapshot): void {
          for (const entry of next.data.ledger) {
            const day = formatDay(entry.createdAt, data.timezone);
            const action = entry.kind === "exchange" ? "装扮兑换" : "训练奖励";
            const stars = entry.delta ? ` · ${entry.delta > 0 ? "+" : ""}${entry.delta} 星星` : "";
            const growth = entry.growthDelta ? ` · +${entry.growthDelta} 成长值` : "";
            list.append(element("li", `${day} · ${action}${stars}${growth}`));
          }
        }
        const more = button("查看更多", () => {
          if (!cursor || more.disabled) return;
          more.disabled = true;
          feedback.textContent = "正在读取…";
          void snapshot(scope, cursor)
            .then(async (next) => {
              await boundChild(scope.signal, scope);
              if (scope.signal.aborted) return;
              append(next);
              cursor = next.cursor;
              more.hidden = !cursor;
              feedback.textContent = cursor ? "已加载更多记录。" : "已显示全部记录。";
            })
            .catch((error: unknown) => {
              if (scope.signal.aborted) return;
              if (isForbidden(error)) failed(error);
              else feedback.textContent = errorMessage(error);
            })
            .finally(() => {
              more.disabled = false;
            });
        });
        more.hidden = !cursor;
        append(result);
        details.append(list, more, feedback);
        rewards.append(details);
      }
      rewards.hidden = false;
    },
    failed,
  );
  refresh.addEventListener("click", reload);
}
