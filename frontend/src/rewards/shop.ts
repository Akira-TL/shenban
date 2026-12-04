import { boundChild } from "../practice/api/transport.ts";
import { errorMessage, exchange, isForbidden, RewardError, snapshot } from "./api.ts";
import { rewardPath } from "./context.ts";
import { pendingExchange, removeExchange, writeExchange, type PendingExchange } from "./draft.ts";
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
const exchangeRejections = new Map([
  ["RESOURCE_NOT_FOUND", 404],
  ["IDEMPOTENCY_MISMATCH", 409],
  ["ITEM_ALREADY_OWNED", 409],
  ["PRICE_CHANGED", 409],
  ["REVISION_CONFLICT", 409],
  ["INSUFFICIENT_BALANCE", 409],
  ["OUTFIT_ASSET_UNAVAILABLE", 409],
  ["VALIDATION_FAILED", 422],
]);

interface PresentedExchange {
  readonly body: ExchangeInput;
  readonly price: Price;
  readonly balance: number;
}

export function shop(view: PageView): void {
  const { scope, root, back } = view;
  let data = view.result.data;
  let filter = "";
  let message = "";
  let busy = false;
  let shopCurrent = true;
  let pending = pendingExchange(scope, { discardMismatch: true });
  back.href = rewardPath("outfit", scope.childId);

  function preview(itemId: string): void {
    location.assign(rewardPath("preview", scope.childId, { itemId }));
  }

  function forgetOperation(key: string): void {
    pending = pendingExchange(scope) ?? pending;
    if (pending?.key !== key) return;
    removeExchange(scope, key);
    pending = null;
  }

  async function readShop(): Promise<void> {
    shopCurrent = false;
    const current = await snapshot(scope);
    await boundChild(scope.signal, scope);
    scope.signal.throwIfAborted();
    data = current.data;
    shopCurrent = true;
  }

  function checkPresented({ body, price, balance }: PresentedExchange): void {
    if (data.ownedItemIds.includes(body.itemId)) throw new RewardError("已拥有这件装扮。", 409);
    const current = data.items.find((item) => item.itemId === body.itemId)?.price;
    if (
      !current ||
      current.version !== price.version ||
      current.stars !== price.stars ||
      current.expiresAt !== price.expiresAt
    )
      throw new RewardError("原报价已失效或变化，请核对当前报价后重新确认。", 409);
    if (data.balance !== balance || data.balanceRevision !== body.expectedBalanceRevision)
      throw new RewardError("星星余额已更新，请重新确认兑换。", 409);
  }

  function returnToShop(modal: HTMLDialogElement, itemId: string): void {
    if (modal.open) modal.close();
    render();
    const target = pending ? "[data-exchange-recovery]" : `[data-item-id="${itemId}"]`;
    (
      root.querySelector<HTMLElement>(target) ??
      root.querySelector<HTMLElement>(".rewards-live:not([hidden])")
    )?.focus();
  }

  async function submit(
    request: PresentedExchange | PendingExchange,
    modal: HTMLDialogElement,
    confirm: HTMLButtonElement,
  ): Promise<void> {
    if (busy || !modal.open || scope.signal.aborted) return;
    const restoring = "key" in request;
    const { body } = request;
    pending = pendingExchange(scope) ?? pending;
    if (restoring ? pending?.key !== request.key : pending !== null) {
      returnToShop(modal, body.itemId);
      return;
    }
    busy = true;
    for (const action of modal.querySelectorAll("button")) action.disabled = true;
    confirm.textContent = restoring ? "正在重试原兑换…" : "正在核对兑换…";
    let operation: PendingExchange | null = null;
    let completed = false;
    try {
      if (restoring) operation = request;
      else {
        await readShop();
        if (!modal.open || scope.signal.aborted) return;
        pending = pendingExchange(scope) ?? pending;
        if (pending) return;
        checkPresented(request);
        operation = { body, key: crypto.randomUUID() };
        pending = operation;
        writeExchange(scope, operation);
      }
      const receipt = await exchange(scope, body, operation.key);
      if (scope.signal.aborted) return;
      if (
        receipt.balanceRevision !== body.expectedBalanceRevision + 1 ||
        (!restoring &&
          (receipt.itemPrice !== request.price.stars ||
            receipt.balance !== request.balance - request.price.stars))
      )
        throw new RewardError("暂时无法核对这笔兑换的价格或余额回执。", 0);
      forgetOperation(operation.key);
      preview(body.itemId);
      completed = true;
    } catch (error: unknown) {
      if (scope.signal.aborted) return;
      if (isForbidden(error)) {
        view.fail(error);
        return;
      }
      message = errorMessage(error);
      if (operation) {
        if (
          error instanceof RewardError &&
          exchangeRejections.get(error.code ?? "") === error.status
        )
          forgetOperation(operation.key);
        try {
          await readShop();
          if (!pending && data.ownedItemIds.includes(body.itemId)) message = "已拥有这件装扮。";
        } catch (refreshError: unknown) {
          if (!scope.signal.aborted && isForbidden(refreshError)) view.fail(refreshError);
        }
      }
    } finally {
      busy = false;
      if (!completed && !scope.signal.aborted) returnToShop(modal, body.itemId);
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
    if (
      busy ||
      pending ||
      scope.signal.aborted ||
      !shopCurrent ||
      !item.price ||
      data.balance === null
    )
      return;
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
        () => void submit({ body, price, balance }, modal, confirm),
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
      item ? `重试${item.name}的兑换` : "重试上次兑换",
      "重试会再次发送上次确认的兑换。如果上次未完成，且原报价和余额仍有效，可能扣除星星并完成兑换。",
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

  async function refreshShop(): Promise<void> {
    if (busy || scope.signal.aborted) return;
    busy = true;
    message = "正在核对当前报价、余额和拥有清单…";
    render();
    try {
      await readShop();
      message = pending ? "已更新当前记录，原兑换仍待核对。" : "已更新当前报价和余额。";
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
    const owned = shopCurrent && data.ownedItemIds.includes(itemId);
    const actions = element("div", undefined, "rewards-actions");
    const recovery = button("重试上次兑换", () => recover(operation), "rewards-primary");
    const refresh = button("只刷新余额和拥有清单", () => void refreshShop());
    recovery.dataset.exchangeRecovery = "";
    recovery.disabled = refresh.disabled = busy;
    actions.append(recovery, refresh);
    if (owned && item?.assetId)
      actions.append(link("预览已拥有的装扮", "preview", scope, { itemId }));
    const text = owned ? `已拥有${name}。上次兑换回执尚待核对。` : `${name}的兑换结果尚待核对。`;
    root.append(describe(text), actions);
  }

  function merchandise(item: Item): HTMLElement {
    const owned = data.ownedItemIds.includes(item.itemId);
    const card = element("article", undefined, "rewards-card rewards-product");
    card.append(itemArt(scope, item), element("h2", item.name), element("p", item.slotName));
    const price = item.price;
    if (owned) {
      card.append(element("p", "已拥有", "rewards-mark"));
      const browse = link("预览装扮", "preview", scope, { itemId: item.itemId });
      browse.dataset.itemId = item.itemId;
      if (item.assetId) card.append(browse);
    } else if (!shopCurrent) {
      card.append(element("p", "报价待核对", "rewards-mark"));
    } else if (price && data.balance !== null) {
      card.append(element("p", `${price.stars} 星星`, "rewards-mark"));
      const choose = button("查看兑换", () => purchase(item));
      choose.dataset.itemId = item.itemId;
      choose.disabled = busy || pending !== null;
      card.append(choose);
    } else {
      card.append(element("p", "当前不可兑换", "rewards-mark"));
    }
    return card;
  }

  function render(): void {
    if (scope.signal.aborted) return;
    root.replaceChildren();
    const balance = !shopCurrent
      ? "星星余额待核对"
      : data.balance === null
        ? "星星余额暂不可用"
        : `星星余额 ${data.balance}`;
    const status = element("p", message, "rewards-live");
    status.setAttribute("role", "status");
    status.tabIndex = -1;
    status.hidden = !message;
    root.append(element("p", balance, "rewards-balance"), status);
    if (pending) showPending(pending);
    else if (!shopCurrent) {
      const refresh = button("重新核对报价和余额", () => void refreshShop());
      refresh.disabled = busy;
      root.append(refresh);
    }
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
      const grid = element("div", undefined, "rewards-grid rewards-products");
      grid.append(...items.map(merchandise));
      root.append(grid);
    }
  }

  render();
}
