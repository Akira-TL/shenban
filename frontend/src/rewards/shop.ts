import { errorMessage, exchange, isForbidden, RewardError, snapshot } from "./api.ts";
import { rewardPath } from "./context.ts";
import { pendingExchange, removeExchange, writeExchange } from "./draft.ts";
import { type ExchangeInput, type Item, type Price, shopGroups } from "./models.ts";
import {
  button,
  describe,
  dialog,
  element,
  filters,
  formatExpiry,
  itemArt,
  link,
  type PageView,
} from "./view.ts";

const groups = { "": "全部", ...shopGroups, owned: "已拥有" };

export function shop(view: PageView): void {
  const { scope, root, back } = view;
  let data = view.result.data;
  let filter = "";
  let message = "";
  let busy = false;
  back.href = rewardPath("outfit", scope.childId);

  const unresolved = pendingExchange(scope);
  if (unresolved) {
    const owned = data.ownedItemIds.includes(unresolved.body.itemId);
    message = owned
      ? "已拥有上次选择的装扮，可以去预览。"
      : "上次兑换没有确认结果。你可以重新查看商品和余额。";
    if (owned) removeExchange();
  }

  function preview(itemId: string): void {
    location.assign(rewardPath("preview", scope.childId, { itemId }));
  }

  async function submit(
    item: Item,
    price: Price,
    modal: HTMLDialogElement,
    confirm: HTMLButtonElement,
  ): Promise<void> {
    if (busy || scope.signal.aborted) return;
    const body: ExchangeInput = {
      itemId: item.itemId,
      priceVersion: price.version,
      expectedBalanceRevision: data.balanceRevision,
    };
    const pending = pendingExchange(scope);
    const reuse =
      pending?.body.itemId === body.itemId &&
      pending.body.priceVersion === body.priceVersion &&
      pending.body.expectedBalanceRevision === body.expectedBalanceRevision;
    const key = reuse ? pending.key : crypto.randomUUID();
    writeExchange(scope, { body, key });
    busy = true;
    for (const action of modal.querySelectorAll("button")) action.disabled = true;
    confirm.textContent = "正在核对兑换…";
    try {
      if (pending) {
        const current = await snapshot(scope);
        data = current.data;
        if (data.ownedItemIds.includes(item.itemId)) {
          removeExchange();
          preview(item.itemId);
          return;
        }
        if (
          data.balanceRevision !== body.expectedBalanceRevision ||
          data.items.find((entry) => entry.itemId === item.itemId)?.price?.version !==
            body.priceVersion
        ) {
          throw new RewardError("价格或余额有变化，请重新核对后再确认。", 409, "PRICE_CHANGED");
        }
      }
      await exchange(scope, body, key);
      removeExchange();
      preview(item.itemId);
    } catch (error: unknown) {
      if (scope.signal.aborted) return;
      if (isForbidden(error)) {
        view.fail(error);
        return;
      }
      const hasVerdict = error instanceof RewardError && [404, 409, 422].includes(error.status);
      if (hasVerdict) removeExchange();
      message = hasVerdict
        ? errorMessage(error)
        : `${errorMessage(error)} 兑换结果尚待核对，请先查看拥有清单和余额。`;
      try {
        const current = await snapshot(scope);
        data = current.data;
        if (data.ownedItemIds.includes(item.itemId)) {
          removeExchange();
          message = "已拥有这件装扮，可以去预览。";
        }
      } catch (refreshError: unknown) {
        if (!scope.signal.aborted && isForbidden(refreshError)) {
          view.fail(refreshError);
          return;
        }
      }
      if (!scope.signal.aborted) {
        if (modal.open) modal.close();
        render();
        root.querySelector<HTMLElement>(`[data-item-id="${item.itemId}"]`)?.focus();
      }
    } finally {
      busy = false;
    }
  }

  function purchase(item: Item): void {
    if (busy || !item.price || data.balance === null) return;
    const price = item.price;
    const balance = data.balance;
    const enough = balance >= price.stars;
    const title = enough ? `兑换${item.name}` : "星星还不够";
    const modal = dialog(
      root,
      title,
      enough ? "确认后使用训练获得的星星兑换。" : "你可以继续使用已经拥有的装扮。",
    );
    modal.addEventListener("cancel", (event) => {
      if (busy) event.preventDefault();
    });
    const fields = element("dl", undefined, "rewards-quote");
    const entries = [
      ["所需星星", String(price.stars)],
      ["当前余额", String(balance)],
      ...(enough ? [["兑换后余额", String(balance - price.stars)]] : []),
      ["价格有效至", formatExpiry(price.expiresAt, data.timezone)],
    ];
    for (const [label, value] of entries) fields.append(element("dt", label), element("dd", value));
    modal.append(fields);
    const actions = element("div", undefined, "rewards-actions");
    if (enough) {
      const confirm = button(
        "确认兑换",
        () => void submit(item, price, modal, confirm),
        "rewards-primary",
      );
      actions.append(confirm);
    } else {
      actions.append(link("去看已拥有", "outfit", scope));
    }
    actions.append(button(enough ? "取消" : "返回商店", () => modal.close()));
    modal.append(actions);
    modal.showModal();
  }

  function merchandise(item: Item): HTMLElement {
    const owned = data.ownedItemIds.includes(item.itemId);
    const card = element("article", undefined, "rewards-card");
    card.append(itemArt(scope, item), element("h2", item.name), element("p", item.slotName));
    const price = item.price;
    if (owned) {
      card.append(element("p", "已拥有", "rewards-mark"));
      const browse = link("预览装扮", "preview", scope, { itemId: item.itemId });
      browse.dataset.itemId = item.itemId;
      if (item.assetId) card.append(browse);
    } else if (price && data.balance !== null) {
      card.append(element("p", `${price.stars} 星星`, "rewards-mark"));
      const choose = button("查看兑换", () => purchase(item));
      choose.dataset.itemId = item.itemId;
      card.append(choose);
    } else {
      card.append(element("p", "当前不可兑换", "rewards-mark"));
    }
    return card;
  }

  function render(): void {
    root.replaceChildren();
    const balance = data.balance === null ? "星星余额暂不可用" : `星星余额 ${data.balance}`;
    const status = element("p", message, "rewards-live");
    status.setAttribute("role", "status");
    status.hidden = !message;
    root.append(element("p", balance, "rewards-balance"), status);
    if (data.settlementPending)
      root.append(describe("还有训练奖励待同步。"), button("更新余额", view.refresh));
    root.append(
      filters(
        groups,
        filter,
        (next) => {
          filter = next;
          render();
        },
        "商店筛选",
      ),
    );
    const items = data.items.filter((item) => {
      if (filter === "") return true;
      if (filter === "owned") return data.ownedItemIds.includes(item.itemId);
      return item.shopGroups.some((group) => group === filter);
    });
    if (data.policyStatus === "unavailable" || !data.items.length) {
      root.append(describe("商店规则暂未开放。"));
    } else if (!items.length) {
      root.append(describe("这个分类暂时没有装扮。"));
    } else {
      const grid = element("div", undefined, "rewards-grid");
      grid.append(...items.map(merchandise));
      root.append(grid);
    }
  }

  render();
}
