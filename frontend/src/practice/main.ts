import { isUuid, sameId } from "../grants/api/primitives.ts";
import { reloadablePage, sessionLifetime } from "../training-delivery/page.ts";
import { catalogPage, readPracticeContent } from "./api/catalog.ts";
import type { ContentVersion } from "./api/catalog.ts";
import { matchesSession, readAttempts, readSession, startSession } from "./api/sessions.ts";
import type { SessionInput } from "./api/sessions.ts";
import { accessDenied, boundChild, PracticeError, practiceError } from "./api/transport.ts";
import type { ChildBinding } from "./api/transport.ts";
import { PracticeClock } from "./clock.ts";
import { mountCompletion } from "./completion/main.ts";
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
import { attemptLabel, clearQuestion, ui, versionCard } from "./view.ts";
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

function id(query: URLSearchParams, name: string): string | null {
  const values = query.getAll(name);
  if (!values.length) return null;
  const value = values[0];
  if (values.length !== 1 || !isUuid(value))
    throw new PracticeError("练习链接不完整，请从训练中心重新进入。", 400);
  return value;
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
  ui.more.hidden = true;
  ui.more.disabled = false;
  ui.status.hidden = false;
  ui.message.textContent = "正在核对儿童模式…";
  ui.reload.hidden = ui.activate.hidden = true;
}

function showFailure(error: unknown): void {
  reset();
  const denied = accessDenied(error);
  ui.message.textContent = practiceError(error);
  ui.activate.hidden = !denied;
  ui.reload.hidden = denied || (error instanceof PracticeError && error.status === 400);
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
    connectScenarioHistory(child, signal);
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

async function showExercise(
  kind: PracticeKind,
  query: URLSearchParams,
  child: BoundChild,
  signal: AbortSignal,
) {
  const contentVersionId = id(query, "contentVersionId");
  const taskInstanceId = id(query, "taskInstanceId");
  const trainingSessionId = id(query, "trainingSessionId");
  const itemId = id(query, "itemId");
  if (!contentVersionId) {
    if (taskInstanceId || trainingSessionId || itemId)
      throw new PracticeError("练习链接缺少内容版本，请从训练中心重新进入。", 400);
    await showCatalog(kind, child, signal);
    return;
  }
  if (kind === "scenarios") {
    ui.back.href = practicePath(kind);
    ui.back.setAttribute("aria-label", "返回情景选择");
  }

  ui.message.textContent = "正在读取本次练习的审核内容…";
  const content = await readPracticeContent(contentVersionId, signal);
  if (content.kind !== kind || content.dataOrigin !== child.dataOrigin)
    throw new PracticeError("所选课程与当前练习分类或儿童使用范围不一致。", 400);
  if (!content.items.length) throw new PracticeError("这个课程版本暂时没有练习题目。");
  const requestedItem = itemId
    ? content.items.find((item) => sameId(item.itemId, itemId))
    : undefined;
  if (itemId && !requestedItem) throw new PracticeError("题目不属于这个课程版本。", 400);

  const binding = { childId: child.childId, contentVersionId, taskInstanceId };
  const active = await boundChild(signal, child);
  const reply = trainingSessionId
    ? await readSession(trainingSessionId, signal)
    : await startSession(binding, active.meta.csrfToken, createKey(binding), signal);
  const session = reply.data;
  if (!matchesSession(session, binding))
    throw new PracticeError("练习会话与当前儿童、任务或课程不一致。", 400);
  if (session.status === "completed") {
    await boundChild(signal, child);
    location.replace(completionHref(session.trainingSessionId));
    return;
  }
  if (session.status === "cancelled")
    throw new PracticeError("这次训练已取消，请返回训练中心。", 410);

  const attempts = await readAttempts(session, signal);
  const pending =
    pendingAttempt &&
    sameId(pendingAttempt.sessionId, child.sessionId) &&
    sameId(pendingAttempt.trainingSessionId, session.trainingSessionId) &&
    !attempts.some((entry) => sameId(entry.attemptId, pendingAttempt?.input.attemptId ?? ""))
      ? pendingAttempt
      : undefined;
  pendingAttempt = undefined;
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
  await boundChild(signal, child);

  exercise = new Exercise(
    {
      child,
      content,
      session,
      attempts,
      signal,
      clock: new PracticeClock(session.startedAt, reply.serverTime, reply.observedAt),
      paused: restingSessionId !== null && sameId(restingSessionId, session.trainingSessionId),
      failAccess: showFailure,
      pending,
    },
    item,
  );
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
    const child = await boundChild(pageSignal, expectedChild);
    expectedChild = { childId: child.childId, sessionId: child.sessionId };
    signal = sessionLifetime(child.meta, pageSignal, () =>
      showFailure(new PracticeError("儿童模式已到期，请重新进入。", 401)),
    );
    const query = new URLSearchParams(location.search);
    if (feedback) await showFeedback(query, child, signal);
    else if (kind) await showExercise(kind, query, child, signal);
    else throw new PracticeError("找不到这种练习，请从训练中心重新进入。", 400);
  } catch (error: unknown) {
    if (!signal.aborted) showFailure(error);
  }
}

if (location.pathname === completionPath) {
  mountCompletion();
} else {
  const title = feedback ? "发音反馈" : kind ? practiceKinds[kind].label : "训练练习";
  ui.title.textContent = title;
  document.title = `${title} · 声伴`;
  if (kind) ui.root.dataset.kind = kind;
  const reload = reloadablePage(reset, load);
  ui.reload.addEventListener("click", reload);
  reload();
}
