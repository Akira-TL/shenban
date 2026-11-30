import { openAvatarPicker, releaseAvatarSelection } from "../../avatars/index.ts";
import { ChildrenError, readChild, readOperation, uploadAvatar, writeChild } from "../api.ts";
import type { Child, PendingOperation } from "../contracts.ts";
import { childDraft, updateBody } from "../data/profile.ts";
import { storePending } from "../data/pending.ts";
import { busy, canEdit } from "../state.ts";
import type { Notice, Transaction } from "../state.ts";
import type { MutationHost } from "./host.ts";

export class ChildMutations {
  private controller: AbortController | null = null;
  private latestController: AbortController | null = null;

  constructor(private readonly host: MutationHost) {}

  disposeDrafts(): void {
    this.latestController?.abort();
    releaseAvatarSelection(this.host.state.editor?.avatar ?? null);
    this.host.state.editor = null;
    this.host.state.archive = null;
    this.host.state.modal = null;
  }

  suspend(): void {
    this.latestController?.abort();
  }

  loseIdentity(): void {
    this.controller?.abort();
    this.disposeDrafts();
    this.host.state.transaction = null;
    if (this.host.state.pending) this.host.state.writePhase = "unknown";
  }

  openEditor(child: Child): void {
    if (!canEdit(this.host.state)) return;
    this.disposeDrafts();
    this.host.state.editor = {
      original: child,
      draft: childDraft(child),
      avatarMode: "original",
      avatar: null,
      errors: [],
      notice: null,
      currentRevision: null,
      conflicted: false,
      latest: null,
    };
    this.host.state.modal = "edit";
    this.host.render("#ch-nickname");
  }

  openArchive(child: Child): void {
    if (!canEdit(this.host.state)) return;
    this.disposeDrafts();
    this.host.state.archive = {
      child,
      reason: "",
      reasonError: null,
      notice: null,
      conflicted: false,
      currentRevision: null,
      latest: null,
    };
    this.host.state.modal = "archive";
    this.host.render("#ch-archive-reason");
  }

  async pickAvatar(): Promise<void> {
    const state = this.host.state;
    const editor = state.editor;
    if (!editor || !canEdit(state)) return;
    const selection = await openAvatarPicker(editor.avatar, {
      allowPhoto:
        state.context?.photoStagingAllowed === true &&
        state.context.dataOrigin === editor.original.dataOrigin,
      notice:
        editor.original.dataOrigin === "synthetic"
          ? "当前为虚构资料测试，请勿选择真实儿童照片。照片只在保存时上传。"
          : "请仅选择有权用于当前儿童档案的照片，照片只在保存时上传。",
    });
    if (!selection) return;
    if (state.editor !== editor || !canEdit(state)) {
      releaseAvatarSelection(selection);
      return;
    }
    releaseAvatarSelection(editor.avatar);
    editor.avatar = selection;
    editor.avatarMode = "selected";
    editor.notice = { tone: "info", message: "新头像仅作预览，保存档案时才会提交。" };
    this.host.render('[data-action="pick-avatar"]');
  }

  defaultAvatar(): void {
    const state = this.host.state;
    if (!state.editor || !canEdit(state)) return;
    releaseAvatarSelection(state.editor.avatar);
    state.editor.avatar = null;
    state.editor.avatarMode = "default";
    state.editor.notice = { tone: "info", message: "默认头像已预览，保存后才生效。" };
    this.host.render('[data-action="default-avatar"]');
  }

  async readLatest(): Promise<void> {
    const state = this.host.state;
    const editor = state.editor;
    if (!editor || !state.online || busy(state) || state.pending) return;
    this.latestController?.abort();
    const controller = new AbortController();
    this.latestController = controller;
    editor.notice = { tone: "info", message: "正在读取最新档案，当前草稿保持不变。" };
    this.host.render("#ch-editor-notice");
    try {
      const reply = await readChild(editor.original.childId, controller.signal);
      if (controller.signal.aborted || state.editor !== editor || state.access !== "ready") return;
      editor.latest = reply.data;
      editor.currentRevision = reply.data.revision;
      state.serverTime = reply.meta.serverTime;
      editor.notice = {
        tone: "info",
        message: "最新版本已读到，请比较后再决定是否采用。草稿未改变。",
      };
    } catch (error: unknown) {
      if (controller.signal.aborted || state.editor !== editor || this.host.rejectAccess(error))
        return;
      editor.notice = this.failure(error);
    }
    this.host.render("#ch-editor-notice");
  }

  adoptLatest(): void {
    const state = this.host.state;
    const editor = state.editor;
    if (!editor?.latest || state.pending || !canEdit(state)) return;
    state.editor = {
      ...editor,
      original: editor.latest,
      latest: null,
      currentRevision: null,
      conflicted: false,
      notice: {
        tone: "info",
        message: `已采用版本${editor.latest.revision}作为保存依据，草稿保留。请核对全部字段后主动保存。`,
      },
    };
    this.host.render("#ch-editor-notice");
  }

  async readArchiveLatest(): Promise<void> {
    const state = this.host.state;
    const draft = state.archive;
    if (!draft || !state.online || busy(state) || state.pending) return;
    this.latestController?.abort();
    const controller = new AbortController();
    this.latestController = controller;
    try {
      const reply = await readChild(draft.child.childId, controller.signal);
      if (controller.signal.aborted || state.archive !== draft || state.access !== "ready") return;
      draft.latest = reply.data;
      draft.currentRevision = reply.data.revision;
      state.serverTime = reply.meta.serverTime;
      draft.notice = {
        tone: "info",
        message: "最新档案已读到。请核对对象和版本，再决定是否继续归档。原理由保留。",
      };
    } catch (error: unknown) {
      if (controller.signal.aborted || state.archive !== draft || this.host.rejectAccess(error))
        return;
      draft.notice = this.failure(error);
    }
    this.host.render("#ch-archive-notice");
  }

  adoptArchiveLatest(): void {
    const state = this.host.state;
    const draft = state.archive;
    if (!draft?.latest || !canEdit(state)) return;
    state.archive = {
      ...draft,
      child: draft.latest,
      conflicted: false,
      currentRevision: null,
      latest: null,
      notice: {
        tone: "info",
        message: "已采用最新版本，原归档理由保留。尚未提交，请主动确认归档。",
      },
    };
    this.host.render("#ch-archive-notice");
  }

  async save(): Promise<void> {
    const state = this.host.state;
    const editor = state.editor;
    if (!editor || !canEdit(state) || !state.context?.rules || editor.conflicted) return;
    const result = updateBody(editor, state.context.rules, state.serverTime);
    editor.errors = result.errors;
    editor.notice = null;
    if (!result.body) {
      this.host.render(`#ch-${result.errors[0]?.field ?? "nickname"}`);
      return;
    }
    if (
      Object.keys(result.body).length === 1 &&
      !(editor.avatarMode === "selected" && editor.avatar?.kind === "photo")
    ) {
      editor.notice = { tone: "info", message: "没有需要提交的修改，服务器档案保持原样。" };
      this.host.render("#ch-editor-notice");
      return;
    }
    const metadata: PendingOperation & { readonly action: "update" } = {
      operationId: crypto.randomUUID(),
      childId: editor.original.childId,
      action: "update",
    };
    state.transaction = {
      metadata,
      body: result.body,
      file:
        editor.avatarMode === "selected" && editor.avatar?.kind === "photo"
          ? editor.avatar.file
          : null,
      uploadKey: crypto.randomUUID(),
      assetId: null,
    };
    this.start(metadata);
    await this.send();
  }

  async archive(): Promise<void> {
    const state = this.host.state;
    const draft = state.archive;
    if (!draft || !canEdit(state) || draft.conflicted) return;
    const reason = draft.reason.normalize("NFC").trim();
    draft.reasonError = null;
    if (!reason) {
      draft.reasonError = "请先填写归档理由。";
      this.host.render("#ch-archive-reason");
      return;
    }
    const metadata: PendingOperation & { readonly action: "archive" } = {
      operationId: crypto.randomUUID(),
      childId: draft.child.childId,
      action: "archive",
    };
    state.transaction = { metadata, body: { reason, expectedRevision: draft.child.revision } };
    this.start(metadata);
    await this.send();
  }

  private start(metadata: PendingOperation): void {
    this.host.state.pending = metadata;
    this.host.state.pendingNotice = null;
    const actorId = this.host.state.session?.data.userId;
    this.host.state.storageAvailable = !!actorId && storePending(actorId, metadata);
  }

  async retry(): Promise<void> {
    const state = this.host.state;
    if (
      !state.pending ||
      !state.transaction ||
      busy(state) ||
      !state.online ||
      state.access !== "ready"
    )
      return;
    if (state.pending.operationId !== state.transaction.metadata.operationId) return;
    await this.send();
  }

  private current(transaction: Transaction, actor: string): boolean {
    const state = this.host.state;
    return (
      state.transaction === transaction &&
      state.pending?.operationId === transaction.metadata.operationId &&
      state.session?.data.userId === actor &&
      state.access === "ready"
    );
  }

  private async send(): Promise<void> {
    const state = this.host.state;
    const transaction = state.transaction;
    const session = state.session;
    if (!transaction || !session || !state.online || busy(state)) return;
    const actor = session.data.userId;
    const controller = new AbortController();
    this.controller = controller;
    state.writePhase = "sending";
    state.pendingNotice = null;
    this.host.render();
    try {
      let body = transaction.body;
      if (transaction.metadata.action === "update" && "file" in transaction && transaction.file) {
        if (!transaction.assetId) {
          const uploaded = await uploadAvatar(
            transaction.file,
            transaction.metadata.childId,
            transaction.uploadKey,
            session.meta.csrfToken,
            controller.signal,
          );
          if (!this.current(transaction, actor)) return;
          const expectedOrigin = state.editor?.original.dataOrigin;
          if (expectedOrigin && uploaded.data.dataOrigin !== expectedOrigin) {
            throw new ChildrenError("头像来源与当前儿童不一致，未继续更新档案。", 422);
          }
          transaction.assetId = uploaded.data.assetId;
        }
        body = { ...transaction.body, avatarAssetId: transaction.assetId };
      }
      const reply = await writeChild(
        transaction.metadata.childId,
        transaction.metadata.action,
        body,
        transaction.metadata.operationId,
        session.meta.csrfToken,
        controller.signal,
      );
      if (!this.current(transaction, actor)) return;
      await this.completed(reply.data, transaction.metadata.action);
    } catch (error: unknown) {
      if (!this.current(transaction, actor)) return;
      if (this.host.rejectAccess(error)) return;
      const failure = this.failure(error);
      if (
        !(error instanceof ChildrenError) ||
        error.status === 0 ||
        error.status >= 500 ||
        error.status === 408
      ) {
        state.writePhase = "unknown";
        state.pendingNotice = {
          ...failure,
          message: `${failure.message} 原操作结果尚未确认，请查询或重试原操作。`,
        };
      } else {
        this.clearPending();
        if (state.editor && transaction.metadata.action === "update") {
          state.editor.notice = failure;
          state.editor.errors = error.details?.fields ?? [];
          if (error.status === 409) {
            state.editor.conflicted = true;
            state.editor.currentRevision = error.details?.currentRevision ?? null;
            state.editor.latest = null;
          }
        } else if (state.archive) {
          state.archive.notice = failure;
          if (error.status === 409) {
            state.archive.conflicted = true;
            state.archive.currentRevision = error.details?.currentRevision ?? null;
            state.archive.latest = null;
          }
        }
        state.notice = failure;
      }
      this.host.render(
        state.modal === "edit"
          ? "#ch-editor-notice"
          : state.modal === "archive"
            ? "#ch-archive-notice"
            : undefined,
      );
    } finally {
      if (this.controller === controller) this.controller = null;
      if (state.writePhase === "sending") state.writePhase = state.pending ? "unknown" : "idle";
    }
  }

  async query(): Promise<void> {
    const state = this.host.state;
    const pending = state.pending;
    const session = state.session;
    if (!pending || !session || busy(state) || !state.online || state.access !== "ready") return;
    const controller = new AbortController();
    this.controller = controller;
    state.writePhase = "querying";
    state.pendingNotice = null;
    this.host.render();
    try {
      const reply = await readOperation(pending.operationId, controller.signal);
      if (
        state.pending !== pending ||
        state.session?.data.userId !== session.data.userId ||
        state.access !== "ready"
      )
        return;
      const operation = reply.data;
      if (
        operation.operationId !== pending.operationId ||
        operation.childId !== pending.childId ||
        operation.action !== pending.action
      ) {
        throw new ChildrenError("操作回执与原请求不一致，请保留原操作标识继续核对。");
      }
      await this.completed(operation.result, operation.action);
    } catch (error: unknown) {
      if (
        state.pending !== pending ||
        state.session?.data.userId !== session.data.userId ||
        state.access !== "ready"
      )
        return;
      if (this.host.rejectAccess(error)) return;
      state.writePhase = "unknown";
      state.pendingNotice =
        error instanceof ChildrenError && error.status === 404
          ? {
              tone: "info",
              message: state.transaction
                ? "服务器暂未查到原操作回执，不能据此判断已取消。原草稿和请求键仍保留，可明确重试原操作。"
                : "服务器暂未查到原操作回执，不能据此判断已取消。草稿只在原页面内存，请保留此操作标识继续查询。",
            }
          : this.failure(error);
      this.host.render();
    } finally {
      if (this.controller === controller) this.controller = null;
      if (state.writePhase === "querying") state.writePhase = state.pending ? "unknown" : "idle";
    }
  }

  private clearPending(): void {
    const state = this.host.state;
    state.pending = null;
    state.transaction = null;
    state.writePhase = "idle";
    state.pendingNotice = null;
    const actorId = state.session?.data.userId;
    state.storageAvailable = !!actorId && storePending(actorId, null);
  }

  private async completed(child: Child, action: "update" | "archive"): Promise<void> {
    this.clearPending();
    this.disposeDrafts();
    this.host.state.notice = {
      tone: "success",
      message:
        action === "archive"
          ? "本人的儿童关联已归档。儿童资料及其他监护人的关联未因此删除。"
          : "儿童档案已保存，正在重新读取最新资料。",
    };
    this.host.render("#ch-page-notice");
    await this.host.afterMutation(child, action);
  }

  private failure(error: unknown): Notice {
    return {
      tone: "error",
      message: error instanceof Error ? error.message : "请求未完成，请重试。",
      requestId: error instanceof ChildrenError ? error.details?.requestId : null,
    };
  }
}
