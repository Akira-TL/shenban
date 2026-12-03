import { sameId } from "../../grants/api/primitives.ts";
import { PlanError } from "../../plans/api.ts";
import { responseStatus } from "../children/api.ts";
import { readBatch, type Detail, type Summary } from "./api.ts";

interface BatchScope {
  readonly orgId: string;
  readonly groupId: string | null;
  readonly signal: AbortSignal;
}

export function matchesScope(context: BatchScope, value: Summary): boolean {
  return (
    sameId(context.orgId, value.orgId) &&
    (context.groupId === null || (value.groupId !== null && sameId(context.groupId, value.groupId)))
  );
}

export function hasAutomaticWork(value: Detail): boolean {
  return (
    value.results.some((item) => item.status === "withdrawing") ||
    value.operations.some(
      (operation) =>
        operation.dispatchState === "scheduled" ||
        operation.results.some((item) => item.status === "withdrawing"),
    )
  );
}

export function retainTargets(
  selected: Set<string>,
  batch: Detail,
  action: "retry" | "withdraw",
): void {
  const eligible = batch.results.filter((item) =>
    action === "retry"
      ? item.status === "failed"
      : item.publication && (item.status === "published" || item.status === "withdrawal_failed"),
  );
  const ids = new Set(eligible.map((item) => item.childId));
  for (const childId of selected) if (!ids.has(childId)) selected.delete(childId);
}

export class BatchReader<Context extends BatchScope> {
  private reading: AbortController | null = null;
  private polling: ReturnType<typeof setTimeout> | undefined;

  constructor(
    private readonly current: (context: Context, batchId: string) => boolean,
    private readonly show: (context: Context, value: Detail) => void,
    private readonly fail: (error: unknown, retrying: boolean) => void,
  ) {}

  cancel(): void {
    this.reading?.abort();
    this.reading = null;
    clearTimeout(this.polling);
    this.polling = undefined;
  }

  private schedule(context: Context, batchId: string, failures = 0): void {
    const delay = Math.min(3_000 * 2 ** Math.min(failures, 4), 30_000);
    this.polling = setTimeout(() => {
      this.polling = undefined;
      void this.read(context, batchId, true, failures);
    }, delay);
  }

  async read(context: Context, batchId: string, follow = false, failures = 0): Promise<void> {
    if (!this.current(context, batchId)) return;
    const retry = follow || this.polling !== undefined;
    this.cancel();
    const reader = new AbortController();
    this.reading = reader;
    const signal = AbortSignal.any([reader.signal, context.signal]);
    try {
      const value = await readBatch(context.orgId, batchId, signal);
      if (signal.aborted || !this.current(context, batchId)) return;
      if (!matchesScope(context, value)) throw new PlanError("此批次与当前机构或班组不一致。", 403);
      this.show(context, value);
      if (hasAutomaticWork(value)) this.schedule(context, batchId);
    } catch (error) {
      if (signal.aborted || !this.current(context, batchId)) return;
      const status = responseStatus(error);
      const retrying = retry && (status === 0 || status >= 500);
      this.fail(error, retrying);
      if (retrying && !signal.aborted && this.current(context, batchId))
        this.schedule(context, batchId, failures + 1);
    } finally {
      if (this.reading === reader) this.reading = null;
    }
  }
}
