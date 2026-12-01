import { AccountError, restoreSession } from "../account/api.ts";
import type { IdentityResponse } from "../account/contracts.ts";
import { readMemberInvitationPage, MemberInvitationError } from "../member-invitations/index.ts";
import { readMemberOrganizations, readMemberSummary } from "../member-mutations/index.ts";
import { MemberError, readMemberPage } from "../members/index.ts";
import { isMemberRole, isMemberStatus } from "../members/guards.ts";
import type { TeamViewState } from "./contracts.ts";

export function failure(error: unknown): string {
  if (error instanceof MemberInvitationError) {
    const revision = error.details?.currentRevision;
    return error.message + (revision ? ` 当前版本为${revision}。` : "");
  }
  if (error instanceof MemberError)
    return error.message + (error.currentRevision ? ` 当前版本为${error.currentRevision}。` : "");
  if (error instanceof AccountError) return error.message;
  return "请求未完成，请核对网络后重新读取。";
}

export function accessFailure(error: unknown): boolean {
  return (
    (error instanceof AccountError ||
      error instanceof MemberError ||
      error instanceof MemberInvitationError) &&
    [401, 403, 404].includes(error.status)
  );
}

function invitationStatus(value: string) {
  return value === "invited" || value === "accepted" || value === "expired" || value === "revoked"
    ? value
    : undefined;
}

export class TeamWorkspace {
  readonly state: TeamViewState = {
    phase: "loading",
    actor: null,
    organizations: [],
    selectedOrgId: null,
    moreOrganizations: false,
    permissions: { invite: false, update: false, audit: false },
    summary: null,
    tab: "members",
    members: [],
    invitations: [],
    filters: { q: "", role: "", status: "" },
    paging: { page: 1, previous: false, next: false },
    busy: false,
    notice: null,
  };
  session: IdentityResponse | null = null;
  private controller: AbortController | null = null;
  private listController: AbortController | null = null;
  private epoch = 0;
  private listEpoch = 0;
  private organizationCursor: string | null = null;
  private cursors: (string | undefined)[] = [undefined];
  private nextCursor: string | null = null;
  private pageIndex = 0;
  private expiry: ReturnType<typeof setTimeout> | null = null;
  private serverTime = Date.now();
  private observedAt = performance.now();

  constructor(
    readonly changed: () => void,
    readonly identityChanged: () => void,
  ) {}

  now(): number {
    return this.serverTime + performance.now() - this.observedAt;
  }

  private observe(value: string): void {
    this.serverTime = Date.parse(value);
    this.observedAt = performance.now();
  }

  clear(): void {
    this.state.permissions = { invite: false, update: false, audit: false };
    this.state.members = [];
    this.state.invitations = [];
    this.state.summary = null;
    this.nextCursor = null;
    this.state.paging = { page: 1, previous: false, next: false };
  }

  suspend(): void {
    this.epoch++;
    this.listEpoch++;
    this.controller?.abort();
    this.listController?.abort();
    if (this.expiry) clearTimeout(this.expiry);
    this.expiry = null;
    this.clear();
    this.state.actor = null;
    this.state.organizations = [];
    this.state.moreOrganizations = false;
    this.session = null;
    this.state.busy = false;
    this.state.phase = "loading";
    this.changed();
  }

  reject(error: unknown): void {
    this.suspend();
    this.identityChanged();
    this.state.selectedOrgId = null;
    this.state.phase =
      (error instanceof AccountError ||
        error instanceof MemberError ||
        error instanceof MemberInvitationError) &&
      error.status === 401
        ? "signedOut"
        : "error";
    this.state.notice = { kind: "error", message: failure(error) };
    this.changed();
  }

  async boot(): Promise<void> {
    const selected = this.state.selectedOrgId;
    const previous = this.session;
    this.suspend();
    const epoch = this.epoch;
    const controller = new AbortController();
    this.controller = controller;
    try {
      const session = await restoreSession(controller.signal);
      if (epoch !== this.epoch || controller.signal.aborted || document.hidden) return;
      if (
        previous &&
        (previous.data.userId !== session.data.userId ||
          previous.data.identityProvider !== session.data.identityProvider ||
          previous.data.identitySubject !== session.data.identitySubject)
      )
        this.identityChanged();
      this.session = session;
      this.observe(session.meta.serverTime);
      this.state.actor = {
        userId: session.data.userId,
        displayName: session.data.displayName,
        localTesting: session.data.identityProvider === "local_research",
      };
      const choices = await readMemberOrganizations({ signal: controller.signal });
      if (epoch !== this.epoch || controller.signal.aborted || document.hidden) return;
      this.state.organizations = choices.data;
      this.organizationCursor = choices.meta.nextCursor;
      this.state.moreOrganizations = choices.meta.hasMore;
      if (selected) {
        while (
          epoch === this.epoch &&
          !controller.signal.aborted &&
          !this.state.organizations.some((value) => value.orgId === selected) &&
          this.organizationCursor
        )
          await this.moreOrganizations(controller.signal);
      }
      if (epoch !== this.epoch || controller.signal.aborted) return;
      this.state.selectedOrgId =
        this.state.organizations.find((value) => value.orgId === selected)?.orgId ??
        (selected ? null : (this.state.organizations[0]?.orgId ?? null));
      this.state.phase = "ready";
      this.state.notice =
        selected && !this.state.selectedOrgId
          ? { kind: "error", message: "原机构已不在当前有效管理范围内，请重新选择。" }
          : null;
      this.resetPaging();
      await this.load();
      if (epoch === this.epoch) this.armExpiry();
    } catch (error: unknown) {
      if (epoch !== this.epoch || controller.signal.aborted) return;
      this.reject(error);
    }
    this.changed();
  }

  async moreOrganizations(signal?: AbortSignal): Promise<void> {
    const cursor = this.organizationCursor;
    if (!cursor || !this.session || signal?.aborted) return;
    const epoch = this.epoch;
    const response = await readMemberOrganizations({ cursor, signal });
    if (epoch !== this.epoch || signal?.aborted) return;
    const ids = new Set(this.state.organizations.map((value) => value.orgId));
    if (response.data.some((value) => ids.has(value.orgId)))
      throw new Error("机构分页返回重复内容");
    this.state.organizations = [...this.state.organizations, ...response.data];
    this.organizationCursor = response.meta.nextCursor;
    this.state.moreOrganizations = response.meta.hasMore;
    this.changed();
  }

  resetPaging(): void {
    this.pageIndex = 0;
    this.cursors = [undefined];
    this.nextCursor = null;
  }

  async select(orgId: string): Promise<void> {
    if (!this.state.organizations.some((value) => value.orgId === orgId)) return;
    this.state.selectedOrgId = orgId;
    this.state.notice = null;
    this.state.filters = { q: "", role: "", status: "" };
    this.resetPaging();
    await this.load();
  }

  private updatePermissions(): boolean {
    const orgId = this.state.selectedOrgId;
    const member = this.session?.data.memberships.find((value) => value.orgId === orgId);
    const allowed =
      member?.role === "admin" &&
      member.status === "active" &&
      member.resources.includes(orgId ?? "") &&
      Date.parse(member.expiresAt) > this.now();
    this.state.permissions = {
      invite: Boolean(allowed && member.actions.includes("members.invite")),
      update: Boolean(allowed && member.actions.includes("members.update")),
      audit: Boolean(allowed && member.actions.includes("audit.read")),
    };
    return Boolean(allowed && member.actions.includes("members.read"));
  }

  async revalidate(): Promise<boolean> {
    const previous = this.session;
    if (!previous || !this.state.selectedOrgId) return false;
    const epoch = this.epoch;
    const controller = new AbortController();
    this.controller = controller;
    this.state.busy = true;
    this.changed();
    try {
      const current = await restoreSession(controller.signal);
      if (epoch !== this.epoch || controller.signal.aborted || document.hidden) return false;
      if (
        current.data.userId !== previous.data.userId ||
        current.data.identityProvider !== previous.data.identityProvider ||
        current.data.identitySubject !== previous.data.identitySubject
      ) {
        this.identityChanged();
        await this.boot();
        return false;
      }
      this.session = current;
      this.observe(current.meta.serverTime);
      if (!this.updatePermissions()) {
        this.reject(new MemberError("当前账号已无此机构的有效成员读取权限。", { status: 404 }));
        return false;
      }
      return true;
    } catch (error: unknown) {
      if (epoch === this.epoch && !controller.signal.aborted) this.reject(error);
      return false;
    } finally {
      if (epoch === this.epoch) {
        this.state.busy = false;
        this.changed();
      }
    }
  }

  async paginate(next: boolean): Promise<void> {
    if (next && this.nextCursor) {
      this.cursors[this.pageIndex + 1] = this.nextCursor;
      this.pageIndex++;
    } else if (!next && this.pageIndex > 0) this.pageIndex--;
    else return;
    await this.load();
  }

  async load(): Promise<void> {
    this.listController?.abort();
    const controller = new AbortController();
    this.listController = controller;
    const epoch = ++this.listEpoch;
    const orgId = this.state.selectedOrgId;
    this.clear();
    if (!orgId || !this.session) {
      this.changed();
      return;
    }
    this.updatePermissions();
    if (this.state.notice?.kind === "error") this.state.notice = null;
    this.state.busy = true;
    this.changed();
    const options = {
      orgId,
      q: this.state.filters.q,
      role: isMemberRole(this.state.filters.role) ? this.state.filters.role : undefined,
      cursor: this.cursors[this.pageIndex],
      limit: 20,
    };
    const list =
      this.state.tab === "members"
        ? readMemberPage(
            {
              ...options,
              status: isMemberStatus(this.state.filters.status)
                ? this.state.filters.status
                : undefined,
            },
            controller.signal,
          )
        : readMemberInvitationPage(
            { ...options, status: invitationStatus(this.state.filters.status) },
            controller.signal,
          );
    const results = await Promise.allSettled([
      list,
      readMemberSummary({ orgId, signal: controller.signal }),
    ]);
    if (epoch !== this.listEpoch || controller.signal.aborted || document.hidden) return;
    const denied = results.find(
      (value) => value.status === "rejected" && accessFailure(value.reason),
    );
    if (denied?.status === "rejected") {
      this.reject(denied.reason);
      return;
    }
    const [page, summary] = results;
    this.state.phase = page?.status === "fulfilled" ? "ready" : "error";
    if (page?.status === "fulfilled") {
      if (this.state.tab === "members")
        this.state.members = page.value.data.filter(
          (value) => "membershipId" in value && "orgId" in value,
        );
      else this.state.invitations = page.value.data.filter((value) => "invitationId" in value);
      this.nextCursor = page.value.meta.nextCursor;
      this.state.paging = {
        page: this.pageIndex + 1,
        previous: this.pageIndex > 0,
        next: page.value.meta.hasMore,
      };
      this.observe(page.value.meta.serverTime);
    } else if (page?.status === "rejected")
      this.state.notice = { kind: "error", message: failure(page.reason) };
    if (summary?.status === "fulfilled") this.state.summary = summary.value.data;
    else if (summary?.status === "rejected")
      this.state.notice = { kind: "error", message: failure(summary.reason) };
    this.state.busy = false;
    this.armExpiry();
    this.changed();
  }

  private armExpiry(): void {
    if (this.expiry) clearTimeout(this.expiry);
    if (!this.session) return;
    const times = [
      this.session.meta.sessionExpiresAt,
      ...this.state.members.map((value) => value.expiresAt),
      ...this.state.invitations
        .filter((value) => value.status === "invited")
        .map((value) => value.expiresAt),
      ...this.session.data.memberships
        .filter((value) => value.status === "active")
        .map((value) => value.expiresAt),
    ]
      .map(Date.parse)
      .filter((value) => value > this.now());
    const next = Math.min(...times);
    const sessionExpires = Date.parse(this.session.meta.sessionExpiresAt);
    const scopeExpires = this.session.data.memberships.find(
      (value) => value.orgId === this.state.selectedOrgId && value.status === "active",
    )?.expiresAt;
    if (Number.isFinite(next))
      this.expiry = setTimeout(
        () => {
          if (
            this.now() >= sessionExpires ||
            (scopeExpires && this.now() >= Date.parse(scopeExpires))
          )
            this.identityChanged();
          void this.boot();
        },
        Math.min(Math.max(0, next - this.now() + 50), 2147483647),
      );
  }
}
