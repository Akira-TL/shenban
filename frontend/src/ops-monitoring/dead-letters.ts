import { AccountError, restoreSession } from "../account/api.ts";
import {
  isCursor,
  isObject,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  sameId,
} from "../grants/api/primitives.ts";
import {
  button,
  card,
  date,
  element,
  live,
  message,
  OpsError,
  request,
  row,
  type Context,
} from "../ops-models/workspace.ts";
import { sameSession } from "../plans/navigation.ts";

const endpoint = "/notifications/dead-letters";
const inspect = "notifications.dead_letters.read";
const replay = "notifications.dead_letters.retry";
const eventNames = new Map([
  ["plan.published", "计划发布"],
  ["plan.withdrawn", "计划撤回"],
  ["plan.derived", "派生计划"],
  ["report.signed", "报告签发"],
  ["collaboration.assigned", "协同事项分派"],
]);
const failureNames = new Map([
  ["SOURCE_MISMATCH", "业务对象与事件不一致"],
  ["TARGET_UNVERIFIED", "原收件依据无法核验"],
  ["TARGET_SUPERSEDED", "原分派已被替代"],
  ["RECIPIENT_DENIED", "原收件人当前无权接收"],
  ["AUTHORITY_UNAVAILABLE", "授权服务暂不可用"],
  ["DELIVERY_WRITE_FAILED", "站内投递写入失败"],
]);

interface DeadLetter {
  readonly eventId: string;
  readonly eventType: string;
  readonly resourceId: string;
  readonly resourceVersion: number;
  readonly reasonCode: string;
  readonly attempts: number;
  readonly deadAt: string;
  readonly lastFailedAt: string;
  readonly revision: number;
}

interface ReplayIntent {
  readonly eventId: string;
  readonly expectedRevision: number;
  readonly key: string;
}

interface ReplayReceipt {
  readonly eventId: string;
  readonly queuedAt: string;
  readonly revision: number;
}

const deliveryLabels = {
  queued: "等待投递",
  retrying: "等待自动重试",
  dead: "自动重试已停止",
  delivered: "已送达站内消息",
} as const;

interface ReplayStatus extends ReplayReceipt {
  readonly deliveryState: keyof typeof deliveryLabels;
  readonly deliveredAt: string | null;
  readonly laterReplayed: boolean;
}

interface TrackedReplay {
  readonly intent: ReplayIntent;
  readonly awaitingReceipt: boolean;
}

function deadLetter(value: unknown): value is DeadLetter {
  return (
    isObject(value) &&
    isUuid(value.eventId) &&
    typeof value.eventType === "string" &&
    isUuid(value.resourceId) &&
    isPositiveInteger(value.resourceVersion) &&
    typeof value.reasonCode === "string" &&
    isPositiveInteger(value.attempts) &&
    isTimestamp(value.deadAt) &&
    isTimestamp(value.lastFailedAt) &&
    isPositiveInteger(value.revision)
  );
}

function originalReceipt(value: unknown, intent: ReplayIntent): ReplayReceipt {
  if (
    !isObject(value) ||
    !isUuid(value.eventId) ||
    !sameId(value.eventId, intent.eventId) ||
    value.revision !== intent.expectedRevision + 1 ||
    !isTimestamp(value.queuedAt)
  ) {
    throw new OpsError("暂时无法核对该事件的重发回执。");
  }
  return { eventId: value.eventId, queuedAt: value.queuedAt, revision: value.revision };
}

function receiptFor(value: unknown, intent: ReplayIntent): ReplayReceipt {
  if (!isObject(value) || value.state !== "queued")
    throw new OpsError("暂时无法核对该事件的重发回执。");
  return originalReceipt(value, intent);
}

function statusFor(value: unknown, intent: ReplayIntent): ReplayStatus {
  const original = originalReceipt(value, intent);
  if (
    !isObject(value) ||
    !isUuid(value.operationId) ||
    !sameId(value.operationId, intent.key) ||
    !isPositiveInteger(value.deliveryRevision) ||
    value.deliveryRevision < original.revision ||
    typeof value.laterReplayed !== "boolean" ||
    typeof value.deliveryState !== "string" ||
    !Object.hasOwn(deliveryLabels, value.deliveryState) ||
    (value.deliveryState === "delivered"
      ? !isTimestamp(value.deliveredAt)
      : value.deliveredAt !== null)
  )
    throw new OpsError("暂时无法核对该事件的当前投递状态。");
  return {
    ...original,
    deliveryState: value.deliveryState as ReplayStatus["deliveryState"],
    deliveredAt: typeof value.deliveredAt === "string" ? value.deliveredAt : null,
    laterReplayed: value.laterReplayed,
  };
}

function storedReplay(key: string): TrackedReplay | null {
  try {
    const stored = sessionStorage.getItem(key);
    if (stored === null) return null;
    const value: unknown = JSON.parse(stored);
    if (
      !isObject(value) ||
      typeof value.awaitingReceipt !== "boolean" ||
      !isObject(value.intent) ||
      !isUuid(value.intent.eventId) ||
      !isUuid(value.intent.key) ||
      !isPositiveInteger(value.intent.expectedRevision)
    )
      return null;
    return {
      awaitingReceipt: value.awaitingReceipt,
      intent: {
        eventId: value.intent.eventId,
        key: value.intent.key,
        expectedRevision: value.intent.expectedRevision,
      },
    };
  } catch {
    return null;
  }
}

function denied(error: unknown): boolean {
  return (error instanceof OpsError || error instanceof AccountError) && error.status === 403;
}

async function currentActions(context: Context): Promise<readonly string[]> {
  const current = await restoreSession(
    AbortSignal.any([context.signal, AbortSignal.timeout(12_000)]),
  );
  context.signal.throwIfAborted();
  if (!sameSession(context.identity, current)) {
    throw new OpsError("当前账号会话已变化，请重新登录。", 401);
  }
  if (current.data.status !== "active" || current.data.roles.includes("child")) return [];
  const now = Date.parse(current.meta.serverTime);
  const member = current.data.memberships.find(
    (item) =>
      sameId(item.orgId, context.orgId) &&
      item.status === "active" &&
      Date.parse(item.expiresAt) > now &&
      item.resources.some((resource) => sameId(resource, context.orgId)),
  );
  return member?.actions.includes("ops.logs.read") ? member.actions : [];
}

export function mountDeadLetters(context: Context): void {
  if (!context.actions.includes(inspect)) return;
  const panel = card("通知投递死信");
  const status = live();
  const feedback = live();
  const result = live();
  const rows = element("div", "", "ops-stack");
  const refresh = button("刷新死信", () => void load());
  const more = button("加载更多死信", () => void load(true));
  const check = button("核对原重发", () => void checkReplay());
  const retry = button("重试原请求", () => {
    if (pending) void submit(pending);
  });
  panel.append(row(refresh, more, check, retry), status, feedback, result, rows);
  context.root.append(panel);

  const records = new Map<string, DeadLetter>();
  const visited = new Set<string>();
  const storageKey = `shenban.dead-letter-replay.v1:${context.identity.data.userId}:${context.orgId}`;
  const stored = storedReplay(storageKey);
  let cursor: string | null = null;
  let tracked = stored?.intent ?? null;
  let pending = stored?.awaitingReceipt ? stored.intent : null;
  let allowed = false;
  let busy = false;

  function remember(intent: ReplayIntent | null, awaitingReceipt: boolean): void {
    tracked = intent;
    pending = awaitingReceipt ? intent : null;
    try {
      if (intent) sessionStorage.setItem(storageKey, JSON.stringify({ intent, awaitingReceipt }));
      else sessionStorage.removeItem(storageKey);
    } catch {
      return;
    }
  }

  function draw(): void {
    if (context.signal.aborted) return;
    rows.replaceChildren();
    refresh.disabled = more.disabled = check.disabled = retry.disabled = busy;
    more.hidden = cursor === null;
    check.hidden = tracked === null;
    retry.hidden = !allowed || pending === null;
    for (const record of records.values()) {
      const item = element("details", "", "ops-fact");
      item.append(
        element(
          "summary",
          `${eventNames.get(record.eventType) ?? "通知投递"} · ${date(record.deadAt)}`,
        ),
        element("p", `事件标识 ${record.eventId}`),
        element("p", `业务对象 ${record.resourceId} · 第 ${record.resourceVersion} 版`),
        element(
          "p",
          `${failureNames.get(record.reasonCode) ?? "投递失败"} · 已尝试 ${record.attempts} 次 · 修订 ${record.revision}`,
        ),
        element("p", `最近失败 ${date(record.lastFailedAt)}`),
      );
      if (allowed && pending === null) {
        const action = button("重新排队", () => {
          if (
            context.signal.aborted ||
            busy ||
            !allowed ||
            pending !== null ||
            records.get(record.eventId.toLowerCase()) !== record
          )
            return;
          if (!window.confirm(`按原收件人重新排队事件 ${record.eventId}？`)) return;
          void submit({
            eventId: record.eventId,
            expectedRevision: record.revision,
            key: crypto.randomUUID(),
          });
        });
        action.disabled = busy;
        action.setAttribute("aria-label", `重新排队事件 ${record.eventId}`);
        item.append(action);
      }
      rows.append(item);
    }
  }

  function clearList(): void {
    records.clear();
    visited.clear();
    cursor = null;
  }

  function accessLost(): void {
    clearList();
    allowed = false;
    pending = null;
    tracked = null;
    result.textContent = feedback.textContent = "";
    status.textContent = "当前机构没有可用的死信查询权限。";
  }

  function expired(error: unknown): boolean {
    return (
      (error instanceof OpsError || error instanceof AccountError) &&
      error.status === 401 &&
      context.recover(error)
    );
  }

  async function load(append = false): Promise<void> {
    if (busy || context.signal.aborted || (append && cursor === null)) return;
    busy = true;
    if (!append) clearList();
    status.textContent = "正在读取当前机构的死信…";
    draw();
    try {
      const actions = await currentActions(context);
      if (!actions.includes(inspect)) {
        accessLost();
        return;
      }
      allowed = actions.includes(replay);
      if (tracked === null) {
        const original = storedReplay(storageKey);
        tracked = original?.intent ?? null;
        pending = original?.awaitingReceipt ? original.intent : null;
      }
      const query = append && cursor ? `?${new URLSearchParams({ cursor })}` : "";
      const reply = await request(context, endpoint + query);
      context.signal.throwIfAborted();
      if (
        !Array.isArray(reply.data) ||
        !reply.data.every(deadLetter) ||
        (reply.cursor !== null && (!isCursor(reply.cursor) || visited.has(reply.cursor)))
      )
        throw new OpsError("死信清单或翻页位置暂时无法核对。");
      cursor = reply.cursor;
      if (cursor) visited.add(cursor);
      for (const record of reply.data) records.set(record.eventId.toLowerCase(), record);
      status.textContent = records.size ? "" : "当前机构暂无可查询的通知死信。";
    } catch (error: unknown) {
      if (context.signal.aborted || expired(error)) return;
      if (denied(error)) accessLost();
      else {
        allowed = false;
        status.textContent = message(error);
      }
    } finally {
      busy = false;
      draw();
    }
  }

  async function checkReplay(): Promise<void> {
    const intent = tracked;
    if (busy || intent === null || context.signal.aborted) return;
    busy = true;
    feedback.textContent = "正在核对原重发回执及投递状态…";
    result.textContent = "";
    draw();
    try {
      const actions = await currentActions(context);
      if (!actions.includes(inspect)) {
        accessLost();
        return;
      }
      allowed = actions.includes(replay);
      const url = `${endpoint}/${intent.eventId}/replays/${intent.key}`;
      const { data } = await request(context, url);
      context.signal.throwIfAborted();
      const value = statusFor(data, intent);
      remember(intent, false);
      records.delete(value.eventId.toLowerCase());
      const delivered = value.deliveredAt ? ` · ${date(value.deliveredAt)}` : "";
      const later = value.laterReplayed ? "。该事件随后还有新的重发" : "";
      const delivery = deliveryLabels[value.deliveryState];
      feedback.textContent = "";
      result.textContent = `原重发 ${date(value.queuedAt)} 已排队 · 当前${delivery}${delivered}${later}。`;
    } catch (error: unknown) {
      if (context.signal.aborted || expired(error)) return;
      if (denied(error)) accessLost();
      else if (error instanceof OpsError && error.status === 404)
        feedback.textContent = "尚未查到可核对的原重发回执。";
      else feedback.textContent = message(error);
    } finally {
      busy = false;
      draw();
    }
  }

  async function submit(intent: ReplayIntent): Promise<void> {
    if (busy || !allowed || context.signal.aborted) return;
    const priorAttempt = tracked?.key === intent.key;
    let couldHaveSent = priorAttempt;
    busy = true;
    pending = intent;
    feedback.textContent = "正在核对重发权限和原事件修订…";
    draw();
    try {
      const actions = await currentActions(context);
      if (!actions.includes(inspect)) {
        accessLost();
        return;
      }
      if (!actions.includes(replay)) {
        allowed = false;
        if (tracked?.key !== intent.key) pending = null;
        feedback.textContent = "当前机构未授予重发权限。";
        return;
      }
      remember(intent, true);
      couldHaveSent = true;
      const { data } = await request(context, `${endpoint}/${intent.eventId}/replay`, {
        id: intent.key,
        body: { expectedRevision: intent.expectedRevision },
      });
      const value = receiptFor(data, intent);
      context.signal.throwIfAborted();
      records.delete(value.eventId.toLowerCase());
      remember(intent, false);
      feedback.textContent = "";
      result.textContent = `事件 ${value.eventId} · ${date(value.queuedAt)} 已排队 · 修订 ${value.revision}。送达状态待核对。`;
      if (!records.size) status.textContent = "可核对原重发的投递状态。";
    } catch (error: unknown) {
      if (context.signal.aborted || expired(error)) return;
      if (denied(error)) {
        allowed = false;
        pending = null;
        tracked = null;
        result.textContent = "";
        records.delete(intent.eventId.toLowerCase());
        feedback.textContent = message(error);
      } else if (error instanceof OpsError && [400, 404, 409, 410, 422].includes(error.status)) {
        records.delete(intent.eventId.toLowerCase());
        remember(priorAttempt ? intent : null, false);
        feedback.textContent = priorAttempt
          ? `${message(error)} 可继续核对原重发。`
          : `${message(error)} 请刷新死信清单。`;
      } else if (!couldHaveSent) {
        pending = null;
        feedback.textContent = message(error);
      } else {
        feedback.textContent = "重发结果待核对。可以查原重发，也可以用同一请求重试。";
      }
    } finally {
      busy = false;
      draw();
    }
  }

  void load();
}
