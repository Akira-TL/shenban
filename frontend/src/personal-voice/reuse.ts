import { createDraft, readDraft, VoiceError } from "./api.ts";
import type { Collection } from "./contracts.ts";
import { confirmReuse, originalPath, readReuseDirectory, readReuses } from "./reuse-api.ts";
import type { Candidate, ReusedSample } from "./reuse-api.ts";
import { action, anchor, audioState, message, node } from "./ui.ts";
import type { Page } from "./ui.ts";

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
  if (!consentId || page.workspace.dataOrigin !== "synthetic") {
    section.append(
      node(
        "p",
        consentId
          ? "当前复用只开放给获准的合成资料工作区。"
          : "请先完成本人及监护人的独立合成用途核验。",
      ),
      fresh,
    );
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
  let fetched = false;
  let readGeneration = 0;
  let draft: Collection | undefined;
  let planId: string | null = null;
  let working = false;
  const keys = new Map<string, string>();
  const operation = (identity: string) => {
    const key = keys.get(identity) ?? crypto.randomUUID();
    keys.set(identity, key);
    return key;
  };

  async function load(selected: string | null): Promise<readonly ReusedSample[] | null> {
    const generation = ++readGeneration;
    notice.textContent = "正在核对获准计划和原用途权限…";
    page.audio.stop();
    choices.replaceChildren();
    try {
      draft = await readDraft(workspace, signal);
      const directory = await readReuseDirectory(
        workspace,
        draft?.collectionPlanVersionId ?? selected,
        signal,
      );
      if (signal.aborted || generation !== readGeneration || !section.open) return null;
      if (directory.consentId !== voiceConsent)
        throw new VoiceError("合成用途同意已变更，请重新核对。", 403);
      planId = directory.planVersionId;
      label.hidden = directory.plans.length <= 1;
      select.replaceChildren(
        new Option("请选择计划", ""),
        ...directory.plans.map((plan) => new Option(plan.title, plan.versionId)),
      );
      select.value = planId ?? "";
      select.disabled = Boolean(draft);
      const captured = draft ? await readReuses(workspace, draft, signal) : null;
      if (signal.aborted || generation !== readGeneration || !section.open) return null;
      if (draft && captured) draft = { ...draft, revision: captured.revision };
      const reused = new Set(captured?.samples.map((entry) => entry.itemId));
      const filled = new Set(draft?.confirmedItemIds ?? []);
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
      for (const item of candidates) choices.append(candidateRow(item));
      if (draft) {
        next.href = page.link("capture", { collectionId: draft.collectionId });
        next.hidden = false;
      }
      return captured?.samples ?? [];
    } catch (error) {
      if (signal.aborted || generation !== readGeneration || !section.open) return null;
      notice.textContent = message(error);
      choices.append(
        action("重新核对识别录音", () => {
          void load(selected);
        }),
      );
      return null;
    }
  }

  function candidateRow(item: Candidate): HTMLElement {
    const row = node("article", undefined, "voice-sample");
    const caption = node("p", `录音 ${(item.durationMs / 1000).toFixed(1)} 秒`);
    const listen = action("试听这段识别原音", () =>
      page.audio.play(originalPath(item.recordingId), "识别原音"),
    );
    const label = node("label", undefined, "voice-reuse-consent");
    const checkbox = node("input");
    checkbox.type = "checkbox";
    label.append(checkbox, "同意将这一段录音用于当前儿童的个人声线");
    const resultMessage = node("div");
    resultMessage.setAttribute("role", "status");
    const submit = action(
      "确认复用并检查质量",
      (control) => {
        const selectedPlan = planId;
        if (!checkbox.checked || !selectedPlan || working) return;
        working = true;
        void page
          .run(async () => {
            page.audio.stop();
            draft ??= await createDraft(
              workspace,
              selectedPlan,
              voiceConsent,
              operation(`draft/${selectedPlan}`),
              signal,
            );
            const batch = draft;
            const response = await confirmReuse(
              workspace,
              batch,
              item,
              operation(
                `reuse/${batch.collectionId}/${batch.revision}/${item.sourceSampleId}/${item.itemId}`,
              ),
              signal,
            );
            draft = { ...batch, revision: response.collectionRevision };
            checkbox.checked = false;
            next.href = page.link("capture", { collectionId: batch.collectionId });
            next.hidden = false;
            if (response.confirmed) {
              const current = await load(selectedPlan);
              if (current?.some((entry) => entry.reuseId === response.sample.reuseId))
                notice.textContent = `已确认复用「${item.text}」，并通过声线采集质量检查。`;
            } else if (response.sample.quality.status === "rejected") {
              const reasons = node("ul");
              for (const reason of response.sample.quality.reasons)
                reasons.append(node("li", reason));
              resultMessage.replaceChildren(
                node("p", "这段录音未通过当前声线计划的质量检查，可重新录制。"),
                reasons,
              );
            } else {
              resultMessage.textContent = "这段复用关联已变化，请重新核对批次。";
            }
          }, control)
          .finally(() => {
            working = false;
            control.disabled = !checkbox.checked;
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
    if (!working) void load(select.value || null);
  });
  section.addEventListener("toggle", () => {
    if (!section.open) {
      readGeneration++;
      page.audio.stop();
      for (const control of choices.querySelectorAll<HTMLInputElement>("input[type=checkbox]"))
        control.checked = false;
      fetched = false;
    } else if (!fetched) {
      fetched = true;
      void load(recommendedPlan);
    }
  });
  return section;
}
