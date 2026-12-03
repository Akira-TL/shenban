import { sameId } from "../grants/api/primitives.ts";
import { control, statusText } from "../plans/navigation.ts";
import { readReports } from "../professional-reports/api.ts";
import type { ReportVersion } from "../professional-reports/contracts.ts";
import { checkCursor, reportPath } from "./routes.ts";
import type { ReportContext } from "./scope.ts";
import { periodLabel, showReportStatus } from "./view.ts";

const library = control("report-library", HTMLElement);
const title = control("report-library-title", HTMLElement);
const all = control("report-all", HTMLAnchorElement);
const current = control("report-current", HTMLAnchorElement);
const list = control("report-list", HTMLElement);
const notice = control("report-list-notice", HTMLElement);
const more = control("report-more", HTMLButtonElement);

interface Listing {
  readonly context: ReportContext;
  readonly selected: ReportVersion | null;
  readonly request: AbortController;
  readonly visited: Set<string>;
  readonly versions: Set<string>;
  cursor: string | null;
  loading: boolean;
}

function row(report: ReportVersion, listing: Listing): HTMLLIElement {
  const item = document.createElement("li");
  const link = document.createElement("a");
  const name = document.createElement("strong");
  const status = document.createElement("span");
  const period = document.createElement("span");
  const target =
    report.status === "signed"
      ? { reportVersionId: report.reportVersionId }
      : { reportId: report.reportId };
  link.href = reportPath({ ...listing.context.scope, ...target });
  if (listing.selected && sameId(report.reportVersionId, listing.selected.reportVersionId))
    link.setAttribute("aria-current", "true");
  name.textContent = `${report.scoreSource.scaleTitle} · 第 ${report.version} 版`;
  status.className = "assessment-state";
  showReportStatus(status, report.status);
  period.className = "plan-caption";
  period.textContent = periodLabel(report.period.start, report.period.end, report.period.tz);
  link.append(name, status, period);
  item.append(link);
  return item;
}

export class ReportHistory {
  private listing: Listing | null = null;

  constructor(private readonly rejectAccess: (error: unknown) => boolean) {
    more.addEventListener("click", () => void this.load());
  }

  clear(): void {
    this.listing?.request.abort();
    this.listing = null;
    list.replaceChildren();
    notice.textContent = "";
    more.hidden = true;
    library.hidden = true;
  }

  show(context: ReportContext, selected: ReportVersion | null): void {
    this.clear();
    title.textContent = selected ? "报告版本历史" : context.signedOnly ? "已签发报告" : "报告列表";
    all.hidden = selected === null;
    all.href = reportPath(context.scope);
    current.hidden = selected === null || context.signedOnly;
    current.href = reportPath({ ...context.scope, reportId: selected?.reportId });
    this.listing = {
      context,
      selected,
      request: new AbortController(),
      visited: new Set(),
      versions: new Set(),
      cursor: null,
      loading: false,
    };
    library.hidden = false;
    void this.load();
  }

  private async load(): Promise<void> {
    const listing = this.listing;
    if (!listing || listing.loading) return;
    const { context, selected, request } = listing;
    const signal = AbortSignal.any([request.signal, context.signal]);
    listing.loading = true;
    notice.textContent = "正在读取报告列表…";
    more.disabled = true;
    try {
      const page = await readReports(context.scope.childId, {
        orgId: context.scope.orgId,
        signedOnly: context.signedOnly,
        status: context.signedOnly ? "signed" : undefined,
        cursor: listing.cursor,
        limit: 20,
        signal,
      });
      signal.throwIfAborted();
      listing.cursor = checkCursor(page.nextCursor, listing.visited);
      for (const report of page.reports) {
        if (selected && !sameId(selected.reportId, report.reportId)) continue;
        const id = report.reportVersionId.toLowerCase();
        if (listing.versions.has(id)) continue;
        listing.versions.add(id);
        list.append(row(report, listing));
      }
      notice.textContent =
        listing.versions.size > 0
          ? ""
          : listing.cursor
            ? "本页没有匹配的版本，可以继续加载。"
            : context.signedOnly
              ? "没有可读取的已签发报告。"
              : "没有可读取的评估报告。";
      more.textContent = "加载更多";
      more.hidden = listing.cursor === null;
    } catch (error) {
      if (signal.aborted || this.rejectAccess(error)) return;
      notice.textContent = statusText(error);
      more.textContent = "重试读取";
      more.hidden = false;
    } finally {
      if (this.listing === listing) more.disabled = false;
      listing.loading = false;
    }
  }
}
