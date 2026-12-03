import { createConsent, readConsentContext, revokeConsent } from "../consents/api.ts";
import type { ConsentContext } from "../consents/contracts.ts";
import { voicePrivacyEntryPath } from "../guardian-home/routes.ts";
import { readDirectory, toggle, VoiceError } from "./api.ts";
import { purpose } from "./contracts.ts";
import { reuseSection } from "./reuse.ts";
import type { Voice } from "./contracts.ts";
import { anchor, field, node, panel } from "./ui.ts";
import type { Page } from "./ui.ts";

function consentPanel(page: Page, context: ConsentContext): HTMLElement {
  const section = panel("个人声线用途同意");
  const current = context.currentConsent;
  section.append(
    node("p", current ? `适用政策版本 ${current.policyVersion}` : "当前没有有效的合成用途同意。"),
  );
  if (current?.expiresAt) {
    section.append(node("p", `到期时间 ${new Date(current.expiresAt).toLocaleString("zh-CN")}`));
  }
  if (context.documents.length) {
    const documents = node("details");
    documents.append(node("summary", "查看采集范围、处理及保留政策"));
    for (const document of context.documents) {
      documents.append(node("h3", document.title), node("p", document.text, "voice-policy"));
    }
    section.append(documents);
  }
  const form = node("form", undefined, "voice-form");
  const csrf = page.workspace.session.csrfToken;
  if (current) {
    const reason = field(form, "撤回原因", false, 2000);
    let operation: { reason: string; key: string } | undefined;
    const remove = node("button", "撤回合成用途", "voice-action");
    form.append(remove);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      void page.run(async () => {
        const value = reason.value.trim().normalize("NFC");
        if (!value) throw new VoiceError("请填写撤回原因。", 422);
        if (operation?.reason !== value) operation = { reason: value, key: crypto.randomUUID() };
        await revokeConsent(
          current.consentId,
          value,
          current.revision,
          operation.key,
          csrf,
          page.signal,
        );
        location.reload();
      }, remove);
    });
  } else if (context.available && context.policyVersion) {
    const version = context.policyVersion;
    const reference = field(form, "受信核验提供的一次性同意凭证", true, 256);
    let key = crypto.randomUUID();
    reference.addEventListener("input", () => {
      key = crypto.randomUUID();
    });
    const allow = node("button", "核验并同意用于个人声线", "voice-primary");
    form.append(allow);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      void page.run(async () => {
        await createConsent(
          page.workspace.childId,
          {
            purpose,
            policyVersion: version,
            evidenceRef: reference.value.trim(),
          },
          key,
          csrf,
          page.signal,
        );
        reference.value = "";
        location.reload();
      }, allow);
    });
  } else {
    form.append(node("p", context.reason ?? "当前尚无可用的本人及监护同意核验流程。"));
  }
  section.append(form);
  return section;
}

export function guardianControls(page: Page, voice: Voice): HTMLElement | null {
  if (voice.kind !== "personal" || (voice.status !== "ready" && !voice.enabled)) return null;
  const details = node("details");
  const enabled = !voice.enabled;
  const label = enabled ? "监护人启用此声线" : "监护人停用此声线";
  details.append(node("summary", label));
  const form = node("form", undefined, "voice-form");
  const caption =
    page.workspace.dataOrigin === "real" ? "受信监护渠道签发的短期核验凭证" : "本机一次性核验凭证";
  const credential = field(form, caption, true);
  const submit = node("button", enabled ? "核验并启用" : "核验并停用", "voice-action");
  form.append(submit);
  details.append(form);
  details.addEventListener("toggle", () => {
    if (!details.open) credential.value = "";
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void page.run(async () => {
      const value = credential.value;
      credential.value = "";
      await toggle(page.workspace, voice, value, enabled, page.signal);
      location.reload();
    }, submit);
  });
  page.onInterrupt(() => {
    credential.value = "";
  });
  return details;
}

export async function renderIntro(page: Page): Promise<void> {
  const directory = await readDirectory(page.workspace, page.signal);
  page.signal.throwIfAborted();
  const hero = node("section", undefined, "voice-hero");
  const image = node("img");
  image.src = "/assets/brand/companion.png";
  image.alt = "";
  image.width = 1536;
  image.height = 1024;
  hero.append(
    node("h2", "建立本人的播报声线"),
    node(
      "p",
      "采集你本人的声音，用于朗读你确认过的话。识别档案用来把你说的话转成文字，两项用途分别授权。",
    ),
    image,
  );
  page.data.append(hero);

  const steps = panel("采集与生成");
  const list = node("ol", undefined, "voice-steps");
  for (const step of ["按获准计划跟读并确认录音", "生成声线并验证安全", "监护人核验后启用"]) {
    list.append(node("li", step));
  }
  steps.append(list);
  steps.append(reuseSection(page, directory.consentId, directory.collectionPlanVersionId));
  if (directory.collectionUnavailableReason)
    steps.append(node("p", directory.collectionUnavailableReason));
  page.data.append(steps);

  const profiles = directory.canManage ? panel("个人声线管理") : null;
  if (profiles) {
    const child = page.workspace.childId;
    const source = page.origin.startsWith("/?") ? "C01" : "F01";
    for (const voice of directory.voices) {
      if (voice.kind !== "personal") continue;
      profiles.append(
        node("h3", `版本 ${voice.version}`),
        node("p", voice.disabledReason ?? (voice.enabled ? "已启用" : "已停用")),
      );
      const controls = guardianControls(page, voice);
      if (controls) profiles.append(controls);
      const deletion = anchor(
        "查看此版本的删除影响",
        voicePrivacyEntryPath(child, source, voice.versionId),
      );
      deletion.setAttribute("aria-label", `查看个人声线版本 ${voice.version} 的删除影响`);
      profiles.append(deletion);
    }
    profiles.append(anchor("查看全部个人声线资料的删除影响", voicePrivacyEntryPath(child, source)));
    page.data.append(profiles);
  } else if (!directory.consentId) {
    page.data.append(
      node("p", "录制专属声音需要你的同意，也需要监护人在自己的账号中完成用途核验。"),
    );
  }

  const actions = node("nav", undefined, "voice-actions");
  actions.setAttribute("aria-label", "个人声线操作");
  if (directory.collectionAvailable) {
    actions.append(anchor("开始或继续录制", page.link("capture"), true));
  } else {
    const disabled = node("button", "录制暂不可用", "voice-primary");
    disabled.disabled = true;
    actions.append(disabled);
  }
  if (directory.consentId) actions.append(anchor("查看录音和生成状态", page.link("review")));
  actions.append(
    anchor("选择播报声音", page.link("selection")),
    anchor("返回对话或伙伴", page.origin),
  );
  page.data.append(actions);
  if (profiles) {
    const { data } = await readConsentContext(page.workspace.childId, purpose, page.signal);
    page.signal.throwIfAborted();
    if (data.dataOrigin !== page.workspace.dataOrigin)
      throw new VoiceError("儿童授权来源已变更。", 403);
    profiles.before(consentPanel(page, data));
  }
}
