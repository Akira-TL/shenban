import { MemberInvitationError } from "../../member-invitations/http.ts";
import { auditFailure, readAuditDetail } from "./api.ts";
import type { AuditDetailState, AuditScope, AuditView } from "./contracts.ts";
import { sameAuditEvent } from "./guards.ts";

export function sameAuditScope(left: AuditScope | null, right: AuditScope | null): boolean {
  return (
    left !== null &&
    right !== null &&
    left.orgId === right.orgId &&
    left.userId === right.userId &&
    left.sessionId === right.sessionId &&
    left.identityProvider === right.identityProvider &&
    left.identitySubject === right.identitySubject &&
    left.membershipId === right.membershipId &&
    left.membershipRevision === right.membershipRevision
  );
}

interface AuditDetailHost {
  readonly scope: () => AuditScope | null;
  readonly changed: () => void;
  readonly expired: (error: MemberInvitationError) => void;
  readonly denied?: (error: MemberInvitationError) => void;
}

export class AuditDetailLoader {
  private readonly host: AuditDetailHost;
  private controller: AbortController | null = null;
  private generation = 0;
  private context: AuditScope | null = null;
  private currentState: AuditDetailState | null = null;

  constructor(host: AuditDetailHost) {
    this.host = host;
  }

  get state(): AuditDetailState | null {
    if (this.currentState && !sameAuditScope(this.context, this.host.scope())) this.close(false);
    return this.currentState;
  }

  close(notify = true): void {
    this.generation++;
    this.controller?.abort();
    this.controller = null;
    this.context = null;
    this.currentState = null;
    if (notify) this.host.changed();
  }

  async open(event: AuditView): Promise<void> {
    this.close(false);
    const context = this.host.scope();
    if (!context || event.orgId !== context.orgId) {
      this.host.changed();
      return;
    }
    const controller = new AbortController();
    const generation = this.generation;
    this.controller = controller;
    this.context = context;
    this.currentState = { phase: "loading", event };
    this.host.changed();
    try {
      const reply = await readAuditDetail({
        orgId: context.orgId,
        auditId: event.auditId,
        signal: controller.signal,
      });
      if (!this.current(controller, generation)) return;
      if (!sameAuditEvent(reply.data.event, event))
        throw new MemberInvitationError("审计事件与列表记录不一致。", { kind: "contract" });
      this.currentState = { phase: "ready", event, reply };
      this.host.changed();
    } catch (error: unknown) {
      if (!this.current(controller, generation)) return;
      const problem = auditFailure(error);
      if (problem.status === 401) {
        this.close(false);
        this.host.expired(problem);
        return;
      }
      if ([403, 404].includes(problem.status) && this.host.denied) {
        this.close(false);
        this.host.denied(problem);
        return;
      }
      this.currentState = {
        phase: [403, 404].includes(problem.status) ? "denied" : "error",
        event,
        message: problem.message,
        requestId: problem.requestId,
      };
      this.host.changed();
    }
  }

  private current(controller: AbortController, generation: number): boolean {
    if (
      controller.signal.aborted ||
      this.controller !== controller ||
      this.generation !== generation
    )
      return false;
    if (!sameAuditScope(this.context, this.host.scope())) {
      this.close();
      return false;
    }
    return true;
  }
}
