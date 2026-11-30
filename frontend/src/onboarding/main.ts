import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "./styles.css";
import { openAvatarPicker, releaseAvatarSelection } from "../avatars/index.ts";
import { isGender } from "./contracts.ts";
import {
  OnboardingFlow,
  recoveredOperation,
  rememberOperation,
  storedOperation,
} from "./flow/transactions.ts";
import { validateProfile } from "./profile.ts";
import { contextReady, initialState, operationLocked } from "./state.ts";
import type { SelectedRole, Step } from "./state.ts";
import { focusTarget, render, renderFieldErrors, updateConsentButton } from "./view.ts";
import { accountLink, returningToChildren } from "./views/components.ts";

const state = initialState();
let modalReturn = "#step-title";
let modalScroll = 0;
let celebrationPlayed = false;
let pickerGeneration = 0;

function changed(focus?: string): void {
  const celebrate =
    state.step === 5 &&
    state.child !== null &&
    state.operation?.payload !== null &&
    !celebrationPlayed;
  render(state, celebrate);
  if (celebrate) celebrationPlayed = true;
  if (focus) focusTarget(focus);
}

const flow = new OnboardingFlow(state, changed);

function clearEditableOperation(): void {
  if (operationLocked(state)) return;
  if (state.operation) {
    state.operation = null;
    rememberOperation(null);
  }
  state.service = false;
  state.modelImprovement = false;
}

function go(step: Step): void {
  pickerGeneration += 1;
  state.step = step;
  state.notice = null;
  state.errors = [];
  state.modal = null;
  changed("#step-title");
  window.scrollTo({ top: 0 });
}

function navigate(url: string): void {
  if (state.navigating) return;
  state.navigating = true;
  changed();
  window.location.assign(url);
}

function profileNext(): void {
  if (state.step !== 3 || state.busy || operationLocked(state)) return;
  if (!contextReady(state) || !state.context?.rules || !state.serverTime) return;
  const result = validateProfile(state.draft, state.context.rules, state.serverTime);
  state.errors = result.errors;
  if (!result.profile) {
    state.notice = { message: "请检查标出的资料，已填写内容会保留。" };
    changed(`#${result.errors[0]?.field ?? "onboarding-notice"}`);
    return;
  }
  state.draft.nickname = result.profile.nickname;
  go(4);
}

async function submit(resume = false): Promise<void> {
  if (state.step !== 4 || state.busy || !state.context?.rules || !state.serverTime) return;
  if (resume) {
    const profile = state.operation?.payload?.profile;
    if (profile) await flow.submit(profile, true);
    return;
  }
  if (operationLocked(state) || !contextReady(state)) return;
  const result = validateProfile(state.draft, state.context.rules, state.serverTime);
  if (!result.profile) {
    state.step = 3;
    state.errors = result.errors;
    state.notice = { message: "请先完善儿童资料。" };
    changed(`#${result.errors[0]?.field ?? "onboarding-notice"}`);
    return;
  }
  if (!state.service || !state.verificationRef.trim()) return;
  await flow.submit({
    ...result.profile,
    ...(state.avatar?.kind === "builtin" ? { avatarAssetId: state.avatar.assetId } : {}),
  });
}

async function pickAvatar(): Promise<void> {
  if (state.step !== 3 || state.busy || operationLocked(state) || !contextReady(state)) return;
  const generation = ++pickerGeneration;
  const previous = state.avatar;
  const owner = state.session?.data.userId;
  const selected = await openAvatarPicker(previous, {
    allowPhoto: state.context?.photoStagingAllowed === true,
    notice:
      state.context?.dataOrigin === "synthetic"
        ? "当前为虚构资料测试，请使用插画或不含个人信息的测试图片。"
        : "照片先在本页预览，主动同意必要用途后才会上传处理。",
  });
  if (!selected) return;
  if (generation !== pickerGeneration || state.step !== 3 || owner !== state.session?.data.userId) {
    if (selected.previewUrl !== previous?.previewUrl) releaseAvatarSelection(selected);
    return;
  }
  clearEditableOperation();
  if (selected.previewUrl !== previous?.previewUrl) releaseAvatarSelection(previous);
  state.avatar = selected;
  changed('[data-action="avatar-edit"]');
}

function closeModal(): void {
  state.modal = null;
  changed(modalReturn);
  window.scrollTo({ top: modalScroll });
}

async function act(action: string): Promise<void> {
  if (action === "close-modal") {
    closeModal();
    return;
  }
  if (state.busy || state.navigating) return;
  switch (action) {
    case "start":
      if (state.step === 1) go(2);
      break;
    case "role-next":
      if (state.step !== 2 || !state.role) return;
      if (state.role !== "child") navigate(accountLink(state.role));
      else {
        go(3);
        if (state.access !== "ready") await flow.load();
      }
      break;
    case "back":
      if (operationLocked(state)) return;
      if (state.step === 2) go(1);
      else if (state.step === 3) go(2);
      else if (state.step === 4) go(3);
      break;
    case "profile-next":
      profileNext();
      break;
    case "avatar-edit":
      await pickAvatar();
      break;
    case "reload":
      await flow.load();
      break;
    case "submit":
      await submit();
      break;
    case "resume":
      await submit(true);
      break;
    case "check":
      await flow.check();
      break;
    case "decline":
      if (operationLocked(state)) return;
      clearEditableOperation();
      go(3);
      break;
    case "cancel":
      if (operationLocked(state)) return;
      modalReturn = '[data-action="cancel"]';
      modalScroll = window.scrollY;
      state.modal = { kind: "cancel" };
      changed();
      break;
    case "confirm-cancel":
      if (operationLocked(state)) return;
      clearEditableOperation();
      state.verificationRef = "";
      go(1);
      break;
    case "enter":
    case "return-children":
      if (action === "return-children" && !returningToChildren()) return;
      if (state.step === 5 && state.child && state.operation?.status === "completed") {
        rememberOperation(null);
        if (typeof BroadcastChannel !== "undefined") {
          const channel = new BroadcastChannel("shenban.child-context");
          channel.postMessage({ type: "child-selection", childId: state.child.childId });
          channel.close();
        }
        const path = action === "return-children" ? "/children" : "/";
        navigate(`${path}?childId=${encodeURIComponent(state.child.childId)}`);
      }
      break;
  }
}

document.addEventListener("click", (event) => {
  const target = event.target;
  if (!(target instanceof Element)) return;
  const control = target.closest<HTMLButtonElement>("button");
  if (!control || control.disabled || !control.closest("#onboarding-app")) return;
  if (control.dataset.action) {
    void act(control.dataset.action);
    return;
  }
  if (state.busy) return;
  const documentIndex = control.dataset.document;
  if (documentIndex !== undefined) {
    const index = Number(documentIndex);
    if (!Number.isInteger(index) || !state.context?.documents[index]) return;
    modalReturn = `[data-document="${index}"]`;
    state.modal = { kind: "document", index };
  } else {
    const feature = control.dataset.feature;
    if (feature !== "expression" && feature !== "training" && feature !== "story") return;
    modalReturn = `[data-feature="${feature}"]`;
    state.modal = { kind: "feature", feature };
  }
  modalScroll = window.scrollY;
  changed();
});

document.addEventListener(
  "cancel",
  (event) => {
    if (!(event.target instanceof HTMLDialogElement) || event.target.id !== "onboarding-dialog")
      return;
    event.preventDefault();
    closeModal();
  },
  true,
);

document.addEventListener("submit", (event) => {
  if (!(event.target instanceof HTMLFormElement) || !event.target.closest("#onboarding-app"))
    return;
  event.preventDefault();
  if (event.target.id === "profile-form") profileNext();
  if (event.target.id === "consent-form") void submit();
});

document.addEventListener("change", (event) => {
  const input = event.target;
  if (!(input instanceof HTMLInputElement) || state.busy || operationLocked(state)) return;
  if (input.name === "role" && state.step === 2) {
    const roles: readonly SelectedRole[] = ["child", "guardian", "therapist"];
    const role = roles.find((role) => role === input.value);
    if (!role) return;
    state.role = role;
    changed(`[name="role"][value="${role}"]`);
  }
  if (input.name === "ageMode" && (input.value === "birthDate" || input.value === "ageYears")) {
    clearEditableOperation();
    state.draft.ageMode = input.value;
    state.errors = [];
    changed(`[name="ageMode"][value="${input.value}"]`);
  }
  if (input.name === "service" || input.name === "modelImprovement") {
    if (state.operation) {
      state.operation = null;
      rememberOperation(null);
    }
    state[input.name] = input.checked;
    state.errors = state.errors.filter((error) => error.field !== input.name);
    renderFieldErrors(state);
    updateConsentButton(state);
  }
});

document.addEventListener("input", (event) => {
  const input = event.target;
  if (
    !(input instanceof HTMLInputElement || input instanceof HTMLSelectElement) ||
    state.busy ||
    operationLocked(state)
  )
    return;
  const name = input.name;
  if (name === "nickname" || name === "ageYears" || name === "birthDate") {
    clearEditableOperation();
    state.draft[name] = input.value;
  } else if (name === "gender" && isGender(input.value)) {
    clearEditableOperation();
    state.draft.gender = input.value;
  } else if (name === "verificationRef") {
    if (state.operation) {
      state.operation = null;
      rememberOperation(null);
    }
    state.verificationRef = input.value;
  } else return;
  state.errors = state.errors.filter((error) => error.field.replace(/^profile\./, "") !== name);
  renderFieldErrors(state);
  updateConsentButton(state);
});

for (const event of ["online", "offline"] as const) {
  window.addEventListener(event, () => {
    state.online = navigator.onLine;
    changed();
  });
}

window.addEventListener("beforeunload", (event) => {
  if (state.navigating || (state.step === 5 && state.child)) return;
  if (
    state.draft.nickname ||
    state.draft.ageYears ||
    state.draft.birthDate ||
    state.operation ||
    state.avatar
  ) {
    event.preventDefault();
    event.returnValue = "";
  }
});
window.addEventListener("pagehide", () => {
  pickerGeneration += 1;
  releaseAvatarSelection(state.avatar);
  state.avatar = null;
  flow.dispose();
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) {
    state.child = null;
    state.busy = null;
    if (state.operation) state.step = 4;
    void flow.load();
  }
});

const operationId = storedOperation();
const restoredRoles = new URLSearchParams(location.search).getAll("role");
const restoredRole = restoredRoles.length === 1 ? restoredRoles[0] : null;
if (restoredRole === "child" || restoredRole === "guardian" || restoredRole === "therapist") {
  state.role = restoredRole;
  state.step = restoredRole === "child" ? 3 : 2;
}
if (operationId) {
  state.operation = recoveredOperation(operationId);
  state.step = 4;
  state.role = "child";
}
changed();
if (operationId || restoredRole === "child") void flow.load();
