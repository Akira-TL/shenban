import type { FamilyPageState, GrantView } from "./contracts.ts";
import { actionButton, element, emptyState, grantTarget, icon } from "./dom.ts";
import {
  familyDate,
  grantAvailable,
  grantStatus,
  purposesText,
  scopesText,
  sensitiveState,
  subjectIcon,
  subjectLabel,
} from "./presentation.ts";

function detail(
  label: string,
  text: string,
  symbol: "stack" | "calendar-blank" | "file-text",
): HTMLElement {
  const line = element("div", "family-grant-detail");
  line.append(icon(symbol));
  const content = element("span");
  content.append(
    element("span", "family-detail-label", `${label}：`),
    document.createTextNode(text),
  );
  line.append(content);
  return line;
}

export function renderGrantRow(
  grant: GrantView,
  disabled = false,
  timezone: string | null = "Asia/Shanghai",
): HTMLLIElement {
  const row = element("li", "family-grant-row");
  grantTarget(row, grant);
  const status = grantStatus(grant);
  const header = element("div", "family-grant-heading");
  const symbol = element("span", "family-subject-icon");
  symbol.append(icon(subjectIcon(grant)));
  const title = element("div", "family-subject-heading");
  const name = element("h3", "", `${subjectLabel(grant)} · ${grant.subject.displayName}`);
  title.append(name, element("span", `family-badge family-badge-${status.tone}`, status.text));
  const activeRecord = grant.status === "active" && grant.authorization !== null;
  const mustResave = grant.status === "expired" || grant.status === "revoked";
  const toggle = actionButton(
    "",
    activeRecord ? "grant-revoke" : "grant-enable",
    disabled || mustResave,
    `family-switch${grantAvailable(grant) ? " family-switch-on" : ""}${activeRecord ? " family-switch-record" : ""}`,
  );
  grantTarget(toggle, grant);
  toggle.setAttribute("role", "switch");
  toggle.setAttribute("aria-checked", String(activeRecord));
  toggle.setAttribute(
    "aria-label",
    `${activeRecord ? "撤回" : "启用"}${grant.subject.displayName}的授权`,
  );
  const switchText = element("span", "family-sr-only", activeRecord ? "撤回授权" : "确认启用");
  toggle.append(switchText);
  header.append(symbol, title, toggle);
  row.append(header);
  const information = element("div", "family-grant-information");
  const scopeLine = element("div", "family-scope-line");
  const shownScopes = grantAvailable(grant)
    ? grant.effectiveScopes
    : activeRecord
      ? grant.authorization!.scopes
      : grant.scopes;
  scopeLine.append(
    detail(
      grantAvailable(grant) ? "当前范围" : activeRecord ? "已确认范围" : "已保存范围",
      scopesText(shownScopes),
      "stack",
    ),
  );
  const modify = actionButton("修改", "grant-edit", disabled, "family-text-button");
  modify.append(icon("caret-right"));
  grantTarget(modify, grant);
  modify.setAttribute("aria-label", `修改${grant.subject.displayName}的范围、用途与期限`);
  scopeLine.append(modify);
  information.append(scopeLine);
  information.append(
    detail(
      activeRecord ? "已确认有效至" : "配置有效至",
      familyDate(activeRecord ? grant.authorization!.expiresAt : grant.expiresAt, true, timezone),
      "calendar-blank",
    ),
  );
  const shownPurposes = grantAvailable(grant)
    ? grant.effectivePurposes
    : activeRecord
      ? grant.authorization!.purposes
      : grant.purposes;
  information.append(
    detail(
      grantAvailable(grant) ? "当前用途" : activeRecord ? "已确认用途" : "已保存用途",
      purposesText(shownPurposes),
      "file-text",
    ),
  );
  const privacy = element("ul", "family-privacy-flags");
  privacy.setAttribute("aria-label", "可选范围与用途");
  for (const [key, label] of [
    ["audio.read", "原始音频"],
    ["voice_synthesis", "个人声线"],
    ["model_improvement", "模型改进"],
  ] as const) {
    const item = element("li");
    item.append(element("span", "", label), element("strong", "", sensitiveState(grant, key)));
    privacy.append(item);
  }
  information.append(privacy);
  if (grant.needsConfirmation) {
    const pending = element("div", "family-pending-configuration");
    pending.append(element("strong", "", activeRecord ? "新增配置待确认" : "配置已保存，尚未启用"));
    pending.append(element("p", "", scopesText(grant.scopes)));
    pending.append(element("p", "family-muted", `用途：${purposesText(grant.purposes)}`));
    pending.append(
      element("p", "family-muted", `配置有效至 ${familyDate(grant.expiresAt, true, timezone)}`),
    );
    if (activeRecord) {
      pending.append(element("p", "family-muted", "新增配置不会自动扩大当前授权。"));
      const confirm = actionButton("确认新增配置", "grant-enable", disabled, "family-text-button");
      grantTarget(confirm, grant);
      pending.append(confirm);
    }
    information.append(pending);
  }
  if (grant.effectiveStatus === "blocked" || (grant.status === "active" && !grantAvailable(grant)))
    information.append(
      element("p", "family-inline-warning", "授权当前不可访问，请核对同意与协同对象；仍可撤回。"),
    );
  if (mustResave) {
    const hint = element("p", "family-muted", "请先修改并重新保存配置，再单独确认启用。");
    hint.id = `family-grant-restore-${grant.grantId}`;
    toggle.setAttribute("aria-describedby", hint.id);
    information.append(hint);
  }
  if (grant.status === "revoked" && grant.revocationEventId) {
    information.append(detail("撤回事件编号", grant.revocationEventId, "file-text"));
  }
  row.append(information);
  return row;
}

export function renderGrantList(state: FamilyPageState, canManage: boolean): HTMLElement {
  const section = element("section", "family-grants");
  section.setAttribute("aria-labelledby", "family-grants-title");
  const heading = element("div", "family-section-heading");
  const title = element("h2", "", "专业协同授权");
  title.id = "family-grants-title";
  const refresh = actionButton(
    "重新读取",
    "grants-refresh",
    state.busy,
    "family-text-button",
    "arrows-clockwise",
  );
  heading.append(title, refresh);
  section.append(heading, element("p", "family-section-lead", "保存范围后，需单独确认启用。"));
  section.append(
    element(
      "p",
      "family-muted",
      state.timezone
        ? `时间按家庭时区 ${state.timezone} 显示。`
        : "家庭时区尚未核对，请重新读取家庭资料。",
    ),
  );
  const add = actionButton(
    "添加协同对象",
    "grant-add",
    state.busy ||
      !canManage ||
      !state.newGrantEntry.enabled ||
      (state.grants.phase !== "ready" && state.grants.phase !== "empty"),
    "family-text-button",
    "user-plus",
  );
  if (!state.newGrantEntry.enabled)
    add.title = state.newGrantEntry.unavailableReason ?? "请先核对协同对象，再配置授权。";
  section.append(add);
  if (!state.newGrantEntry.enabled && canManage) {
    const explanation = element("p", "family-muted", add.title);
    explanation.id = "family-new-grant-help";
    add.setAttribute("aria-describedby", explanation.id);
    section.append(explanation);
  }
  const page = state.grants;
  const body = element("div", "family-grant-panel");
  body.setAttribute("aria-busy", String(page.phase === "loading" || page.loadingMore));
  const mismatch = page.items.some((grant) => grant.childId !== state.selectedChild?.childId);
  if (page.phase === "forbidden") {
    body.append(
      emptyState(
        "暂时无法查看授权",
        page.error ?? "请核对当前孩子与监护关系后重新读取。",
        "lock-key",
      ),
    );
  } else if (page.phase === "loading") {
    const loading = element("p", "family-loading", "正在读取协同授权…");
    loading.setAttribute("role", "status");
    body.append(loading);
  } else if (mismatch) {
    body.append(
      emptyState("请重新核对当前孩子", "授权资料与当前孩子不一致，请重新读取。", "warning-circle"),
    );
  } else {
    if (page.phase === "error" || page.phase === "stale") {
      const warning = element(
        "p",
        "family-inline-warning",
        page.error ?? "这些资料尚未核对，请重新读取后再修改。",
      );
      warning.setAttribute("role", "alert");
      body.append(warning);
    }
    if (!page.items.length && (page.phase === "ready" || page.phase === "empty"))
      body.append(
        emptyState(
          "暂无协同授权",
          "尚未读取到当前孩子的授权对象，不会自动授权康复师、教师或机构。",
          "users",
        ),
      );
    const list = element("ul", "family-grant-list");
    for (const grant of page.items)
      list.append(
        renderGrantRow(grant, state.busy || !canManage || page.phase !== "ready", state.timezone),
      );
    body.append(list);
    if (page.error && page.phase === "ready") {
      const error = element("p", "family-inline-warning", page.error);
      error.setAttribute("role", "alert");
      body.append(error);
    }
    if (page.hasMore)
      body.append(
        actionButton(
          page.loadingMore ? "正在读取更多授权…" : page.error ? "重试读取更多授权" : "读取更多授权",
          "grants-more",
          state.busy || page.loadingMore || page.phase !== "ready",
          "family-button family-load-more",
        ),
      );
  }
  section.append(body);
  return section;
}
