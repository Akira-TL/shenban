import {
  accessClock,
  offlineDeadline,
  watchOfflineInvalidation,
  type AccessClock,
} from "../child-context/offline-access.ts";
import { isUuid, sameId } from "../grants/api/primitives.ts";
import { reloadablePage, sessionLifetime } from "../training-delivery/page.ts";
import { catalogPage, readPracticeContent, readPracticeContentReply } from "./api/catalog.ts";
import type { ContentVersion } from "./api/catalog.ts";
import {
  matchesAttempt,
  matchesSession,
  readAttempts,
  readSession,
  startSession,
} from "./api/sessions.ts";
import type { SessionInput } from "./api/sessions.ts";
import {
  accessDenied,
  boundChild,
  PracticeConnectionError,
  PracticeError,
  practiceError,
} from "./api/transport.ts";
import type { ChildBinding } from "./api/transport.ts";
import { PracticeClock } from "./clock.ts";
import { mountCompletion } from "./completion/main.ts";
import { PracticeDeadline } from "./deadline.ts";
import { Exercise } from "./exercise.ts";
import type { PendingAttempt } from "./exercise.ts";
import {
  completionHref,
  completionPath,
  feedbackPath,
  isArticulation,
  practiceHref,
  practiceKinds,
  practicePath,
  scenarioPath,
} from "./routes.ts";
import type { PracticeKind } from "./routes.ts";
import {
  clearPronunciationFeedback,
  mountPronunciationFeedback,
} from "./pronunciation-feedback.ts";
import { clearScenarioHistory, connectScenarioHistory } from "./scenario-history.ts";
import { scenarioGroup, scenarioGroups } from "./scenario-recognition.ts";
import { ScenarioOfflineCache } from "./scenarios/offline-cache.ts";
import {
  linkScenarioPages,
  showCachedScenarios,
  type ScenarioTarget,
} from "./scenarios/offline-view.ts";
import { attemptLabel, clearQuestion, ui, versionCard } from "./view.ts";
import type { ScenarioIllustrationLoader } from "./view.ts";
import "./style.css";

type BoundChild = Awaited<ReturnType<typeof boundChild>>;

const feedback = location.pathname === feedbackPath;
const kind =
  location.pathname === scenarioPath
    ? "scenarios"
    : (Object.keys(practiceKinds) as PracticeKind[]).find(
        (value) => practicePath(value) === location.pathname,
      );
let expectedChild: ChildBinding | undefined;
let exercise: Exercise | null = null;
let restingSessionId: string | null = null;
let pendingAttempt: PendingAttempt | undefined;
let startKey: { readonly binding: SessionInput; readonly key: string } | null = null;
let reloadScenarios: (() => void) | undefined;
let scenarioPage: AbortController | null = null;
let cachedView = false;
let reconnected = false;
let invalidated = false;
const offlineScenarios =
  kind === "scenarios"
    ? new ScenarioOfflineCache(() => {
        if (cachedView || reconnected) reloadScenarios?.();
      })
    : undefined;

function id(query: URLSearchParams, name: string): string | null {
  const values = query.getAll(name);
  if (!values.length) return null;
  const value = values[0];
  if (values.length !== 1 || !isUuid(value))
    throw new PracticeError("练习链接不完整，请从训练中心重新进入。", 400);
  return value;
}

function exerciseTarget(query: URLSearchParams): ScenarioTarget {
  const contentVersionId = id(query, "contentVersionId");
  const taskInstanceId = id(query, "taskInstanceId");
  const trainingSessionId = id(query, "trainingSessionId");
  const itemId = id(query, "itemId");
  if (!contentVersionId && (taskInstanceId || trainingSessionId || itemId))
    throw new PracticeError("练习链接缺少内容版本，请从训练中心重新进入。", 400);
  return { contentVersionId, taskInstanceId, trainingSessionId, itemId };
}

function createKey(binding: SessionInput): string {
  if (typeof crypto.randomUUID !== "function")
    throw new PracticeError("当前浏览器环境无法安全创建练习，请使用安全连接重新打开。");
  if (!startKey || !matchesSession(startKey.binding, binding))
    startKey = { binding, key: crypto.randomUUID() };
  return startKey.key;
}

function reset(): void {
  if (exercise) {
    restingSessionId = exercise.restingSessionId;
    pendingAttempt = exercise.pendingAttempt ?? undefined;
  }
  exercise?.dispose();
  exercise = null;
  delete ui.root.dataset.scenarioOffline;
  clearScenarioHistory();
  ui.scenarioCategories.replaceChildren();
  ui.scenarioCategories.hidden = true;
  clearQuestion();
  ui.back.href = "/training";
  ui.back.setAttribute("aria-label", "返回训练中心");
  ui.rest.hidden =
    ui.exercise.hidden =
    ui.paused.hidden =
    ui.feedback.hidden =
    ui.catalog.hidden =
      true;
  ui.feedbackItem.textContent = ui.feedbackStatus.textContent = "";
  ui.pausedMessage.textContent = "";
  ui.reminder.hidden = true;
  ui.reminder.textContent = "";
  clearPronunciationFeedback();
  ui.again.hidden = ui.feedbackNext.hidden = ui.feedbackFinish.hidden = true;
  ui.feedbackFinish.href = "/training";
  ui.reasons.replaceChildren();
  ui.versions.replaceChildren();
  ui.catalogMessage.textContent = "";
  ui.mediaStatus.textContent = "";
  ui.more.hidden = true;
  ui.more.disabled = false;
  ui.status.hidden = false;
  ui.message.textContent = "正在核对儿童模式…";
  ui.reload.hidden = ui.activate.hidden = true;
  ui.reload.textContent = "重试";
}

function showFailure(error: unknown): void {
  const denied = accessDenied(error);
  scenarioPage?.abort();
  reset();
  if (denied && offlineScenarios) {
    offlineScenarios.clear();
    invalidated = true;
    expectedChild = undefined;
    restingSessionId = startKey = null;
    pendingAttempt = undefined;
  }
  ui.message.textContent = practiceError(error);
  ui.activate.hidden = !denied;
  ui.reload.hidden = denied || (error instanceof PracticeError && error.status === 400);
}

function useScenarioCache(): void {
  if (cachedView || invalidated) return;
  cachedView = true;
  reloadScenarios?.();
}

function recoverScenario(error?: unknown, isCatalog = false): boolean {
  if (!offlineScenarios) return false;
  if (accessDenied(error)) showFailure(error);
  else if (
    (error === undefined && !navigator.onLine) ||
    error instanceof PracticeConnectionError ||
    (isCatalog && error instanceof PracticeError && error.status === 503)
  )
    useScenarioCache();
  else return false;
  return true;
}

async function showCatalog(
  kind: PracticeKind,
  child: BoundChild,
  signal: AbortSignal,
): Promise<void> {
  const versions = new Set<string>();
  const cursors = new Set<string>();
  let cursor: string | null = null;
  let selection: string | null = null;

  function showVersions(): void {
    let count = 0;
    for (const row of ui.versions.querySelectorAll<HTMLElement>("li")) {
      row.hidden = selection !== null && row.dataset.scenario !== selection;
      if (!row.hidden) count += 1;
    }
    ui.catalogMessage.textContent = count
      ? ""
      : selection
        ? cursor === null
          ? `「${selection}」暂无可用的已审核内容。`
          : "可以继续加载，查找这个情景的课程。"
        : "这个类别暂时没有可供当前儿童练习的已审核课程。";
  }

  async function append(): Promise<void> {
    if (signal.aborted || ui.more.disabled) return;
    ui.more.disabled = true;
    ui.catalogMessage.textContent = "正在读取审核内容…";
    try {
      let found: readonly ContentVersion[];
      do {
        const page = await catalogPage(kind, cursor, signal);
        await boundChild(signal, child);
        if (page.cursor && cursors.has(page.cursor))
          throw new PracticeError("审核内容目录的翻页资料重复了。");
        found = page.versions.filter(
          (entry) =>
            entry.dataOrigin === child.dataOrigin && !versions.has(entry.versionId.toLowerCase()),
        );
        for (const entry of found) versions.add(entry.versionId.toLowerCase());
        cursor = page.cursor;
        if (cursor) cursors.add(cursor);
      } while (found.length === 0 && cursor);
      ui.versions.append(
        ...found.map((entry) => {
          const row = versionCard(kind, entry);
          if (kind === "scenarios") row.dataset.scenario = scenarioGroup(entry.category) ?? "";
          return row;
        }),
      );
      showVersions();
      ui.more.hidden = !cursor;
      ui.more.textContent = "加载更多课程";
    } catch (error: unknown) {
      if (signal.aborted) return;
      if (kind === "scenarios" && recoverScenario(error, true)) return;
      if (accessDenied(error)) showFailure(error);
      else {
        ui.catalogMessage.textContent = practiceError(error);
        ui.more.hidden = false;
        ui.more.textContent = "重试加载课程";
      }
    } finally {
      if (!signal.aborted) ui.more.disabled = false;
    }
  }

  ui.more.addEventListener("click", () => void append(), { signal });
  ui.modes.hidden = kind === "words" || kind === "sentences" || kind === "scenarios";
  ui.catalogTitle.textContent = kind === "scenarios" ? "你想练哪个情景？" : "选择自由练习课程";
  if (kind === "scenarios") {
    connectScenarioHistory(child, signal, recoverScenario);
    const labels = [null, ...scenarioGroups.map((group) => group.label)];
    const controls = labels.map((name) => {
      const choice = document.createElement("button");
      choice.type = "button";
      choice.className = "delivery-button";
      choice.textContent = name ?? "全部";
      choice.setAttribute("aria-pressed", String(name === null));
      choice.addEventListener(
        "click",
        () => {
          selection = name;
          for (const control of controls)
            control.setAttribute("aria-pressed", String(control === choice));
          showVersions();
        },
        { signal },
      );
      return choice;
    });
    ui.scenarioCategories.replaceChildren(...controls);
    ui.scenarioCategories.hidden = false;
  }
  for (const link of ui.modes.querySelectorAll("a")) {
    if (link.pathname === practicePath(kind)) link.setAttribute("aria-current", "page");
  }
  ui.status.hidden = true;
  ui.catalog.hidden = false;
  await append();
}

function rememberScenario(
  child: BoundChild,
  reply: Awaited<ReturnType<typeof readPracticeContentReply>>,
  requested: AccessClock,
  verified: AccessClock,
): void {
  const limit = child.meta.sessionExpiresAt;
  const content =
    reply.serverTime && reply.expiresAt !== undefined
      ? offlineDeadline(requested, reply.serverTime, [limit, reply.expiresAt])
      : null;
  const session = offlineDeadline(verified, child.meta.serverTime, [limit]);
  const deadline =
    content && session
      ? {
          wall: Math.min(content.wall, session.wall),
          monotonic: Math.min(content.monotonic, session.monotonic),
        }
      : null;
  offlineScenarios?.remember(child, reply.content, deadline);
}

function illustrationLoader(
  cache: ScenarioOfflineCache,
  child: ChildBinding,
  versionId: string,
  signal: AbortSignal,
): ScenarioIllustrationLoader {
  return async (assetId, onlineUrl) => {
    const { status, url } = await cache.loadIllustration(child, versionId, assetId, signal);
    if (signal.aborted) return null;
    if (status === 401 || status === 403)
      showFailure(new PracticeError("当前账号或儿童模式无法读取情景插画。", status));
    else if (status === 410) {
      cache.forget(versionId);
      showFailure(new PracticeError("这次情景的内容授权已失效，请重新选择情景。", status));
    } else if (status === 404) cache.clearIllustrations(child, versionId);
    return status === 0 ? onlineUrl : url;
  };
}

async function showExercise(
  kind: PracticeKind,
  query: URLSearchParams,
  child: BoundChild,
  signal: AbortSignal,
) {
  const target = exerciseTarget(query);
  const { contentVersionId, taskInstanceId, trainingSessionId, itemId } = target;
  if (!contentVersionId) {
    await showCatalog(kind, child, signal);
    return;
  }
  if (kind === "scenarios") {
    ui.back.href = practicePath(kind);
    ui.back.setAttribute("aria-label", "返回情景选择");
  }

  ui.message.textContent = "正在读取本次练习的审核内容…";
  const requested = offlineScenarios ? accessClock() : null;
  const reply = await readPracticeContentReply(contentVersionId, signal).catch((error: unknown) => {
    if (!signal.aborted && !(error instanceof PracticeConnectionError))
      offlineScenarios?.forget(contentVersionId);
    throw error;
  });
  const { content } = reply;
  if (content.kind !== kind || content.dataOrigin !== child.dataOrigin) {
    offlineScenarios?.forget(contentVersionId);
    throw new PracticeError("所选课程与当前练习分类或儿童使用范围不一致。", 400);
  }
  if (!content.items.length) throw new PracticeError("这个课程版本暂时没有练习题目。");
  const requestedItem = itemId
    ? content.items.find((item) => sameId(item.itemId, itemId))
    : undefined;
  if (itemId && !requestedItem) throw new PracticeError("题目不属于这个课程版本。", 400);

  const binding = { childId: child.childId, contentVersionId, taskInstanceId };
  const verified = offlineScenarios ? accessClock() : null;
  const active = await boundChild(signal, child);
  if (content.dataOrigin !== active.dataOrigin)
    throw new PracticeError("课程已不适用于当前儿童模式。", 403);
  if (requested && verified) rememberScenario(active, reply, requested, verified);
  if (offlineScenarios && !navigator.onLine) {
    useScenarioCache();
    return;
  }
  if (offlineScenarios && reconnected && !trainingSessionId) {
    showCachedScenarios(offlineScenarios, active, target, signal, true);
    return;
  }
  const requestedAt = performance.now();
  const training = trainingSessionId
    ? await readSession(trainingSessionId, signal)
    : await startSession(binding, active.meta.csrfToken, createKey(binding), signal);
  const session = training.data;
  if (!matchesSession(session, binding))
    throw new PracticeError("练习会话与当前儿童、任务或课程不一致。", 400);
  if (session.status === "completed") {
    await boundChild(signal, child);
    location.replace(completionHref(session.trainingSessionId));
    return;
  }
  if (session.status === "cancelled") {
    offlineScenarios?.forget(contentVersionId);
    throw new PracticeError("这次训练已取消，请返回训练中心。", 410);
  }
  const deadline = session.practiceDeadlineAt
    ? new PracticeDeadline(session.practiceDeadlineAt, training.serverTime, requestedAt)
    : undefined;

  const attempts = await readAttempts(session, signal);
  const outstanding =
    pendingAttempt &&
    sameId(pendingAttempt.sessionId, child.sessionId) &&
    sameId(pendingAttempt.trainingSessionId, session.trainingSessionId)
      ? pendingAttempt
      : undefined;
  const accepted =
    outstanding && attempts.find((entry) => sameId(entry.attemptId, outstanding.input.attemptId));
  if (outstanding && accepted && !matchesAttempt(accepted, outstanding.input))
    throw new PracticeError("本次提交与已有练习记录不一致。", 409);
  const pending = accepted ? undefined : outstanding;
  const items = new Set(content.items.map((item) => item.itemId.toLowerCase()));
  if (attempts.some((attempt) => !items.has(attempt.itemId.toLowerCase())))
    throw new PracticeError("服务器返回了不属于本课程的练习记录。");
  const visited = new Set(
    attempts
      .filter((attempt) => attempt.status !== "invalid")
      .map((attempt) => attempt.itemId.toLowerCase()),
  );
  const item =
    (pending
      ? content.items.find((entry) => sameId(entry.itemId, pending.input.itemId))
      : undefined) ??
    requestedItem ??
    content.items.find((item) => !visited.has(item.itemId.toLowerCase())) ??
    content.items[0];
  if (!item) throw new PracticeError("这个课程版本暂时没有练习题目。");
  const current = await boundChild(signal, child);
  if (current.dataOrigin !== content.dataOrigin)
    throw new PracticeError("课程已不适用于当前儿童模式。", 403);

  const scenarioDrafts = offlineScenarios?.drafts(current, session, true);
  if (
    accepted?.answer &&
    scenarioDrafts &&
    scenarioDrafts.read(accepted.itemId)?.trim().normalize("NFC") === accepted.answer
  )
    scenarioDrafts.write(accepted.itemId, "");
  exercise = new Exercise(
    {
      child,
      content,
      session,
      attempts,
      signal,
      clock: new PracticeClock(session.startedAt, training.serverTime, training.observedAt),
      deadline,
      paused: restingSessionId !== null && sameId(restingSessionId, session.trainingSessionId),
      failAccess: showFailure,
      pending,
      scenarioDrafts,
      recoverScenario: offlineScenarios ? recoverScenario : undefined,
      loadIllustration:
        offlineScenarios && illustrationLoader(offlineScenarios, current, contentVersionId, signal),
    },
    item,
  );
  pendingAttempt = undefined;
  ui.status.hidden = true;
}

function reasonText(reason: string): string {
  switch (reason) {
    case "SCORING_UNAVAILABLE":
      return "当前没有可用的评分服务。";
    case "NO_RECORDING":
      return "本次尝试没有收到录音。";
    case "RECORDING_PROCESSING_FAILED":
      return "服务未能处理本次已提交的录音，可以重新录制。";
    case "NO_AUDIO":
    case "SILENT_RECORDING":
      return "录音中没有可用的声音。";
    case "RECORDING_UNAVAILABLE":
      return "本次录音已无法访问。";
    default:
      return /\p{Script=Han}/u.test(reason) ? reason : `原因代码 ${reason}`;
  }
}

async function showFeedback(
  query: URLSearchParams,
  child: BoundChild,
  signal: AbortSignal,
): Promise<void> {
  const trainingSessionId = id(query, "trainingSessionId");
  const attemptId = id(query, "attemptId");
  const requestedNext = id(query, "nextItemId");
  if (!trainingSessionId || !attemptId)
    throw new PracticeError("回执链接缺少练习尝试，请从题目页打开。", 400);
  const { data: session } = await readSession(trainingSessionId, signal);
  if (!sameId(session.childId, child.childId))
    throw new PracticeError("这条回执不属于当前儿童。", 403);
  const attempts = await readAttempts(session, signal);
  const attempt = attempts.find((entry) => sameId(entry.attemptId, attemptId));
  if (!attempt) throw new PracticeError("当前会话中没有这次练习的回执。", 404);
  const content = await readPracticeContent(session.contentVersionId, signal).catch(
    (error: unknown) => {
      if (accessDenied(error) || signal.aborted) throw error;
      return null;
    },
  );
  await boundChild(signal, child);
  const index = content?.items.findIndex((item) => sameId(item.itemId, attempt.itemId)) ?? -1;
  const item = content?.items[index];
  const next =
    (requestedNext && content && isArticulation(content.kind)
      ? content.items.find(
          (entry) => sameId(entry.itemId, requestedNext) && !sameId(entry.itemId, attempt.itemId),
        )
      : undefined) ?? content?.items[index + 1];
  ui.feedbackStatus.textContent = attemptLabel(attempt);
  ui.feedbackItem.textContent = item?.text ?? "当前无法读取本次练习的审核题目。";
  ui.reasons.replaceChildren(
    ...attempt.reasons.map((reason) => {
      const entry = document.createElement("li");
      entry.textContent = reasonText(reason);
      return entry;
    }),
  );
  ui.reasons.hidden = !attempt.reasons.length;
  if (session.status === "active" && item && content?.dataOrigin === child.dataOrigin) {
    const href = practiceHref(content.kind, { ...session, itemId: item.itemId });
    ui.back.href = ui.again.href = href;
    ui.back.setAttribute("aria-label", "返回本题");
    ui.again.hidden = false;
    if (next) {
      ui.feedbackNext.href = practiceHref(content.kind, { ...session, itemId: next.itemId });
      ui.feedbackNext.textContent = "下一题";
      ui.feedbackNext.hidden = false;
    } else if (
      content.kind === "finals" &&
      session.taskInstanceId === null &&
      index === content.items.length - 1 &&
      attempt.recordingId &&
      ["valid", "unscored"].includes(attempt.status)
    ) {
      ui.feedbackNext.href = practicePath("syllables");
      ui.feedbackNext.textContent = "继续练音节";
      ui.feedbackNext.hidden = false;
    }
  }
  if (session.status !== "cancelled") {
    const completed = session.status === "completed";
    ui.feedbackFinish.href = completionHref(
      session.trainingSessionId,
      completed ? undefined : item?.itemId,
    );
    ui.feedbackFinish.textContent = completed ? "查看训练总结" : "结束训练";
    ui.feedbackFinish.hidden = false;
  }
  ui.status.hidden = true;
  ui.feedback.hidden = false;
  if (content && isArticulation(content.kind) && content.dataOrigin === child.dataOrigin)
    mountPronunciationFeedback(child, attempt, item, signal, showFailure);
}

async function load(pageSignal: AbortSignal): Promise<void> {
  let signal = pageSignal;
  try {
    const query = new URLSearchParams(location.search);
    if (offlineScenarios) {
      scenarioPage = new AbortController();
      signal = AbortSignal.any([pageSignal, scenarioPage.signal]);
      if (invalidated) throw new PracticeError("账号或儿童模式已变化，请重新进入情景练习。", 403);
      if (cachedView || !navigator.onLine) {
        cachedView = true;
        showCachedScenarios(offlineScenarios, expectedChild, exerciseTarget(query), signal);
        return;
      }
    }
    const child = await boundChild(signal, expectedChild);
    expectedChild = { childId: child.childId, sessionId: child.sessionId };
    signal = sessionLifetime(child.meta, signal, () =>
      showFailure(new PracticeError("儿童模式已到期，请重新进入。", 401)),
    );
    if (feedback) await showFeedback(query, child, signal);
    else if (kind) await showExercise(kind, query, child, signal);
    else throw new PracticeError("找不到这种练习，请从训练中心重新进入。", 400);
  } catch (error: unknown) {
    if (signal.aborted || recoverScenario(error)) return;
    if (offlineScenarios && error instanceof PracticeError && [404, 410].includes(error.status)) {
      const versionId = new URLSearchParams(location.search).get("contentVersionId");
      if (versionId) offlineScenarios.forget(versionId);
    }
    showFailure(error);
  }
}

function mountScenarioNavigation(reload: () => void, cache: ScenarioOfflineCache): () => void {
  reloadScenarios = reload;
  const retry = () => {
    cachedView = reconnected = false;
    reload();
  };
  linkScenarioPages(() => (cachedView ? reload() : retry()), reload);
  watchOfflineInvalidation((childId) => {
    if (childId !== null && (!expectedChild || !sameId(expectedChild.childId, childId))) return;
    invalidated = true;
    cache.clear();
    reload();
  });
  window.addEventListener("pagehide", () => {
    cache.clear();
    cachedView = reconnected = false;
    restingSessionId = startKey = null;
    pendingAttempt = undefined;
  });
  window.addEventListener("offline", useScenarioCache);
  window.addEventListener("online", () => {
    if (!cachedView || invalidated) return;
    cachedView = false;
    reconnected = true;
    reload();
  });
  return retry;
}

if (location.pathname === completionPath) {
  mountCompletion();
} else {
  const title = feedback ? "发音反馈" : kind ? practiceKinds[kind].label : "训练练习";
  ui.title.textContent = title;
  document.title = `${title} · 声伴`;
  if (kind) ui.root.dataset.kind = kind;
  const reload = reloadablePage(reset, load);
  ui.reload.addEventListener(
    "click",
    offlineScenarios ? mountScenarioNavigation(reload, offlineScenarios) : reload,
  );
  reload();
}
