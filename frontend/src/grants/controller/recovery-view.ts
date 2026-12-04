import type { FamilyConsentEditor } from "./consents/index.ts";
import type { GrantRequests } from "./requests.ts";
import type { FamilyWorkspace } from "../flow/workspace.ts";
import { familyDate, purposeLabels, purposesText, scopesText } from "../view/presentation.ts";
import { element } from "../view/dom.ts";

function action(text: string, value: string, disabled: boolean): HTMLButtonElement {
  const button = element("button", "family-button family-button-quiet", text);
  button.type = "button";
  button.dataset.action = value;
  button.disabled = disabled;
  return button;
}

export function renderFamilyRecovery(
  root: HTMLElement,
  workspace: FamilyWorkspace,
  requests: GrantRequests,
  consents: FamilyConsentEditor,
): void {
  const scope = workspace.scope();
  const operation = scope && requests.currentPending();
  const pending = scope ? consents.pendingItems : [];
  const problem = scope && consents.storageProblem;
  const stops = consents.playbackStops.status;
  if (!operation && !pending.length && !problem && !stops) return;
  const panel = element("aside", "family-feedback");
  panel.setAttribute("role", "status");
  const busy = workspace.state.busy || consents.busy;
  if (operation) {
    panel.append(element("p", "", "上次授权请求还需核对，新的授权提交已暂停。"));
    panel.append(action("查询原授权操作", "pending-query", busy));
    if (requests.review?.operation.operationId === operation.operationId) {
      panel.append(
        element(
          "p",
          "family-muted",
          "暂未查到原操作。已读取当前状态，结束本地核对不会回滚服务端请求。",
        ),
      );
      const current = requests.review.current;
      panel.append(
        element(
          "p",
          "",
          current
            ? `当前对象：${current.subject.displayName}；机构：${current.subject.organizationName}；修订：${current.revision}。`
            : "当前也未查到该对象授权；这不能证明原请求已取消。",
        ),
      );
      if (current)
        panel.append(
          element(
            "p",
            "family-muted",
            `当前配置范围：${scopesText(current.scopes)}；用途：${purposesText(current.purposes)}。`,
          ),
          element(
            "p",
            "family-muted",
            `已生效范围：${scopesText(current.effectiveScopes)}；` +
              `截止：${familyDate(current.expiresAt, true, workspace.timezone)}。`,
          ),
        );
      panel.append(action("仅结束本地核对，不回滚请求", "pending-finish", busy));
    }
  }
  for (const item of pending) {
    const row = element("div");
    row.append(element("p", "", `${purposeLabels[item.purpose]}的原提交还需核对，不会自动重发。`));
    const query = action("核对这项用途提交", "consent-pending-query", busy);
    query.dataset.purpose = item.purpose;
    query.dataset.operationId = item.operationId;
    row.append(query);
    panel.append(row);
  }
  if (problem) panel.append(element("p", "family-inline-warning", problem));
  if (stops) {
    const row = element("div");
    if (stops.message) row.append(element("p", "", stops.message));
    row.append(
      action(
        stops.pending ? "核对原撤回任务" : "核对设备停播回执",
        "consent-playback-stops",
        busy || stops.reading,
      ),
    );
    panel.append(row);
  }
  root.querySelector(".family-main")?.prepend(panel);
}
