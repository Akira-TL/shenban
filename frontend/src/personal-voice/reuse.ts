import { createDraft, invalid, readDraft, VoiceError } from "./api.ts";
import type { Workspace } from "./api.ts";
import type { Collection } from "./contracts.ts";
import { confirmReuse, originalPath, readReuseDirectory, readReuses } from "./reuse-api.ts";
import type { Candidate, ReusedSample } from "./reuse-api.ts";
import { action, anchor, audioState, message, node } from "./ui.ts";
import type { Page } from "./ui.ts";

interface ReuseSelection {
  readonly planId: string | null;
  readonly draft?: Collection;
}

export async function readCurrentReuses(
  workspace: Workspace,
  batch: Collection,
  signal: AbortSignal,
): Promise<readonly ReusedSample[]> {
  const receipt = await readReuses(workspace, batch, signal);
  signal.throwIfAborted();
  if (receipt.revision !== batch.revision)
    throw new VoiceError("采集批次已更新，请重新核对复用记录。", 409);
  if (
    receipt.samples.some((sample) => sample.quality.status !== "accepted") ||
    new Set(receipt.samples.map((sample) => sample.itemId)).size !== receipt.samples.length
  )
    throw invalid();
  return receipt.samples;
}

export function reuseSection(
  page: Page,
  consentId: string | null,
  recommendedPlan: string | null,
): HTMLElement {
  const section = node("details");
  section.append(
    node("summary", "复用本儿童已有的识别录音"),
    node("p", "可以逐份试听和确认。每段录音会按声线采集计划重新检查质量，原识别采集记录继续保留。"),
  );
  const fresh = anchor("重新采集", page.link("capture"));
  if (!consentId) {
    section.append(node("p", "请先完成本人及监护人的独立合成用途核验。"), fresh);
    return section;
  }
  const voiceConsent = consentId;
  const { workspace, signal } = page;
  const notice = node("p");
  notice.setAttribute("role", "status");
  const label = node("label", "声线采集计划", "voice-input");
  const select = node("select");
  label.append(select);
  label.hidden = true;
  const choices = node("div", undefined, "voice-reuse-list");
  const next = anchor("继续采集", page.link("capture"), true);
  next.hidden = true;
  section.append(notice, label, choices, audioState(page), fresh, next);
  let selection: ReuseSelection | null = null;
  let request: AbortController | undefined;
  let working = false;
  const keys = new Map<string, string>();
  const operation = (identity: string) => {
    const key = keys.get(identity) ?? crypto.randomUUID();
    keys.set(identity, key);
    return key;
  };

  function current(view: AbortController): boolean {
    return (
      request === view &&
      !view.signal.aborted &&
      !signal.aborted &&
      section.open &&
      !document.hidden
    );
  }

  function showDraft(batch: Collection): void {
    selection = { planId: batch.collectionPlanVersionId, draft: batch };
    select.disabled = true;
    next.href = page.link("capture", { collectionId: batch.collectionId });
    next.hidden = false;
  }

  async function load(confirmation?: { reuseId: string; text: string }): Promise<void> {
    request?.abort();
    const view = new AbortController();
    request = view;
    const readSignal = AbortSignal.any([signal, view.signal]);
    const wanted = selection;
    notice.textContent = "正在核对获准计划和原用途权限…";
    page.audio.stop();
    choices.replaceChildren();
    try {
      const batch = await readDraft(workspace, readSignal);
      if (!current(view)) return;
      if (batch && batch.consentId !== voiceConsent)
        throw new VoiceError("合成用途同意已变更，请重新核对。", 403);
      if (wanted?.draft && batch?.collectionId !== wanted.draft.collectionId) {
        next.hidden = true;
        throw new VoiceError("当前采集批次已变化，请从录制入口重新核对。", 409);
      }
      if (batch && wanted?.planId && batch.collectionPlanVersionId !== wanted.planId)
        throw new VoiceError("已有草稿采用另一采集计划，请从录制入口核对原录音。", 409);
      if (batch) showDraft(batch);
      const selected = batch?.collectionPlanVersionId ?? (wanted ? wanted.planId : recommendedPlan);
      const directory = await readReuseDirectory(workspace, selected, readSignal);
      if (!current(view)) return;
      if (directory.consentId !== voiceConsent)
        throw new VoiceError("合成用途同意已变更，请重新核对。", 403);
      const captured = batch ? await readCurrentReuses(workspace, batch, readSignal) : [];
      if (!current(view)) return;
      const planId = directory.planVersionId;
      if (!batch) selection = { planId };
      label.hidden = directory.plans.length <= 1;
      select.replaceChildren(
        new Option("请选择计划", ""),
        ...directory.plans.map((plan) => new Option(plan.title, plan.versionId)),
      );
      select.value = planId ?? "";
      select.disabled = Boolean(batch) || working;
      const reused = new Set(captured.map((entry) => entry.itemId));
      const filled = new Set(batch?.confirmedItemIds ?? []);
      const candidates = directory.candidates.filter(
        (item) => !reused.has(item.itemId) && !filled.has(item.itemId),
      );
      notice.textContent = !directory.plans.length
        ? "当前没有可用于复用的获准采集计划。"
        : !planId
          ? "先选择采集计划。"
          : !candidates.length
            ? "当前没有符合此计划且有权读取的未使用识别录音。"
            : "";
      if (planId) for (const item of candidates) choices.append(candidateRow(item, planId, view));
      if (confirmation && captured.some((entry) => entry.reuseId === confirmation.reuseId))
        notice.textContent = `已确认复用「${confirmation.text}」，并通过声线采集质量检查。`;
    } catch (error) {
      if (!current(view)) return;
      notice.textContent = message(error);
      choices.append(action("重新核对识别录音", () => void load()));
    }
  }

  function candidateRow(item: Candidate, planId: string, view: AbortController): HTMLElement {
    const row = node("article", undefined, "voice-sample");
    const caption = node("p", `录音 ${(item.durationMs / 1000).toFixed(1)} 秒`);
    const listen = action("试听这段识别原音", () => {
      if (current(view) && !working) page.audio.play(originalPath(item.recordingId), "识别原音");
    });
    const label = node("label", undefined, "voice-reuse-consent");
    const checkbox = node("input");
    checkbox.type = "checkbox";
    label.append(checkbox, "同意将这一段录音用于当前儿童的个人声线");
    const resultMessage = node("div");
    resultMessage.setAttribute("role", "status");
    const submit = action(
      "确认复用并检查质量",
      (control) => {
        const selected = selection;
        if (!checkbox.checked || working || !current(view) || selected?.planId !== planId) return;
        working = true;
        select.disabled = true;
        void page
          .run(async () => {
            try {
              page.audio.stop();
              const target =
                selected.draft ??
                (await createDraft(
                  workspace,
                  planId,
                  voiceConsent,
                  operation(`draft/${planId}`),
                  signal,
                ));
              if (!current(view)) return;
              showDraft(target);
              const response = await confirmReuse(
                workspace,
                target,
                item,
                operation(
                  `reuse/${target.collectionId}/${target.revision}/${item.sourceSampleId}/${item.itemId}`,
                ),
                signal,
              );
              if (!current(view)) return;
              checkbox.checked = false;
              if (response.confirmed) {
                await load({ reuseId: response.sample.reuseId, text: item.text });
              } else if (
                response.sample.quality.status === "rejected" &&
                response.collectionRevision === target.revision
              ) {
                const reasons = node("ul");
                for (const reason of response.sample.quality.reasons)
                  reasons.append(node("li", reason));
                resultMessage.replaceChildren(
                  node("p", "这段录音未通过当前声线计划的质量检查，可重新录制。"),
                  reasons,
                );
              } else {
                await load();
              }
            } catch (error) {
              if (!current(view)) return;
              resultMessage.textContent = message(error);
              if (error instanceof VoiceError && error.status === 409)
                resultMessage.append(action("重新核对识别录音", () => void load()));
            }
          }, control)
          .finally(() => {
            working = false;
            control.disabled = !checkbox.checked;
            select.disabled = Boolean(selection?.draft);
          });
      },
      true,
    );
    submit.disabled = true;
    checkbox.addEventListener("change", () => {
      submit.disabled = !checkbox.checked;
    });
    row.append(node("h3", item.text), caption, listen, label, submit, resultMessage);
    return row;
  }

  select.addEventListener("change", () => {
    if (working) return;
    selection = { planId: select.value || null };
    void load();
  });
  const interrupt = () => {
    request?.abort();
    page.audio.stop();
    choices.replaceChildren();
  };
  section.addEventListener("toggle", () => {
    if (section.open && !document.hidden) void load();
    else interrupt();
  });
  page.onInterrupt(interrupt);
  document.addEventListener(
    "visibilitychange",
    () => {
      if (!document.hidden && section.open) void load();
    },
    { signal },
  );
  return section;
}
