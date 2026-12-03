import { sameId } from "../grants/api/primitives.ts";
import { childPath, requestedChild } from "../parent-overview/selection.ts";
import type { ChildChoice } from "../recognition-profile/access.ts";
import {
  reportsPath,
  selectedWeek,
  weeks,
  type FamilyObservation,
  type ObservationPage,
  type Week,
} from "./contracts.ts";
import { reportReturn, reportVersionPath, requestedReportVersion } from "./navigation.ts";

export function control<T extends HTMLElement>(id: string, kind: new () => T): T {
  const element = document.getElementById(`reports-${id}`);
  if (!(element instanceof kind)) throw new Error(`成长报告缺少控件 ${id}`);
  return element;
}

function row(record: FamilyObservation, guardianId: string): HTMLLIElement {
  const item = document.createElement("li");
  item.className = "reports-record";
  item.dataset.observationId = record.observationId;
  const header = document.createElement("div");
  header.className = "reports-record-header";
  const date = document.createElement("time");
  date.dateTime = date.textContent = record.date;
  const revision = document.createElement("p");
  revision.className = "reports-muted";
  revision.textContent = `第 ${record.revision} 版`;
  const details = document.createElement("div");
  details.append(date, revision);
  header.append(details);
  if (sameId(record.authorId, guardianId)) {
    const edit = document.createElement("button");
    edit.type = "button";
    edit.className = "reports-action";
    edit.dataset.editObservation = record.observationId;
    edit.setAttribute("aria-haspopup", "dialog");
    edit.setAttribute("aria-label", `编辑 ${record.date} 的家庭观察`);
    edit.textContent = "编辑";
    header.append(edit);
  }
  const observation = document.createElement("p");
  observation.className = "reports-observation-text";
  observation.textContent = record.text;
  item.append(header, observation);
  return item;
}

interface Actions {
  readonly selectChild: (childId: string) => void;
  readonly selectWeek: (week: Week) => void;
  readonly refresh: () => void;
  readonly more: () => void;
  readonly add: () => void;
  readonly edit: (id: string) => void;
}

export class ReportsView {
  private readonly back = control("back", HTMLAnchorElement);
  private readonly nav = control("nav", HTMLElement);
  private readonly routes = this.nav.querySelectorAll<HTMLAnchorElement>("a[data-reports-route]");
  private readonly child = control("child", HTMLSelectElement);
  private readonly directory = control("directory", HTMLLabelElement);
  private readonly weeks = control("weeks", HTMLDivElement);
  private readonly results = control("results", HTMLDivElement);
  private readonly period = control("period", HTMLParagraphElement);
  private readonly feedback = control("feedback", HTMLDivElement);
  private readonly status = control("status", HTMLParagraphElement);
  private readonly account = control("account", HTMLAnchorElement);
  private readonly retry = control("retry", HTMLButtonElement);
  private readonly list = control("list", HTMLUListElement);
  private readonly empty = control("empty", HTMLParagraphElement);
  private readonly more = control("more", HTMLButtonElement);
  private readonly moreStatus = control("more-status", HTMLParagraphElement);
  private readonly add = control("add", HTMLButtonElement);

  constructor(actions: Actions) {
    this.child.addEventListener("change", () => actions.selectChild(this.child.value));
    for (const button of this.weeks.querySelectorAll<HTMLButtonElement>("button[data-week]")) {
      const week = button.dataset.week;
      if (week === "current" || week === "previous") {
        button.addEventListener("click", () => actions.selectWeek(week));
      }
    }
    control("refresh", HTMLButtonElement).addEventListener("click", actions.refresh);
    this.retry.addEventListener("click", actions.refresh);
    this.more.addEventListener("click", actions.more);
    this.add.addEventListener("click", actions.add);
    this.list.addEventListener("click", (event) => {
      if (!(event.target instanceof Element)) return;
      const edit = event.target.closest<HTMLButtonElement>("[data-edit-observation]");
      if (edit?.dataset.editObservation) actions.edit(edit.dataset.editObservation);
    });
  }

  setDirectory(
    choices: readonly ChildChoice[],
    childId: string | null,
    week: Week,
    exact = false,
  ): void {
    const placeholder = new Option("请选择孩子", "", false, childId === null);
    placeholder.disabled = true;
    this.child.replaceChildren(
      placeholder,
      ...choices.map(
        ({ nickname, childId: id }) => new Option(nickname, id, false, id === childId),
      ),
    );
    this.directory.hidden = exact || !choices.length;
    this.weeks.hidden = exact || !childId;
    for (const button of this.weeks.querySelectorAll<HTMLButtonElement>("button[data-week]")) {
      button.setAttribute("aria-pressed", String(button.dataset.week === week));
    }
  }

  setLinks(authorized: boolean, childId: string | null): void {
    const back = authorized
      ? reportReturn(document.referrer, location.origin, childId)
      : { href: "/", label: "首页" };
    this.back.href = back.href;
    this.back.setAttribute("aria-label", `返回${back.label}`);
    for (const link of this.routes) {
      const path = link.dataset.reportsRoute;
      if (path) link.href = childPath(path, authorized ? childId : null);
    }
    this.nav.hidden = !authorized;
  }

  notice(message: string, action?: "retry" | "account"): void {
    const search = location.search;
    const child = requestedChild(search) ?? null;
    const exact = requestedReportVersion(search);
    const query = new URLSearchParams({
      next: exact ? reportVersionPath(child, exact) : reportsPath(child, selectedWeek(search)),
    });
    this.account.href = action === "account" ? `/account?${query}` : "/account";
    this.status.textContent = message;
    this.feedback.hidden = !message;
    this.retry.hidden = action !== "retry";
    this.account.hidden = action !== "account";
  }

  clear(): void {
    this.results.hidden = true;
    this.period.hidden = true;
    this.period.textContent = this.empty.textContent = this.moreStatus.textContent = "";
    this.list.replaceChildren();
    this.more.hidden = true;
  }

  showPage(page: ObservationPage, week: Week, guardianId: string): void {
    const { start, end, timezone } = page.period;
    this.period.textContent = `${start} 至 ${end} · 家庭时区 ${timezone}`;
    this.period.hidden = false;
    this.empty.textContent = `${weeks[week]}还没有家庭观察。`;
    this.empty.hidden = page.records.length > 0;
    const active = document.activeElement;
    const id = active instanceof HTMLButtonElement ? active.dataset.editObservation : undefined;
    this.list.replaceChildren(...page.records.map((record) => row(record, guardianId)));
    this.more.hidden = page.nextCursor === null;
    this.results.hidden = false;
    if (id) this.editorOpener(id).focus();
    else if (active === this.more && this.more.hidden)
      control("family-title", HTMLHeadingElement).focus();
  }

  paging(busy: boolean, message: string): void {
    this.more.setAttribute("aria-disabled", String(busy));
    this.moreStatus.textContent = message;
  }

  focusFilter(filter: "child" | Week): void {
    if (filter === "child") this.child.focus();
    else this.weeks.querySelector<HTMLButtonElement>(`[data-week="${filter}"]`)?.focus();
  }

  editorOpener(id?: string): HTMLButtonElement {
    if (id) {
      const edit = this.list.querySelector<HTMLButtonElement>(`[data-edit-observation="${id}"]`);
      if (edit) return edit;
    }
    return this.add;
  }
}
