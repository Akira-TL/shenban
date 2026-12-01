import type { ChildrenDialogState, FamilyPageState } from "./contracts.ts";
import { actionButton, avatar, dialogFrame, element, emptyState, icon } from "./dom.ts";

export function renderChildSelector(state: FamilyPageState): HTMLElement {
  const section = element("section", "family-child-selector");
  section.setAttribute("aria-label", "当前孩子");
  const selected = state.selectedChild;
  const choose = actionButton(
    "",
    "children-open",
    state.busy || state.children.phase === "forbidden" || state.phase === "loading",
    "family-child-button",
  );
  choose.setAttribute("aria-haspopup", "dialog");
  choose.append(
    avatar(selected ? (state.avatars.get(selected.childId) ?? null) : null, "user-circle"),
  );
  const detail = element("span", "family-child-detail");
  detail.append(element("span", "family-muted", "当前孩子"));
  detail.append(element("strong", "", selected?.nickname ?? "请选择孩子"));
  const end = element("span", "family-child-end", selected ? "切换" : "选择");
  end.append(icon("caret-down"));
  choose.append(detail, end);
  section.append(choose);
  if (state.children.phase === "stale")
    section.append(element("p", "family-inline-warning", "孩子列表尚未核对，请重新读取后再切换。"));
  if (state.children.phase === "error")
    section.append(
      element("p", "family-inline-warning", state.children.error ?? "孩子列表读取失败，请重试。"),
    );
  return section;
}

export function renderChildrenDialog(state: ChildrenDialogState): HTMLDialogElement {
  const dialog = dialogFrame(
    "family-children-dialog",
    "选择孩子",
    "切换后将显示所选孩子的家庭与授权。",
  );
  const page = state.children;
  const body = element("div", "family-dialog-body");
  body.setAttribute("aria-busy", String(page.phase === "loading" || page.loadingMore));
  if (page.phase === "forbidden") {
    body.append(
      emptyState("暂时无法查看孩子", page.error ?? "请重新核对账号和监护关系。", "lock-key"),
    );
  } else if (page.phase === "loading") {
    const loading = element("p", "family-loading", "正在读取孩子列表…");
    loading.setAttribute("role", "status");
    body.append(loading);
  } else {
    const list = element("ul", "family-children-list");
    for (const child of page.items) {
      const item = element("li");
      const selected = child.childId === state.selectedChild?.childId;
      const button = actionButton(
        "",
        "children-select",
        state.busy || page.phase !== "ready" || child.status !== "active",
        "family-child-choice",
      );
      button.dataset.childId = child.childId;
      button.setAttribute("aria-pressed", String(selected));
      button.append(avatar(state.avatars.get(child.childId) ?? null, "user-circle"));
      button.append(element("strong", "", child.nickname));
      if (selected)
        button.append(element("span", "family-badge family-badge-configured", "当前孩子"));
      if (child.status === "archived") button.append(element("span", "family-muted", "已归档"));
      item.append(button);
      list.append(item);
    }
    body.append(list);
    if (page.phase === "empty" || (!page.items.length && page.phase === "ready"))
      body.append(emptyState("暂无关联孩子", "请先在孩子管理中核对或建立监护关系。", "users"));
    if (page.phase === "stale" || page.phase === "error") {
      body.append(
        element("p", "family-inline-warning", page.error ?? "列表尚未核对，请重新读取后选择。"),
      );
      body.append(
        actionButton("重新读取孩子", "children-retry", state.busy, undefined, "arrows-clockwise"),
      );
    }
    if (page.error && page.phase === "ready") {
      const error = element("p", "family-inline-warning", page.error);
      error.setAttribute("role", "alert");
      body.append(error);
    }
    if (page.hasMore)
      body.append(
        actionButton(
          page.loadingMore ? "正在读取更多孩子…" : page.error ? "重试读取更多孩子" : "读取更多孩子",
          "children-more",
          state.busy || page.loadingMore || page.phase !== "ready",
          "family-button family-load-more",
        ),
      );
  }
  dialog.append(body);
  return dialog;
}
