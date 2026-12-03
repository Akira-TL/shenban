import { AccountError, restoreSession } from "../../account/api.ts";
import { releaseAvatarSelection } from "../../avatars/index.ts";
import {
  createChild,
  OnboardingError,
  prepareConsent,
  readChild,
  readContext,
  readOperation,
  uploadAvatar,
} from "../api.ts";
import type { ApiResponse, ChildProfile, OperationStatus } from "../contracts.ts";
import { emptyDraft } from "../profile.ts";
import { contextReady, networkReady } from "../state.ts";
import type { OnboardingState, PendingOperation } from "../state.ts";

const storageKey = "shenban.onboarding.operationId";

export function storedOperation(): string | null {
  try {
    const value = sessionStorage.getItem(storageKey);
    return value &&
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value)
      ? value
      : null;
  } catch {
    return null;
  }
}

export function rememberOperation(operationId: string | null): void {
  try {
    if (operationId) sessionStorage.setItem(storageKey, operationId);
    else sessionStorage.removeItem(storageKey);
  } catch {
    return;
  }
}

function uncertain(error: unknown): boolean {
  return error instanceof OnboardingError && (error.status === 0 || error.status >= 500);
}

export class OnboardingFlow {
  private generation = 0;
  private expiryTimer: number | undefined;
  private retryTimer: number | undefined;
  private ownerUserId: string | null = null;

  constructor(
    private readonly state: OnboardingState,
    private readonly changed: (focus?: string) => void,
  ) {}

  private current(generation: number): boolean {
    return generation === this.generation;
  }

  private sessionValid(): void {
    if (!this.state.session || Date.parse(this.state.session.meta.sessionExpiresAt) <= Date.now()) {
      throw new AccountError("会话已失效，请由监护人重新登录。", 401);
    }
  }

  private armExpiry(): void {
    window.clearTimeout(this.expiryTimer);
    const expiry = this.state.session?.meta.sessionExpiresAt;
    if (!expiry) return;
    const remaining = Date.parse(expiry) - Date.now();
    this.expiryTimer = window.setTimeout(
      () => {
        if (remaining > 2147483000) {
          this.armExpiry();
          return;
        }
        this.generation += 1;
        this.state.busy = null;
        this.failure(new AccountError("会话已过期，请重新登录后查询原操作。", 401));
        this.changed("#onboarding-notice");
      },
      Math.min(Math.max(remaining, 0), 2147483000),
    );
  }

  private async identity(generation: number): Promise<boolean> {
    const previous = this.ownerUserId;
    const session = await restoreSession(AbortSignal.timeout(15000));
    if (!this.current(generation)) return false;
    this.state.session = session;
    this.ownerUserId = session.data.userId;
    this.state.serverTime = session.meta.serverTime;
    this.armExpiry();
    if (previous && previous !== session.data.userId) {
      releaseAvatarSelection(this.state.avatar);
      this.state.avatar = null;
      this.state.draft = emptyDraft();
      this.state.savedDraft = emptyDraft();
      this.state.child = null;
      this.state.context = null;
      this.state.access = "error";
      this.state.service = false;
      this.state.modelImprovement = false;
      this.state.verificationRef = "";
      if (this.state.operation) {
        this.state.operation = {
          ...this.state.operation,
          payload: null,
          prepared: null,
          status: "unknown",
          childId: null,
          avatarFile: null,
          avatarAssetId: null,
        };
      }
      throw new OnboardingError("账号已变化，旧资料已清除。请切回提交账号查询原操作。", 403);
    }
    if (!session.data.roles.includes("guardian")) {
      this.state.context = null;
      this.state.child = null;
      this.state.access = "error";
      throw new OnboardingError("当前账号没有监护人身份，请使用有权的监护人账号。", 403);
    }
    this.sessionValid();
    return true;
  }

  private failure(error: unknown): void {
    const known = error instanceof OnboardingError || error instanceof AccountError ? error : null;
    this.state.notice = {
      message: known?.message ?? "这次操作未完成，草稿已保留，请重新读取状态。",
      requestId: known?.requestId,
      retryAt: known?.retryAt,
    };
    this.state.errors = error instanceof OnboardingError ? error.fields : [];
    if (
      this.state.errors.some((item) =>
        /^(profile\.)?(nickname|ageYears|birthDate|gender)$/.test(item.field),
      )
    ) {
      this.state.step = 3;
      if (this.state.errors.some((item) => /^(profile\.)?birthDate$/.test(item.field))) {
        this.state.draft.ageMode = "birthDate";
      } else if (this.state.errors.some((item) => /^(profile\.)?ageYears$/.test(item.field))) {
        this.state.draft.ageMode = "ageYears";
      }
    }
    if (known?.status === 401) {
      this.state.access = "signedOut";
      this.state.session = null;
      this.state.context = null;
      this.state.child = null;
      this.state.modal = null;
      if (this.state.step === 5) this.state.step = 4;
    }
    if (known?.retryAt) {
      window.clearTimeout(this.retryTimer);
      this.retryTimer = window.setTimeout(
        () => this.changed(),
        Math.max(0, known.retryAt - Date.now()),
      );
    }
  }

  private resultFocus(): string {
    const field = this.state.errors[0]?.field.replace(/^profile\./, "");
    const fields = [
      "nickname",
      "ageYears",
      "birthDate",
      "gender",
      "service",
      "modelImprovement",
      "verificationRef",
    ];
    return field && fields.includes(field)
      ? `#${field}`
      : this.state.notice
        ? "#onboarding-notice"
        : "#step-title";
  }

  async load(): Promise<void> {
    if (this.state.busy || !networkReady(this.state)) return;
    const generation = ++this.generation;
    this.state.busy = "loading";
    this.state.access = "loading";
    this.state.notice = null;
    this.changed();
    try {
      if (!(await this.identity(generation))) return;
      const context = await readContext();
      if (!this.current(generation)) return;
      this.sessionValid();
      if (this.state.context?.policyVersion !== context.data.policyVersion) {
        this.state.service = false;
        this.state.modelImprovement = false;
      }
      this.state.context = context.data;
      this.state.serverTime = context.meta.serverTime;
      this.state.access = "ready";
      if (this.state.operation) {
        this.state.step = 4;
        this.state.busy = "checking";
        this.changed();
        await this.confirmOperation(generation);
      }
    } catch (error) {
      if (!this.current(generation)) return;
      if (this.state.access === "loading") this.state.access = "error";
      this.failure(error);
    } finally {
      if (this.current(generation)) {
        this.state.busy = null;
        this.changed(this.resultFocus());
      }
    }
  }

  private async confirmOperation(generation: number): Promise<void> {
    const operation = this.state.operation;
    if (!operation) return;
    let result: ApiResponse<OperationStatus>;
    try {
      result = await readOperation(operation.operationId);
    } catch (error) {
      if (
        this.current(generation) &&
        error instanceof OnboardingError &&
        error.status === 404 &&
        operation.payload &&
        !operation.createDispatched
      )
        operation.status = "draft";
      throw error;
    }
    if (!this.current(generation)) return;
    this.sessionValid();
    if (result.data.operationId !== operation.operationId) {
      throw new OnboardingError("操作标识与响应不一致，不能确认建档结果。");
    }
    operation.status = result.data.status;
    if (operation.status === "expired") {
      operation.createDispatched = false;
      rememberOperation(null);
      this.state.notice = { message: "原操作已由服务确认过期。草稿已保留，可核对后重新提交。" };
      return;
    }
    if (operation.status !== "completed" || !result.data.childId) {
      this.state.notice = {
        message: operation.payload
          ? "原操作仍处于准备状态，尚未确认创建成功。可查询状态或使用原提交继续。"
          : "原操作仍处于准备状态。未保存的草稿无法恢复，请等待完成或过期后再处理。",
      };
      return;
    }
    if (operation.childId && operation.childId !== result.data.childId) {
      throw new OnboardingError("操作关联的儿童与建档响应不一致，暂不能展示完成。");
    }
    operation.childId = result.data.childId;
    const child = await readChild(result.data.childId);
    if (!this.current(generation)) return;
    this.sessionValid();
    if (child.data.childId !== operation.childId || child.data.status !== "active") {
      throw new OnboardingError("未读到本次操作对应的有效儿童档案，请重新查询。", 409);
    }
    this.state.child = child.data;
    this.state.step = 5;
    this.state.draft = emptyDraft();
    this.state.savedDraft = emptyDraft();
    this.state.service = false;
    this.state.modelImprovement = false;
    this.state.verificationRef = "";
    releaseAvatarSelection(this.state.avatar);
    this.state.avatar = null;
    operation.avatarFile = null;
    this.state.errors = [];
    this.state.notice = null;
    operation.createDispatched = false;
  }

  async check(): Promise<void> {
    if (this.state.busy || !this.state.operation || !networkReady(this.state)) return;
    const generation = ++this.generation;
    this.state.busy = "checking";
    this.state.notice = null;
    this.changed();
    try {
      if (await this.identity(generation)) await this.confirmOperation(generation);
    } catch (error) {
      if (this.current(generation)) this.failure(error);
    } finally {
      if (this.current(generation)) {
        this.state.busy = null;
        this.changed(this.resultFocus());
      }
    }
  }

  async submit(profile: ChildProfile, resume = false): Promise<void> {
    if (this.state.busy || !contextReady(this.state) || !networkReady(this.state)) return;
    const policyVersion = this.state.context?.policyVersion;
    const original = resume ? this.state.operation?.payload : null;
    if (
      !policyVersion ||
      !(original?.service ?? this.state.service) ||
      !(original?.verificationRef ?? this.state.verificationRef).trim()
    )
      return;
    if (!this.state.operation || this.state.operation.status === "expired") {
      const operationId = crypto.randomUUID();
      this.state.operation = {
        operationId,
        prepared: null,
        status: "draft",
        createDispatched: false,
        childId: null,
        avatarFile: this.state.avatar?.kind === "photo" ? this.state.avatar.file : null,
        avatarAssetId: profile.avatarAssetId ?? null,
        payload: {
          operationId,
          profile,
          verificationRef: this.state.verificationRef.trim(),
          policyVersion,
          service: this.state.service,
          modelImprovement: this.state.modelImprovement,
        },
      };
    }
    const operation = this.state.operation;
    if (!operation.payload || operation.status === "completed" || operation.status === "unknown")
      return;
    if (operation.createDispatched && !resume) return;
    rememberOperation(operation.operationId);
    const generation = ++this.generation;
    this.state.notice = null;
    this.state.errors = [];
    this.state.busy = resume ? "checking" : "preparing";
    this.changed();
    let writing = false;
    try {
      if (!(await this.identity(generation))) return;
      if (resume) {
        await this.confirmOperation(generation);
        if (!this.current(generation) || operation.status !== "prepared") return;
      }
      const csrfToken = this.state.session?.meta.csrfToken;
      if (!csrfToken) throw new AccountError("会话验证信息缺失，请重新登录。", 401);
      if (!operation.prepared) {
        operation.status = "unknown";
        writing = true;
        const prepared = await prepareConsent(operation.payload, csrfToken);
        if (!this.current(generation)) return;
        this.sessionValid();
        if (prepared.data.operationId !== operation.operationId) {
          throw new OnboardingError("准备响应的操作标识不一致，请查询原操作。");
        }
        operation.prepared = prepared.data;
        operation.status = "prepared";
        writing = false;
      }
      if (operation.avatarFile && !operation.avatarAssetId) {
        if (this.state.context?.photoStagingAllowed !== true) {
          throw new OnboardingError("当前协议尚未允许提交前暂存照片，可返回选择虚拟头像。", 403);
        }
        this.state.busy = "uploadingAvatar";
        this.changed();
        writing = true;
        const uploaded = await uploadAvatar(
          operation.avatarFile,
          operation.prepared,
          operation.operationId,
          csrfToken,
        );
        if (!this.current(generation)) return;
        this.sessionValid();
        if (uploaded.data.dataOrigin !== this.state.context?.dataOrigin) {
          throw new OnboardingError("头像资源与当前资料来源不一致，不能继续创建。", 409);
        }
        operation.avatarAssetId = uploaded.data.assetId;
        writing = false;
      }
      this.state.busy = "creating";
      this.state.notice = null;
      this.changed();
      this.sessionValid();
      operation.createDispatched = true;
      operation.status = "unknown";
      writing = true;
      const created = await createChild(
        operation.payload,
        operation.prepared,
        csrfToken,
        operation.avatarAssetId ?? undefined,
      );
      if (!this.current(generation)) return;
      writing = false;
      operation.childId = created.data.childId;
      this.state.busy = "checking";
      this.changed();
      await this.confirmOperation(generation);
    } catch (error) {
      if (!this.current(generation)) return;
      if (writing && !uncertain(error)) {
        operation.createDispatched = false;
        operation.status = operation.prepared ? "prepared" : "draft";
      }
      this.failure(error);
      if (uncertain(error)) {
        this.state.busy = "checking";
        this.changed();
        try {
          await this.confirmOperation(generation);
        } catch (queryError) {
          if (this.current(generation)) this.failure(queryError);
        }
      }
    } finally {
      if (this.current(generation)) {
        this.state.busy = null;
        this.changed(this.resultFocus());
      }
    }
  }

  dispose(): void {
    this.generation += 1;
    window.clearTimeout(this.expiryTimer);
    window.clearTimeout(this.retryTimer);
  }
}

export function recoveredOperation(operationId: string): PendingOperation {
  return {
    operationId,
    payload: null,
    prepared: null,
    status: "unknown",
    createDispatched: true,
    childId: null,
    avatarFile: null,
    avatarAssetId: null,
  };
}
