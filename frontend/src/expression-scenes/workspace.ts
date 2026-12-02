import { AccountError, restoreSession } from "../account/api.ts";
import { beginDraft, type Draft } from "../state.ts";
import {
  SceneError,
  readBasicPhrases,
  readScenes,
  startPhraseSession,
  writeScene,
  type PhraseSubmission,
} from "./client.ts";
import { sceneContent, type Scene, type SceneChange, type SceneScope } from "./contracts.ts";

type Panel = "closed" | "choose" | "edit" | "delete";
interface Pending {
  readonly key: string;
  readonly change: SceneChange;
  confirmed: boolean;
  resultId: string | null;
}
function message(error: unknown): string {
  return error instanceof Error ? error.message : "场景暂时不可用，请重新读取。";
}

export class SceneWorkspace {
  scope: SceneScope | null = null;
  scenes: readonly Scene[] = [];
  basic: readonly string[] = [];
  activeId = "";
  candidate = "";
  panel: Panel = "closed";
  base: Scene | null = null;
  name = "";
  lines = "";
  notice = "";
  busy = false;
  conflict = false;
  pending: Pending | null = null;
  private request: AbortController | null = null;
  private owner = "";
  private phraseSubmission: PhraseSubmission | null = null;

  constructor(
    private readonly live: () => SceneScope | null,
    private readonly changed: () => void,
  ) {}

  get active(): Scene | undefined {
    return this.scenes.find((scene) => scene.sceneId === this.activeId);
  }
  get chosen(): Scene | undefined {
    return this.scenes.find((scene) => scene.sceneId === this.candidate);
  }
  get canManage(): boolean {
    return !!this.scope?.childId && this.scenes.length > 0 && !!this.owner;
  }
  get available(): boolean {
    return this.scope !== null && this.scope.childId === this.live()?.childId;
  }

  private reset(): void {
    this.request?.abort();
    this.request = null;
    this.scope = null;
    this.scenes = [];
    this.basic = [];
    this.activeId = this.candidate = this.owner = this.notice = "";
    this.busy = false;
    this.phraseSubmission = null;
    this.dismiss();
  }

  async bind(): Promise<void> {
    const scope = this.live();
    if (this.scope?.childId === scope?.childId) return;
    this.reset();
    this.scope = scope;
    this.changed();
    if (scope) await this.refresh();
  }

  private begin(): AbortController {
    this.request?.abort();
    const request = new AbortController();
    this.request = request;
    this.busy = true;
    this.notice = "";
    this.changed();
    return request;
  }

  private current(request: AbortController): boolean {
    return this.request === request && !request.signal.aborted && this.available;
  }

  private end(request: AbortController): void {
    if (this.request !== request) return;
    this.request = null;
    this.busy = false;
    this.changed();
  }

  private async identity(request: AbortController) {
    const session = await restoreSession(
      AbortSignal.any([request.signal, AbortSignal.timeout(15000)]),
    );
    if (!this.current(request)) throw new SceneError("儿童上下文已变化。");
    const owner = JSON.stringify([
      session.data.userId,
      session.data.identityProvider,
      session.data.identitySubject,
      session.meta.sessionId,
    ]);
    if (this.owner && this.owner !== owner)
      throw new SceneError("当前账号或会话已变化，请重新读取场景。", 401);
    this.owner = owner;
    return session;
  }

  private async read(scope: SceneScope, request: AbortController): Promise<void> {
    if (scope.childId) await this.identity(request);
    const scenes = await readScenes(scope, request.signal);
    if (!this.current(request)) return;
    if (scope.childId) await this.identity(request);
    if (!this.current(request)) return;
    this.scenes = scenes;
    if (!this.active)
      this.activeId =
        scenes.find((item) => item.name === "日常交流" && item.source === "system")?.sceneId ??
        scenes.find((item) => item.source === "system")?.sceneId ??
        "";
    if (!this.chosen) this.candidate = this.activeId;
  }

  private fail(error: unknown): void {
    if (
      (error instanceof AccountError || error instanceof SceneError) &&
      [401, 403, 404].includes(error.status)
    ) {
      this.scenes = [];
      this.basic = [];
      this.activeId = this.candidate = this.owner = "";
      this.phraseSubmission = null;
      this.dismiss();
    }
    this.notice = message(error);
  }

  async refresh(): Promise<void> {
    const scope = this.scope;
    if (!scope || !this.available || this.busy) return;
    const request = this.begin();
    try {
      await this.read(scope, request);
      if (!this.current(request)) return;
      if (this.pending?.confirmed) this.afterSave();
      if (scope.childId === null) {
        const basic = await readBasicPhrases(request.signal);
        if (this.current(request)) this.basic = basic;
      }
    } catch (error) {
      if (this.current(request)) this.fail(error);
    } finally {
      this.end(request);
    }
  }

  open(): void {
    if (!this.available || !this.scenes.length || this.busy) return;
    this.panel = this.pending
      ? this.pending.change.kind === "delete"
        ? "delete"
        : "edit"
      : "choose";
    this.candidate = this.activeId;
    this.notice = "";
    this.changed();
  }

  select(id: string): void {
    if (
      this.panel !== "choose" ||
      this.busy ||
      !this.available ||
      !this.scenes.some((item) => item.sceneId === id)
    )
      return;
    this.candidate = id;
    this.changed();
  }

  use(): void {
    if (!this.available || this.busy || this.panel !== "choose" || !this.chosen) return;
    this.activeId = this.candidate;
    this.dismiss();
    this.changed();
  }

  private dismiss(): void {
    this.panel = "closed";
    this.base = null;
    this.pending = null;
    this.conflict = false;
    this.name = this.lines = "";
  }

  cancel(): void {
    if (this.panel === "closed") return;
    if (this.busy) {
      this.request?.abort();
      this.request = null;
      this.busy = false;
    }
    if (this.pending) {
      this.panel = "closed";
      this.notice = "已返回对话。重新打开场景管理可以核对原提交。";
      this.changed();
      return;
    }
    if (this.panel === "choose") this.dismiss();
    else {
      this.base = null;
      this.name = this.lines = "";
      this.conflict = false;
      this.panel = "choose";
    }
    this.notice = "";
    this.changed();
  }

  edit(kind: "create" | "update" | "delete"): void {
    if (!this.available || !this.canManage || this.busy || this.panel !== "choose") return;
    const base = kind === "create" ? null : this.chosen;
    if (kind !== "create" && (!base || base.source !== "custom")) return;
    this.base = base ?? null;
    this.name = base?.name ?? "";
    this.lines = base?.phrases.join("\n") ?? "";
    this.panel = kind === "delete" ? "delete" : "edit";
    this.conflict = false;
    this.notice = "";
    this.changed();
  }

  input(name: string, lines: string): void {
    if (this.panel === "edit" && !this.busy && !this.pending) {
      this.name = name;
      this.lines = lines;
    }
  }

  async reviewConflict(): Promise<void> {
    if (!this.available || !this.conflict || this.busy || !this.base || !this.scope) return;
    const request = this.begin();
    try {
      await this.read(this.scope, request);
      if (!this.current(request)) return;
      const latest = this.scenes.find((item) => item.sceneId === this.base?.sceneId);
      if (!latest) {
        this.notice = "这个场景已删除，请取消编辑。";
        return;
      }
      this.base = latest;
      this.conflict = false;
      this.notice = "已读取最新版本。请对照原内容和你的草稿，再决定是否提交。";
    } catch (error) {
      if (this.current(request)) this.fail(error);
    } finally {
      this.end(request);
    }
  }

  private change(): SceneChange {
    if (this.panel === "delete" && this.base) return { kind: "delete", base: this.base };
    const content = sceneContent(this.name, this.lines, this.scenes, this.base?.sceneId);
    return this.base ? { kind: "update", base: this.base, content } : { kind: "create", content };
  }

  private afterSave(): void {
    const pending = this.pending;
    const change = pending?.change;
    const target = pending?.resultId;
    const current = this.scenes.find((scene) => scene.sceneId === target);
    const opened = this.panel !== "closed";
    this.dismiss();
    this.panel = opened ? "choose" : "closed";
    this.candidate = current?.sceneId ?? this.activeId;
    if (change?.kind === "delete") {
      this.notice = this.scenes.some((scene) => scene.sceneId === change.base.sceneId)
        ? "已收到删除回执，当前清单仍有该场景，请再次核对。"
        : "场景已删除。";
    } else if (!current) this.notice = "已收到保存回执，当前清单已无该场景。";
    else if (change?.kind === "update" && current.revision !== change.base.revision + 1)
      this.notice = "场景保存后又有修改，当前显示最新版本。";
    else this.notice = "已保存。选择“使用此场景”可以回到对话。";
  }

  async save(): Promise<void> {
    const scope = this.scope;
    if (
      !scope?.childId ||
      !this.available ||
      !this.canManage ||
      this.busy ||
      this.conflict ||
      (this.panel !== "edit" && this.panel !== "delete")
    )
      return;
    if (this.pending?.confirmed) {
      await this.refresh();
      return;
    }
    let pending: Pending;
    try {
      pending = this.pending ?? {
        key: crypto.randomUUID(),
        change: this.change(),
        confirmed: false,
        resultId: null,
      };
    } catch (error) {
      this.notice = message(error);
      this.changed();
      return;
    }
    const request = this.begin();
    let sent = false;
    const retry = this.pending !== null;
    try {
      const session = await this.identity(request);
      if (!this.current(request)) return;
      this.pending = pending;
      sent = true;
      const result = await writeScene(
        scope.childId,
        pending.change,
        pending.key,
        { userId: session.data.userId, csrfToken: session.meta.csrfToken },
        request.signal,
      );
      if (!this.current(request)) return;
      pending.confirmed = true;
      pending.resultId = result?.sceneId ?? null;
      await this.read(scope, request);
      if (this.current(request)) this.afterSave();
    } catch (error) {
      if (!this.current(request)) return;
      if (
        sent &&
        !pending.confirmed &&
        error instanceof SceneError &&
        error.status === 404 &&
        pending.change.kind !== "create"
      ) {
        try {
          await this.read(scope, request);
          if (!this.current(request)) return;
          this.pending = null;
          this.conflict = true;
          this.notice = "原场景已不可用。你的草稿还在，可以取消返回清单。";
        } catch (failure) {
          if (this.current(request)) this.fail(failure);
        }
      } else if (
        (error instanceof AccountError || error instanceof SceneError) &&
        [401, 403, 404].includes(error.status)
      ) {
        this.fail(error);
      } else if (pending.confirmed) {
        this.notice = "已收到保存回执，当前清单暂未确认。请重新读取清单。";
      } else if (
        error instanceof SceneError &&
        (error.code === "REVISION_CONFLICT" || error.code === "SCENE_NAME_EXISTS")
      ) {
        this.pending = null;
        this.conflict = error.code === "REVISION_CONFLICT";
        this.notice = error.message;
      } else if ((sent && error instanceof SceneError && error.unknownOutcome) || retry) {
        this.notice = "原提交的结果待核对。可以用原内容和原操作标识重试。";
      } else {
        this.pending = null;
        this.fail(error);
      }
    } finally {
      this.end(request);
    }
  }

  phrase(text: string, basic = false): boolean {
    return (
      this.available &&
      !this.busy &&
      this.panel === "closed" &&
      (basic ? this.basic : this.active?.phrases)?.includes(text) === true
    );
  }

  async usePhrase(text: string, basic = false): Promise<Draft | null> {
    if (!this.phrase(text, basic)) return null;
    const scope = this.scope;
    const scene = this.active;
    const draft = beginDraft(text, "phrase", basic ? undefined : scene?.sceneId);
    if (!scope?.childId) return draft;
    const request = this.begin();
    try {
      await this.read(scope, request);
      if (!this.current(request)) return null;
      if (
        scene &&
        this.active?.sceneId === scene.sceneId &&
        this.active.revision === scene.revision &&
        this.active.phrases.includes(text)
      ) {
        const identity = await this.identity(request);
        const prior = this.phraseSubmission;
        const resuming = prior?.sceneId === scene.sceneId && prior.text === text;
        const submission = resuming
          ? prior
          : { childId: scope.childId, sceneId: scene.sceneId, text, key: crypto.randomUUID() };
        this.phraseSubmission = submission;
        const expressionSessionId = await startPhraseSession(
          submission,
          { userId: identity.data.userId, csrfToken: identity.meta.csrfToken },
          request.signal,
          resuming,
        );
        if (!this.current(request)) return null;
        this.phraseSubmission = null;
        return { ...draft, expressionSessionId, expressionRevision: 1, originalText: text };
      }
      this.notice = "这个场景的短语已变化，请重新选择。";
      return null;
    } catch (error) {
      if (this.current(request)) {
        if (!(error instanceof SceneError && error.unknownOutcome)) this.phraseSubmission = null;
        this.fail(error);
      }
      return null;
    } finally {
      this.end(request);
    }
  }
}
