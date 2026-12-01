import type { FamilyWorkspace } from "../flow/workspace.ts";
import { failureMessage, failureStatus } from "../flow/state.ts";
import type { CollectionState } from "../view/contracts.ts";
import type { FamilyMember } from "./contracts.ts";
import { readFamilyMembersPage } from "./client.ts";
import { GrantError } from "../api/errors.ts";
import { uniqueIds } from "../api/primitives.ts";

export type FamilyMembersHost = Pick<
  FamilyWorkspace,
  "scope" | "matches" | "state" | "revalidate" | "patch" | "observe" | "reject"
>;

export class FamilyMembersFlow {
  private readonly host: FamilyMembersHost;
  private request: AbortController | null = null;
  private cursor: string | null = null;
  private generation = 0;
  private scheduled = false;

  constructor(host: FamilyMembersHost) {
    this.host = host;
  }

  suspend(): void {
    this.generation++;
    this.request?.abort();
    this.request = null;
    this.cursor = null;
    this.scheduled = false;
  }

  ensure(): void {
    const scope = this.host.scope();
    if (
      !scope ||
      this.request ||
      this.scheduled ||
      this.host.state.family.members.phase !== "stale"
    )
      return;
    this.scheduled = true;
    const generation = this.generation;
    queueMicrotask(() => {
      if (generation !== this.generation) return;
      this.scheduled = false;
      if (this.host.matches(scope)) void this.read();
    });
  }

  private update(members: CollectionState<FamilyMember>): void {
    this.host.patch({ family: { ...this.host.state.family, members } });
  }

  async read(append = false): Promise<void> {
    const scope = this.host.scope();
    const child = this.host.state.selectedChild;
    const previous = this.host.state.family.members;
    if (
      !scope ||
      !child ||
      child.childId !== scope.childId ||
      this.request ||
      (append && (!previous.hasMore || !this.cursor || previous.loadingMore))
    )
      return;
    const controller = new AbortController();
    this.scheduled = false;
    this.request = controller;
    const generation = ++this.generation;
    const current = (): boolean =>
      generation === this.generation && !controller.signal.aborted && this.host.matches(scope);
    this.update({
      ...previous,
      items: append ? previous.items : [],
      phase: append ? previous.phase : "loading",
      loadingMore: append,
      error: null,
    });
    try {
      if (!(await this.host.revalidate()) || !current()) return;
      const reply = await readFamilyMembersPage({
        childId: scope.childId,
        primaryGuardianId: scope.userId,
        relationshipId: scope.relationshipId,
        relationshipRevision: scope.relationshipRevision,
        dataOrigin: child.dataOrigin,
        cursor: append ? (this.cursor ?? undefined) : undefined,
        signal: controller.signal,
      });
      if (!current()) return;
      const items = append ? [...previous.items, ...reply.data] : reply.data;
      if (
        !uniqueIds(items.map((item) => item.relationshipId)) ||
        !uniqueIds(items.map((item) => item.guardianId))
      )
        throw new GrantError("家庭成员分页出现重复关系，请从第一页重新读取。", {
          kind: "contract",
        });
      this.cursor = reply.meta.nextCursor;
      this.host.observe(reply.meta.serverTime);
      this.update({
        phase: items.length ? "ready" : "empty",
        items,
        hasMore: reply.meta.hasMore,
        loadingMore: false,
        error: null,
      });
    } catch (error: unknown) {
      if (!current()) return;
      const status = failureStatus(error);
      if (status === 401 || (error instanceof GrantError && error.kind === "contract")) {
        this.host.reject(error);
        return;
      }
      if ([403, 404].includes(status) && !(await this.host.revalidate())) return;
      if (!current()) return;
      const retained = append && ![403, 404].includes(status);
      this.update({
        phase: retained && previous.items.length ? "ready" : "error",
        items: retained ? previous.items : [],
        hasMore: retained ? previous.hasMore : false,
        loadingMore: false,
        error: [403, 404].includes(status)
          ? "当前家庭成员列表暂时无法读取，请重新核对。"
          : failureMessage(error),
      });
    } finally {
      if (this.request === controller) this.request = null;
    }
  }
}
