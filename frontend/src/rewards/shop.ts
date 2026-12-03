import { errorMessage, exchange, isForbidden, RewardError, snapshot } from "./api.ts";
import { rewardPath } from "./context.ts";
import { pendingExchange, removeExchange, writeExchange, type PendingExchange } from "./draft.ts";
import { type ExchangeInput, type Item, shopGroups } from "./models.ts";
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
const exchangeRejections = new Map([
  ["RESOURCE_NOT_FOUND", 404],
  ["IDEMPOTENCY_MISMATCH", 409],
  ["ITEM_ALREADY_OWNED", 409],
  ["PRICE_CHANGED", 409],
  ["REVISION_CONFLICT", 409],
  ["INSUFFICIENT_BALANCE", 409],
  ["VALIDATION_FAILED", 422],
]);

export function shop(view: PageView): void {
  const { scope, root, back } = view;
  let data = view.result.data;
  let filter = "";
  let message = "";
  let busy = false;
  let pending = pendingExchange(scope);
  back.href = rewardPath("outfit", scope.childId);

  function preview(itemId: string): void {
    location.assign(rewardPath("preview", scope.childId, { itemId }));
  }

  function forgetOperation(key: string): void {
    pending = pendingExchange(scope) ?? pending;
    if (pending?.key !== key) return;
    removeExchange();
    pending = null;
  }

  function returnToShop(modal: HTMLDialogElement, itemId: string): void {
    if (modal.open) modal.close();
    render();
    const target = pending ? "[data-exchange-recovery]" : `[data-item-id="${itemId}"]`;
    root.querySelector<HTMLElement>(target)?.focus();
  }

  async function submit(
    request: ExchangeInput | PendingExchange,
    modal: HTMLDialogElement,
    confirm: HTMLButtonElement,
  ): Promise<void> {
    if (busy || !modal.open || scope.signal.aborted) return;
    const restoring = "key" in request;
    const operation = restoring ? request : { body: request, key: crypto.randomUUID() };
    const { body, key } = operation;
    pending = pendingExchange(scope) ?? pending;
    if (restoring ? pending?.key !== key : pending !== null) {
      returnToShop(modal, body.itemId);
      return;
    }
    if (!restoring) {
      pending = operation;
      writeExchange(scope, operation);
    }
    busy = true;
    for (const action of modal.querySelectorAll("button")) action.disabled = true;
    confirm.textContent = "正在核对兑换…";
    try {
      await exchange(scope, body, key);
      if (scope.signal.aborted) return;
      forgetOperation(key);
      preview(body.itemId);
    } catch (error: unknown) {
      if (scope.signal.aborted) return;
      if (isForbidden(error)) {
        view.fail(error);
        return;
      }
      if (error instanceof RewardError && exchangeRejections.get(error.code ?? "") === error.status)
        forgetOperation(key);
      message = errorMessage(error);
      try {
        const current = await snapshot(scope);
        if (scope.signal.aborted) return;
        data = current.data;
        if (data.ownedItemIds.includes(body.itemId)) message = "已拥有这件装扮。";
      } catch (refreshError: unknown) {
        if (!scope.signal.aborted && isForbidden(refreshError)) {
          view.fail(refreshError);
          return;
        }
      }
      if (!scope.signal.aborted) returnToShop(modal, body.itemId);
    } finally {
      busy = false;
    }
  }

  function confirmation(title: string, copy: string): HTMLDialogElement {
    const modal = dialog(root, title, copy);
    modal.addEventListener("cancel", (event) => {
      if (busy) event.preventDefault();
    });
    return modal;
  }

  function purchase(item: Item): void {
    if (busy || pending || scope.signal.aborted || !item.price || data.balance === null) return;
    const price = item.price;
    const balance = data.balance;
    const body: ExchangeInput = {
      itemId: item.itemId,
      priceVersion: price.version,
      expectedBalanceRevision: data.balanceRevision,
    };
    const enough = balance >= price.stars;
    const title = enough ? `兑换${item.name}` : "星星还不够";
    const modal = confirmation(
      title,
      enough ? "确认后使用训练获得的星星兑换。" : "你可以继续使用已经拥有的装扮。",
    );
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
        () => void submit(body, modal, confirm),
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

  function recover(operation: PendingExchange): void {
    if (busy || scope.signal.aborted || pending?.key !== operation.key) return;
    const { itemId } = operation.body;
    const item = data.items.find((entry) => entry.itemId === itemId);
    const modal = confirmation(
      item ? `核对${item.name}的兑换` : "核对上次兑换",
      "会使用上次确认的商品、价格和余额。如果上次未完成，重试可能按原条件兑换并扣除星星。",
    );
    if (!item) modal.append(element("p", `原商品编号 ${itemId}`));
    const actions = element("div", undefined, "rewards-actions");
    const confirm = button(
      "确认重试原兑换",
      () => void submit(operation, modal, confirm),
      "rewards-primary",
    );
    actions.append(
      confirm,
      button("取消", () => modal.close()),
    );
    modal.append(actions);
    modal.showModal();
  }

  async function continueShop(operation: PendingExchange): Promise<void> {
    if (busy || scope.signal.aborted || pending?.key !== operation.key) return;
    busy = true;
    try {
      data = (await snapshot(scope)).data;
      scope.signal.throwIfAborted();
      forgetOperation(operation.key);
      message = "已按当前余额和拥有清单更新。";
    } catch (error: unknown) {
      if (scope.signal.aborted) return;
      if (isForbidden(error)) {
        view.fail(error);
        return;
      }
      message = errorMessage(error);
    } finally {
      busy = false;
    }
    if (!scope.signal.aborted) {
      render();
      root.querySelector<HTMLElement>("[data-exchange-recovery], [data-item-id]")?.focus();
    }
  }

  function showPending(operation: PendingExchange): void {
    const { itemId } = operation.body;
    const item = data.items.find((entry) => entry.itemId === itemId);
    const name = item?.name ?? "上次选择的装扮";
    const owned = data.ownedItemIds.includes(itemId);
    const actions = element("div", undefined, "rewards-actions");
    const recovery = button("核对上次兑换", () => recover(operation), "rewards-primary");
    recovery.dataset.exchangeRecovery = "";
    actions.append(
      recovery,
      button("按当前记录继续", () => void continueShop(operation)),
    );
    if (owned && item?.assetId)
      actions.append(link("预览上次的装扮", "preview", scope, { itemId }));
    const text = owned
      ? `已拥有${name}。上次兑换回执尚待核对。`
      : `${name}的兑换结果尚待核对。请先核对这笔兑换。`;
    root.append(describe(text), actions);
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
      choose.disabled = pending !== null;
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
    if (pending) showPending(pending);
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
