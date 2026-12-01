import { AccountError, restoreSession } from "../../account/api.ts";
import type { IdentityResponse } from "../../account/contracts.ts";
import { isUuid } from "../../children/contracts.ts";
import { stopPageMedia } from "../../children/flow/media.ts";
import type { Consent } from "../../consents/contracts.ts";
import type { FamilyPageState } from "../view/contracts.ts";
import { collection, failureMessage, failureStatus, initialState, accessFailure } from "./state.ts";
import { readFamilySlice, verifyFamilyIdentity } from "./readers.ts";
import type { FamilyScope } from "./state.ts";
import type { ManagementFacts } from "./readers.ts";
import { childrenPage, consentsPage, grantsPage } from "./paging.ts";
import { FamilyClock } from "./clock.ts";
import { familySliceState } from "./slice.ts";
import { collectionFailure, refreshFamily } from "./refresh.ts";
import { avatarsForChildren, viewSession } from "./state.ts";

export class FamilyWorkspace {
  private value = initialState();
  session: IdentityResponse | null = null;
  management: ManagementFacts | null = null;
  currentConsents: readonly Consent[] = [];
  selectedId: string | null;
  private request: AbortController | null = null;
  private childRequest: AbortController | null = null;
  private epoch = 0;
  private childEpoch = 0;
  private childrenGeneration = 0;
  private grantGeneration = 0;
  private consentGeneration = 0;
  private childrenCursor: string | null = null;
  private grantCursor: string | null = null;
  private consentCursor: string | null = null;
  private readonly clock = new FamilyClock(() => void this.boot());

  constructor(
    readonly changed: () => void,
    readonly invalidated: () => void,
    selectedId: string | null,
    readonly selected: (childId: string | null) => void = () => {},
  ) {
    this.selectedId = selectedId;
  }

  get state(): FamilyPageState {
    return this.value;
  }
  get timezone(): string {
    if (!this.management) throw new Error("家庭时区尚未从服务端核对。");
    return this.management.timezone;
  }
  scope(): FamilyScope | null {
    if (
      !this.value.canManage ||
      !this.management ||
      !this.selectedId ||
      !this.session ||
      this.childRequest?.signal.aborted ||
      document.hidden
    )
      return null;
    return {
      userId: this.session.data.userId,
      sessionId: this.session.meta.sessionId,
      childId: this.selectedId,
      generation: this.childEpoch,
      relationshipId: this.management.relationshipId,
      relationshipRevision: this.management.relationshipRevision,
    };
  }
  matches(scope: FamilyScope): boolean {
    const current = this.scope();
    return (
      current !== null &&
      current.userId === scope.userId &&
      current.sessionId === scope.sessionId &&
      current.childId === scope.childId &&
      current.generation === scope.generation &&
      current.relationshipId === scope.relationshipId &&
      current.relationshipRevision === scope.relationshipRevision
    );
  }
  now(): number {
    return this.clock.now();
  }

  patch(update: Partial<FamilyPageState>): void {
    this.value = { ...this.value, ...update };
    this.changed();
  }

  observe(value: string): void {
    this.clock.observe(value);
  }

  suspend(phase: FamilyPageState["phase"] = "stale"): void {
    this.epoch++;
    this.childEpoch++;
    this.childrenGeneration++;
    this.grantGeneration++;
    this.consentGeneration++;
    this.request?.abort();
    this.childRequest?.abort();
    this.clock.cancel();
    this.invalidated();
    stopPageMedia();
    this.session = null;
    this.management = null;
    this.currentConsents = [];
    this.childrenCursor = null;
    this.grantCursor = null;
    this.consentCursor = null;
    this.value = { ...initialState(), phase, children: collection("stale") };
    this.changed();
  }

  reject(error: unknown): void {
    const status = failureStatus(error);
    this.suspend(
      status === 401 ? "signed-out" : [403, 404].includes(status) ? "forbidden" : "error",
    );
    this.patch({ notice: { tone: "error", message: failureMessage(error) } });
  }

  private current(epoch: number, controller: AbortController): boolean {
    return epoch === this.epoch && !controller.signal.aborted && !document.hidden;
  }

  async boot(): Promise<void> {
    this.suspend("loading");
    if (document.hidden || !navigator.onLine) {
      this.patch({
        phase: "stale",
        notice: { tone: "error", message: "当前无法连接，请恢复网络后重新读取。" },
      });
      return;
    }
    const epoch = this.epoch;
    const controller = new AbortController();
    this.request = controller;
    try {
      const session = await restoreSession(
        AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]),
      );
      if (!this.current(epoch, controller)) return;
      if (!session.data.roles.includes("guardian") || session.data.status !== "active")
        throw new AccountError("当前账号没有有效的监护管理身份。", 403);
      this.session = session;
      this.observe(session.meta.serverTime);
      this.patch({ phase: "ready", session: viewSession(session) });
      await this.loadChildren(false);
      if (!this.current(epoch, controller)) return;
      if (this.selectedId) await this.selectChild(this.selectedId);
      else this.armExpiry();
    } catch (error: unknown) {
      if (this.current(epoch, controller)) this.reject(error);
    }
  }

  async revalidate(): Promise<boolean> {
    const previous = this.session;
    const childId = this.selectedId;
    const facts = this.management;
    const controller = this.childRequest;
    if (
      !previous ||
      !childId ||
      !facts ||
      !this.value.canManage ||
      !controller ||
      controller.signal.aborted
    )
      return false;
    try {
      const current = await verifyFamilyIdentity(previous, childId, facts, controller.signal);
      if (
        this.childRequest !== controller ||
        this.selectedId !== childId ||
        controller.signal.aborted ||
        document.hidden
      )
        return false;
      this.session = current;
      this.observe(current.meta.serverTime);
      return true;
    } catch (error: unknown) {
      if (!controller.signal.aborted) this.reject(error);
      return false;
    }
  }

  async loadChildren(append = false): Promise<void> {
    const controller = this.request;
    const session = this.session;
    if (
      !controller ||
      !session ||
      (append && (!this.childrenCursor || this.value.children.loadingMore))
    )
      return;
    const epoch = this.epoch;
    const generation = ++this.childrenGeneration;
    const previous = this.value.children;
    this.patch({
      children: {
        ...previous,
        phase: append ? previous.phase : "loading",
        loadingMore: append,
        error: null,
      },
    });
    try {
      const page = await childrenPage(
        session,
        previous,
        append ? this.childrenCursor : null,
        controller.signal,
      );
      if (!this.current(epoch, controller) || generation !== this.childrenGeneration) return;
      this.childrenCursor = page.cursor;
      this.observe(page.serverTime);
      const selected = this.value.selectedChild;
      this.patch({
        children: page.collection,
        avatars: avatarsForChildren(
          selected ? [...page.collection.items, selected] : page.collection.items,
        ),
      });
    } catch (error: unknown) {
      if (!this.current(epoch, controller) || generation !== this.childrenGeneration) return;
      if (accessFailure(error)) this.reject(error);
      else
        this.patch({
          children: {
            ...previous,
            phase: previous.items.length ? "ready" : "error",
            loadingMore: false,
            error: failureMessage(error),
          },
        });
    }
  }

  async selectChild(childId: string, publish = false): Promise<void> {
    if (!isUuid(childId) || !this.session) return;
    this.childRequest?.abort();
    this.invalidated();
    stopPageMedia();
    const controller = new AbortController();
    this.childRequest = controller;
    const epoch = ++this.childEpoch;
    this.grantGeneration++;
    this.consentGeneration++;
    const session = this.session;
    this.selectedId = childId;
    const url = new URL(location.href);
    url.searchParams.set("childId", childId);
    history.replaceState(null, "", url.pathname + url.search);
    this.management = null;
    this.currentConsents = [];
    this.grantCursor = null;
    this.consentCursor = null;
    this.patch({
      selectedChild: null,
      family: initialState().family,
      canManage: false,
      grants: collection(),
      consents: collection(),
      notice: null,
      newGrantEntry: initialState().newGrantEntry,
      busy: false,
    });
    if (publish) this.selected(childId);
    try {
      const slice = await readFamilySlice(session, childId, controller.signal);
      if (epoch !== this.childEpoch || controller.signal.aborted || document.hidden) return;
      const checked = await verifyFamilyIdentity(
        session,
        childId,
        slice.management,
        controller.signal,
      );
      if (epoch !== this.childEpoch || controller.signal.aborted || document.hidden) return;
      if (
        checked.data.userId !== session.data.userId ||
        checked.meta.sessionId !== session.meta.sessionId ||
        checked.data.identityProvider !== session.data.identityProvider ||
        checked.data.identitySubject !== session.data.identitySubject
      )
        throw new AccountError("读取期间账号或会话已变化，请重新读取。", 403);
      this.session = checked;
      this.management = slice.management;
      this.currentConsents = slice.currentConsents;
      for (const time of [...slice.serverTimes, checked.meta.serverTime]) this.observe(time);
      this.grantCursor = slice.grantPage?.meta.nextCursor ?? null;
      this.consentCursor = slice.consentPage?.meta.nextCursor ?? null;
      this.patch(familySliceState(slice, checked, this.value.children.items, this.now()));
      this.armExpiry();
    } catch (error: unknown) {
      if (epoch === this.childEpoch && !controller.signal.aborted) this.reject(error);
    }
  }

  activeConsent(consent: Consent): boolean {
    return (
      consent.revokedAt === null &&
      Date.parse(consent.grantedAt) <= this.now() &&
      (consent.expiresAt === null || Date.parse(consent.expiresAt) > this.now())
    );
  }

  private armExpiry(): void {
    if (!this.session) return;
    this.clock.arm([
      this.session.meta.sessionExpiresAt,
      ...this.currentConsents.map((item) => item.expiresAt),
      ...this.value.grants.items.map((grant) => grant.authorization?.expiresAt ?? grant.expiresAt),
    ]);
  }

  async refreshGrants(append = false): Promise<void> {
    const { session, selectedId: childId, childRequest: controller } = this;
    if (
      !session ||
      !childId ||
      !controller ||
      (append && (!this.grantCursor || this.value.grants.loadingMore))
    )
      return;
    const previous = this.value.grants;
    const epoch = this.childEpoch;
    const generation = ++this.grantGeneration;
    this.patch({
      grants: {
        ...previous,
        phase: append ? previous.phase : "loading",
        loadingMore: append,
        error: null,
      },
    });
    try {
      const page = await grantsPage(
        childId,
        session.data.userId,
        previous,
        append ? this.grantCursor : null,
        controller.signal,
      );
      if (
        epoch !== this.childEpoch ||
        generation !== this.grantGeneration ||
        controller.signal.aborted ||
        document.hidden
      )
        return;
      this.grantCursor = page.cursor;
      this.observe(page.serverTime);
      this.patch({ grants: page.collection });
      this.armExpiry();
    } catch (error: unknown) {
      if (
        epoch !== this.childEpoch ||
        generation !== this.grantGeneration ||
        controller.signal.aborted
      )
        return;
      if (await collectionFailure(this, error)) return;
      if (
        epoch === this.childEpoch &&
        generation === this.grantGeneration &&
        !controller.signal.aborted
      )
        this.patch({
          grants: {
            ...previous,
            phase: previous.items.length ? "ready" : "error",
            loadingMore: false,
            error: failureMessage(error),
          },
        });
    }
  }

  async refreshConsents(append = false): Promise<void> {
    if (!append) {
      const scope = this.scope();
      const controller = this.childRequest;
      if (!scope || !controller) return;
      const generation = ++this.consentGeneration;
      this.grantGeneration++;
      const slice = await refreshFamily(
        this,
        scope,
        () => generation === this.consentGeneration,
        controller.signal,
      );
      if (slice && this.matches(scope) && generation === this.consentGeneration) {
        this.grantCursor = slice.grantPage?.meta.nextCursor ?? null;
        this.consentCursor = slice.consentPage?.meta.nextCursor ?? null;
        this.armExpiry();
      }
      return;
    }
    const controller = this.childRequest;
    const childId = this.selectedId;
    const cursor = this.consentCursor;
    const previous = this.value.consents;
    if (!controller || !childId || !cursor || !this.session || previous.loadingMore) return;
    const epoch = this.childEpoch;
    const generation = ++this.consentGeneration;
    this.patch({ consents: { ...previous, loadingMore: true, error: null } });
    try {
      const page = await consentsPage(
        childId,
        this.session.data.userId,
        previous,
        cursor,
        controller.signal,
      );
      if (
        epoch !== this.childEpoch ||
        generation !== this.consentGeneration ||
        controller.signal.aborted ||
        document.hidden
      )
        return;
      this.consentCursor = page.cursor;
      this.observe(page.serverTime);
      this.patch({ consents: page.collection });
    } catch (error: unknown) {
      if (
        epoch !== this.childEpoch ||
        generation !== this.consentGeneration ||
        controller.signal.aborted
      )
        return;
      if (await collectionFailure(this, error)) return;
      if (
        epoch === this.childEpoch &&
        generation === this.consentGeneration &&
        !controller.signal.aborted
      )
        this.patch({ consents: { ...previous, loadingMore: false, error: failureMessage(error) } });
    }
  }
}
