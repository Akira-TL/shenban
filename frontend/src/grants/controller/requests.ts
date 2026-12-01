import { GrantError, readGrant, readGrantOperation, saveGrant } from "../api/index.ts";
import type { GrantTarget, GrantView, ReadGrantOptions, SaveGrant } from "../api/index.ts";
import { GrantLedger } from "../flow/pending.ts";
import type { PendingGrant } from "../flow/pending.ts";
import type { FamilyScope } from "../flow/state.ts";
import { failureMessage, failureStatus } from "../flow/state.ts";
import type { FamilyWorkspace } from "../flow/workspace.ts";

function currentTarget(target: ReadGrantOptions): ReadGrantOptions {
  return target.subjectType === "person" ? { ...target, orgId: null } : target;
}

function institutionChange(operation: PendingGrant, current: GrantView | null): string | null {
  if (
    !current ||
    operation.subjectType !== "person" ||
    operation.orgId.toLowerCase() === current.orgId.toLowerCase()
  )
    return null;
  return (
    `当前授权所属机构已变化为「${current.subject.organizationName}」。已读取当前真实范围和状态，` +
    "不会根据原回执恢复旧机构权限，也不会自动启用新机构。"
  );
}

export interface RecoveryReview {
  readonly operation: PendingGrant;
  readonly current: GrantView | null;
  readonly scope: FamilyScope;
}

export class GrantRequests {
  readonly ledger = new GrantLedger();
  pending: readonly PendingGrant[] = [];
  review: RecoveryReview | null = null;
  private request: AbortController | null = null;
  private requestScope: FamilyScope | null = null;
  private readonly workspace: FamilyWorkspace;
  private readonly changed: () => void;

  constructor(workspace: FamilyWorkspace, changed: () => void) {
    this.workspace = workspace;
    this.changed = changed;
  }

  suspend(): void {
    this.request?.abort();
    this.request = null;
    this.requestScope = null;
    this.review = null;
    this.pending = [];
  }

  get active(): boolean {
    return this.request !== null;
  }

  stopWaiting(): void {
    const scope = this.requestScope;
    this.request?.abort();
    this.request = null;
    this.requestScope = null;
    this.review = null;
    if (scope && this.workspace.matches(scope)) {
      this.workspace.patch({
        busy: false,
        notice: { tone: "info", message: "已停止等待并保留原核对标识；这不会回滚服务端请求。" },
      });
      this.restore();
    }
  }

  restore(): void {
    const actor = this.workspace.session?.data.userId;
    try {
      this.pending = actor ? this.ledger.read(actor) : [];
    } catch {
      this.pending = [];
      this.workspace.patch({
        notice: { tone: "error", message: "恢复标识暂不能读取，新的提交已暂停。" },
      });
    }
    this.changed();
  }

  currentPending(): PendingGrant | undefined {
    return this.pending.find(
      (item) =>
        item.childId === this.workspace.selectedId &&
        item.userId === this.workspace.session?.data.userId,
    );
  }

  async run(
    target: GrantTarget,
    body: SaveGrant,
    scope: FamilyScope,
    done: (current: GrantView) => void,
    failed: (error: unknown) => void,
  ): Promise<void> {
    if (!this.workspace.matches(scope) || !this.workspace.session || this.workspace.state.busy)
      return;
    const operation: PendingGrant = {
      userId: scope.userId,
      childId: scope.childId,
      subjectType: target.subjectType,
      subjectId: target.subjectId,
      orgId: body.orgId ?? target.orgId ?? "",
      operationId: crypto.randomUUID(),
      expectedRevision: body.expectedRevision,
      action: body.status,
    };
    try {
      this.ledger.remember(operation);
      this.pending = this.ledger.read(scope.userId);
      if (!this.pending.some((item) => item.operationId === operation.operationId))
        throw new Error("本次核对标识未能读回，请检查本机存储；本次尚未发送。");
    } catch (error: unknown) {
      failed(error);
      return;
    }
    const controller = new AbortController();
    this.request = controller;
    this.requestScope = scope;
    const csrf = this.workspace.session.meta.csrfToken;
    this.workspace.patch({ busy: true });
    this.changed();
    let committed = false;
    try {
      const reply = await saveGrant({
        ...target,
        childId: scope.childId,
        expectedGuardianId: scope.userId,
        body,
        csrfToken: csrf,
        idempotencyKey: operation.operationId,
        signal: controller.signal,
      });
      committed = true;
      if (!this.workspace.matches(scope) || controller.signal.aborted) return;
      const current = await readGrant(
        currentTarget({
          ...target,
          childId: scope.childId,
          expectedGuardianId: scope.userId,
          minimumRevision: reply.data.revision,
          signal: controller.signal,
        }),
      );
      if (!this.workspace.matches(scope) || controller.signal.aborted) return;
      this.ledger.finish(operation);
      this.workspace.observe(current.meta.serverTime);
      await this.workspace.refreshGrants();
      if (this.workspace.matches(scope)) {
        done(current.data);
        const message = institutionChange(operation, current.data);
        if (message && this.workspace.matches(scope))
          this.workspace.patch({ notice: { tone: "info", message } });
      }
    } catch (error: unknown) {
      const uncertain =
        committed ||
        controller.signal.aborted ||
        (error instanceof GrantError &&
          (error.outcomeUnknown || error.code === "IDEMPOTENCY_MISMATCH"));
      if (!uncertain) {
        try {
          this.ledger.finish(operation);
        } catch {}
      }
      if (!this.workspace.matches(scope) || controller.signal.aborted) return;
      if (failureStatus(error) === 401) this.workspace.reject(error);
      else if ([403, 404].includes(failureStatus(error))) {
        if ((await this.workspace.revalidate()) && this.workspace.matches(scope)) failed(error);
      } else failed(error);
    } finally {
      if (this.request === controller) {
        this.request = null;
        this.requestScope = null;
        if (this.workspace.matches(scope)) {
          this.workspace.patch({ busy: false });
          this.restore();
        }
      }
    }
  }

  async query(operation: PendingGrant): Promise<void> {
    if (!(await this.workspace.revalidate())) return;
    const scope = this.workspace.scope();
    if (!scope || scope.userId !== operation.userId || scope.childId !== operation.childId) return;
    this.request?.abort();
    const controller = new AbortController();
    this.request = controller;
    this.requestScope = scope;
    this.workspace.patch({ busy: true });
    this.review = null;
    const target: GrantTarget = {
      childId: scope.childId,
      expectedGuardianId: scope.userId,
      subjectType: operation.subjectType,
      subjectId: operation.subjectId,
      orgId: operation.orgId,
      signal: controller.signal,
    };
    let historical = false;
    try {
      const fact = await readGrantOperation({
        ...target,
        operationId: operation.operationId,
        expectedRevision: operation.expectedRevision,
      });
      historical = true;
      const current = await readGrant(
        currentTarget({ ...target, minimumRevision: fact.data.result.revision }),
      );
      if (!this.workspace.matches(scope) || controller.signal.aborted) return;
      this.ledger.finish(operation);
      this.workspace.observe(current.meta.serverTime);
      await this.workspace.refreshGrants();
      if (!this.workspace.matches(scope) || controller.signal.aborted) return;
      const changed = institutionChange(operation, current.data);
      this.workspace.patch({
        notice: {
          tone: changed ? "info" : "success",
          message: changed ?? "原操作已核对，当前授权已重新读取。",
        },
      });
    } catch (error: unknown) {
      if (!this.workspace.matches(scope) || controller.signal.aborted) return;
      if (failureStatus(error) === 401) {
        this.workspace.reject(error);
        return;
      }
      if (
        error instanceof GrantError &&
        error.status === 404 &&
        !historical &&
        (await this.workspace.revalidate())
      ) {
        let current: GrantView | null = null;
        try {
          current = (
            await readGrant(
              currentTarget({ ...target, minimumRevision: operation.expectedRevision }),
            )
          ).data;
        } catch (failure: unknown) {
          if (!(
            failure instanceof GrantError &&
            failure.status === 404 &&
            operation.expectedRevision === 0
          )) {
            if (failureStatus(failure) === 401) this.workspace.reject(failure);
            else if (
              (![403, 404].includes(failureStatus(failure)) ||
                (await this.workspace.revalidate())) &&
              this.workspace.matches(scope)
            )
              this.workspace.patch({ notice: { tone: "error", message: failureMessage(failure) } });
            return;
          }
        }
        if (!this.workspace.matches(scope) || controller.signal.aborted) return;
        this.review = { operation, current, scope };
        const changed = institutionChange(operation, current);
        this.workspace.patch({
          notice: {
            tone: "info",
            message: changed
              ? `暂未查到原操作。${changed}不能据此认定原提交已取消，可继续查询或仅结束本地核对。`
              : "暂未查到原操作。已重新核对当前授权，可继续查询或明确结束本地核对。",
          },
        });
      } else {
        if ([403, 404].includes(failureStatus(error)) && !(await this.workspace.revalidate()))
          return;
        if (this.workspace.matches(scope))
          this.workspace.patch({
            notice: {
              tone: "error",
              message: historical
                ? "原操作事实已找到，但当前状态尚未核对，已保留标识，请稍后继续查询。"
                : failureMessage(error),
            },
          });
      }
    } finally {
      if (this.request === controller) {
        this.request = null;
        this.requestScope = null;
        if (this.workspace.matches(scope)) {
          this.workspace.patch({ busy: false });
          this.restore();
        }
      }
    }
  }

  finishReview(): void {
    const review = this.review;
    const scope = this.workspace.scope();
    if (
      !review ||
      !scope ||
      !this.workspace.matches(review.scope) ||
      scope.userId !== review.operation.userId ||
      scope.childId !== review.operation.childId
    )
      return;
    this.ledger.finish(review.operation);
    this.review = null;
    this.restore();
    this.workspace.patch({
      notice: { tone: "info", message: "已结束本地核对。这不会撤回服务端已经提交的请求。" },
    });
  }
}
