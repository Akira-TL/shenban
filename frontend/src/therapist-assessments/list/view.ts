import { canCancel, entryAction } from "../actions.ts";
import { assessmentStatuses, assessmentTypes, scaleKinds } from "../contracts.ts";
import type { Assessment, AssessmentType, ScaleOption } from "../contracts.ts";
import { therapistReportsPath } from "../report-link.ts";
import { assessmentTaskPath } from "../workspace.ts";
import { scaleLabel } from "./create-dialog.ts";

const time = new Intl.DateTimeFormat("zh-CN", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "Asia/Shanghai",
});

interface RowActions {
  readonly begin: (task: Assessment, action: "start" | "resume" | "open") => void;
  readonly cancel: (task: Assessment) => void;
}

function node<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  value: string,
  className = "",
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  element.textContent = value;
  element.className = className;
  return element;
}

export function assessmentRow(
  task: Assessment,
  child: string,
  scaleAvailable: boolean,
  actions: RowActions,
): HTMLTableRowElement {
  const row = document.createElement("tr");
  row.dataset.assessmentId = task.assessmentId;
  row.append(node("td", child));
  const type = row.insertCell();
  type.append(
    node("strong", assessmentTypes[task.type]),
    node("small", `${task.scaleTitle} · ${scaleKinds[task.scaleKind]}`),
  );
  const status = node("span", assessmentStatuses[task.status], "assessment-state");
  status.dataset.status = task.status;
  row.insertCell().append(status);
  const created = node("time", time.format(new Date(task.createdAt)));
  created.dateTime = task.createdAt;
  row.insertCell().append(created);
  const controls = node("div", "", "assessment-row-actions");
  row.insertCell().append(controls);

  const action = entryAction(task, scaleAvailable);
  if (action) {
    const launch = node(
      "button",
      action === "start" ? "开始评估" : "继续评估",
      "plan-button plan-primary",
    );
    launch.type = "button";
    launch.dataset.assessmentAction = action;
    launch.addEventListener("click", () => actions.begin(task, action));
    controls.append(launch);
  } else {
    if (task.status === "completed" && task.reportId) {
      const report = node("a", "查看评估报告", "plan-button plan-primary");
      report.href = therapistReportsPath(task.orgId, task.childId, task.reportId);
      report.dataset.assessmentAction = "report";
      controls.append(report);
    }
    const history = node("a", canCancel(task) ? "查看任务" : "查看记录", "plan-button");
    history.href = assessmentTaskPath(task, task.assessmentId);
    history.dataset.assessmentAction = "view";
    controls.append(history);
  }
  if (canCancel(task)) {
    const cancel = node("button", "取消评估", "plan-button assessment-danger");
    cancel.type = "button";
    cancel.dataset.assessmentAction = "cancel";
    cancel.addEventListener("click", () => actions.cancel(task));
    controls.append(cancel);
  }
  return row;
}

export function scaleCards(
  scales: readonly ScaleOption[],
  create: (type: AssessmentType) => void,
): readonly HTMLElement[] {
  return (Object.keys(assessmentTypes) as AssessmentType[]).map((type) => {
    const card = node("section", "", "plan-card assessment-plan");
    card.append(node("h3", assessmentTypes[type]));
    const options = scales.filter((scale) => scale.type === type);
    if (options.length === 0) {
      card.append(node("p", "该类型暂无适用的获准量表。", "plan-caption"));
      return card;
    }
    const list = node("ul", "");
    for (const scale of options) list.append(node("li", scaleLabel(scale)));
    const button = node("button", "新建评估", "plan-button");
    button.type = "button";
    button.dataset.assessmentAction = "create";
    button.addEventListener("click", () => create(type));
    card.append(list, button);
    return card;
  });
}
