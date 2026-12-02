import type { ChildChoice } from "./access.ts";
import type { RecognitionProfile } from "./api.ts";

function element<T extends HTMLElement>(id: string): T {
  const node = document.getElementById(`profile-${id}`);
  if (!node) throw new Error(`语音档案缺少控件 ${id}`);
  return node as T;
}

export const controls = {
  back: element<HTMLAnchorElement>("back"),
  picker: element("picker"),
  children: element<HTMLSelectElement>("child"),
  content: element("content"),
  status: element("status"),
  facts: element("facts"),
  versionRow: element("version-row"),
  version: element("version"),
  model: element<HTMLDetailsElement>("model"),
  modelId: element("model-id"),
  activeRow: element("active-row"),
  activeVersion: element("active-version"),
  samplesRow: element("samples-row"),
  samples: element("samples"),
  verifiedRow: element("verified-row"),
  verified: element<HTMLTimeElement>("verified"),
  reason: element("reason"),
  collect: element<HTMLAnchorElement>("collect"),
  adapt: element<HTMLAnchorElement>("adapt"),
  privacy: element<HTMLAnchorElement>("privacy"),
  toggle: element<HTMLButtonElement>("toggle"),
  stop: element<HTMLButtonElement>("stop"),
  feedback: element("feedback"),
  message: element("message"),
  reload: element<HTMLButtonElement>("reload"),
  retryToggle: element<HTMLButtonElement>("retry-toggle"),
  signIn: element("sign-in"),
  nav: element("nav"),
  manageChildren: element<HTMLAnchorElement>("children"),
  records: element<HTMLAnchorElement>("records"),
  family: element<HTMLAnchorElement>("family"),
  dialog: element<HTMLDialogElement>("dialog"),
  dialogTitle: element("dialog-title"),
  dialogDescription: element("dialog-description"),
  cancel: element<HTMLButtonElement>("cancel"),
  confirm: element<HTMLButtonElement>("confirm"),
};

const dates = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });

export function showChildren(choices: readonly ChildChoice[], current: string | null): void {
  const prompt = new Option("请选择儿童", "");
  prompt.disabled = true;
  controls.children.replaceChildren(
    prompt,
    ...choices.map(({ childId, nickname }) => {
      const label = childId === current ? `当前儿童 · ${nickname}` : nickname;
      return new Option(label, childId);
    }),
  );
  controls.children.value = choices.some(({ childId }) => childId === current)
    ? (current ?? "")
    : "";
  controls.picker.hidden = choices.length === 0;
}

export function profileStatus(profile: RecognitionProfile | null): string {
  if (!profile) return "暂无已核验档案";
  if (profile.active) return "已启用";
  if (profile.status === "revoked") return "适配授权已失效";
  if (profile.status === "disabled") return "已停用";
  return profile.canEnable ? "候选待启用" : "候选暂不可用";
}

export function canEnable(profile: RecognitionProfile | null): boolean {
  return !!profile && !profile.active && profile.status !== "revoked" && profile.canEnable;
}

export function showProfile(profile: RecognitionProfile | null | undefined, locked: boolean): void {
  controls.content.hidden = profile === undefined;
  const status = profile === undefined ? "" : profileStatus(profile);
  if (controls.status.textContent !== status) controls.status.textContent = status;
  controls.status.dataset.active = String(profile?.active === true);
  const candidate = profile?.status === "revoked" ? null : profile;
  const older = profile && !profile.active ? profile.activeVersion : null;
  controls.facts.hidden = !candidate && older === null;
  controls.versionRow.hidden =
    controls.samplesRow.hidden =
    controls.verifiedRow.hidden =
      !candidate;
  controls.activeRow.hidden = older === null;
  controls.version.textContent = candidate ? `v${candidate.version}` : "";
  controls.modelId.textContent = candidate?.modelVersionId ?? "";
  if (!candidate) controls.model.open = false;
  controls.activeVersion.textContent = older === null ? "" : `v${older}（较早版本）`;
  controls.samples.textContent = candidate ? `${candidate.sourceSampleIds.length} 条` : "";
  controls.verified.dateTime = candidate?.verifiedAt ?? "";
  controls.verified.textContent = candidate ? dates.format(new Date(candidate.verifiedAt)) : "";
  controls.reason.textContent = profile?.unavailableReason ?? "";
  controls.reason.hidden = !controls.reason.textContent;

  const enable = canEnable(profile ?? null);
  const disable = profile?.activeVersion != null;
  controls.toggle.hidden = !enable && !disable;
  controls.toggle.dataset.active = String(enable);
  controls.toggle.disabled = locked;
  controls.toggle.textContent = enable ? "启用档案" : "停用档案";
  controls.stop.hidden = !enable || !disable;
  controls.stop.disabled = locked;
}
