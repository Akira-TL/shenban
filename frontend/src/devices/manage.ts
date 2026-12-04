import { isUuid } from "../grants/api/primitives.ts";
import {
  DeviceError,
  deviceContext,
  message,
  sameBinding,
  sessionRemaining,
  type DeviceApi,
  type VerifiedContext,
} from "./api.ts";
import {
  finished,
  type Binding,
  type BindingState,
  type FirmwareChoice,
  type Operation,
  type PhysicalAction,
  type Setting,
} from "./contracts.ts";
import { create, element, resetTimer, searchLink, signalText } from "./dom.ts";

const summary = element("binding-summary", "section");
const details = element("binding-details", "section");
const messageLine = element("binding-message", "p");
const reload = element("binding-reload", "button");
const reconnect = element("binding-reconnect", "a");
const signIn = element("binding-sign-in", "a");
const connectionLine = element("binding-connection", "p");
const controls = element("controls-section", "section");
const volume = element("device-volume", "input");
const volumeValue = element("volume-readout", "output");
const noise = element("device-noise", "input");
const latency = element("device-latency", "input");
const info = element("device-information", "dl");
const firmwareTarget = element("firmware-target", "select");
const upgrade = element("firmware-upgrade", "button");
const unbind = element("binding-unbind", "button");
const operationCard = element("operation-card", "section");
const operationText = element("operation-message", "p");
const operationRead = element("operation-read", "button");
const progress = element("operation-progress", "progress");
const recovery = element("firmware-recover", "button");
const instructions = element("recovery-instructions", "p");
const guardian = element("guardian-dialog", "dialog");
const credential = element("guardian-credential", "input");
const guardianDescription = element("guardian-description", "p");
const guardianError = element("guardian-error", "p");
const guardianConfirm = element("guardian-confirm", "button");
const guardianCancel = element("guardian-cancel", "button");

const labels: Record<Operation["kind"], string> = {
  command: "参数调整",
  unbind: "解绑",
  upgrade: "升级",
  recover: "恢复",
};
const statuses: Record<Operation["status"], string> = {
  queued: "已提交，等待设备回执。",
  sent: "已发送，等待设备确认。",
  unknown: "结果未知，请核对设备回读。",
  acknowledged: "已收到设备确认。",
  read_back: "已回读设备的当前参数。",
  failed: "设备报告该操作未生效。",
  updating: "设备正在更新，请保持供电和连接。",
  verifying: "设备正在验证安装结果。",
  recovery_required: "设备需要恢复，请按实际恢复说明操作。",
  succeeded: "已收到设备完成回执。",
  recovering: "设备正在恢复，请保持供电。",
  recovered: "已收到设备恢复验证回执。",
};

interface Intent {
  action: PhysicalAction;
  release: FirmwareChoice | null;
  upgradeJobId: string | null;
  bindingRevision: number;
}
interface Pending {
  kind: Operation["kind"];
  id: string | null;
  previousId: string | null;
}

class ManagementPage {
  private controller: AbortController | null = null;
  private context: VerifiedContext | null = null;
  private snapshot: BindingState | null = null;
  private childId: string | null = null;
  private nickname = "";
  private guardianControls = false;
  private timer: number | undefined;
  private volumeTimer: number | undefined;
  private expiryTimer: number | undefined;
  private observed: Operation | null = null;
  private pending: Pending | null = null;
  private intent: Intent | null = null;
  private busy = false;
  private reading = false;

  reset(): void {
    this.controller?.abort();
    this.controller = null;
    this.context = this.snapshot = this.childId = null;
    this.nickname = "";
    this.guardianControls = false;
    this.timer = resetTimer(this.timer);
    this.volumeTimer = resetTimer(this.volumeTimer);
    this.expiryTimer = resetTimer(this.expiryTimer);
    this.observed = this.pending = this.intent = null;
    this.busy = this.reading = false;
    if (guardian.open) guardian.close();
    credential.value = "";
    summary.hidden = details.hidden = controls.hidden = operationCard.hidden = true;
    reload.hidden = reconnect.hidden = signIn.hidden = true;
    info.replaceChildren();
  }

  async load(): Promise<void> {
    this.reset();
    messageLine.textContent = "正在核对设备与当前儿童…";
    const controller = new AbortController();
    this.controller = controller;
    try {
      const query = new URLSearchParams(location.search);
      const bindingId = query.get("bindingId"),
        childId = query.get("childId");
      if (
        query.getAll("bindingId").length !== 1 ||
        query.getAll("childId").length > 1 ||
        !isUuid(bindingId) ||
        (childId !== null && !isUuid(childId))
      ) {
        throw new DeviceError("请选择一个已绑定的设备。", 422);
      }
      const context = await deviceContext(controller.signal);
      if (controller.signal.aborted) return;
      this.expiryTimer = window.setTimeout(
        () =>
          this.showError(new DeviceError("会话已到期，请重新验证监护会话。", 401), "会话已到期。"),
        sessionRemaining(context),
      );
      const state = await context.api.binding(bindingId);
      const actual = childId ?? context.childId ?? state.binding.childId;
      if (
        !sameBinding(state.binding, bindingId, actual) ||
        (context.childId && context.childId !== actual)
      ) {
        throw new DeviceError("当前儿童工作区与设备归属不一致。", 403);
      }
      const workspace = await context.api.workspace(actual);
      if (controller.signal.aborted) return;
      if (workspace.childId !== actual) throw new DeviceError("无法核对当前设备的儿童归属。", 403);
      this.context = context;
      this.childId = actual;
      this.nickname = workspace.nickname;
      this.guardianControls = workspace.guardianControls;
      element("device-back", "a").href = reconnect.href = searchLink(actual);
      this.apply(state);
      this.schedule();
    } catch (error: unknown) {
      if (!controller.signal.aborted) this.showError(error, "暂时无法核对设备状态。");
    }
  }

  private schedule(): void {
    this.timer = resetTimer(this.timer);
    if (this.context && !document.hidden)
      this.timer = window.setTimeout(
        () => void this.refresh(),
        this.observed && !finished(this.observed.status) ? 2000 : 7000,
      );
  }

  async refresh(): Promise<void> {
    const context = this.context,
      state = this.snapshot;
    if (!context || !state) {
      await this.load();
      return;
    }
    if (this.reading || this.busy || guardian.open) {
      this.schedule();
      return;
    }
    this.reading = true;
    const binding = state.binding;
    try {
      const active =
        this.observed && !finished(this.observed.status) ? this.observed : state.activeOperation;
      const pending = this.pending;
      const target =
        active ?? (pending?.id ? { kind: pending.kind, operationId: pending.id } : null);
      if (target) {
        try {
          const status = await context.api.status(binding, target.kind, target.operationId);
          if (this.context !== context) return;
          if (status.operationId !== target.operationId || status.kind !== target.kind) {
            throw new DeviceError("原设备操作的回执范围不一致。");
          }
          this.observed = status;
          this.pending = null;
        } catch (error: unknown) {
          if (!(error instanceof DeviceError && (error.status === 404 || error.status >= 500)))
            throw error;
        }
      }
      const data = await context.api.binding(binding.bindingId);
      if (this.context !== context || !this.childId) return;
      if (!sameBinding(data.binding, binding.bindingId, this.childId))
        throw new DeviceError("设备归属已有变化。", 403);
      if (data.binding.revision < binding.revision) {
        this.renderOperation();
        return;
      }
      this.apply(data);
    } catch (error: unknown) {
      if (this.context === context) this.showError(error, "设备或操作状态未知，请重新读取。");
    } finally {
      if (this.context === context) {
        this.reading = false;
        this.renderControls();
        this.schedule();
      }
    }
  }

  private apply(state: BindingState, readOperation = true): void {
    this.snapshot = state;
    const reported = readOperation ? (state.activeOperation ?? state.latestOperation) : null;
    const activeUnbind = this.activeUnbind;
    if (
      reported &&
      (!activeUnbind ||
        (reported.kind === "unbind" && reported.operationId === activeUnbind.operationId)) &&
      (!this.pending ||
        (reported.kind === this.pending.kind &&
          reported.operationId !== this.pending.previousId &&
          (!this.pending.id || reported.operationId === this.pending.id)))
    ) {
      this.observed = reported;
      this.pending = null;
    }
    const device = state.binding;
    const text = state.telemetry;
    const isConnected = state.connection === "connected";
    summary.hidden = details.hidden = false;
    element("binding-title", "h2").textContent = device.name;
    element("binding-child", "p").textContent = this.nickname;
    connectionLine.dataset.connection = state.connection;
    connectionLine.textContent =
      device.status === "unbound"
        ? "已解绑"
        : device.status === "unbinding"
          ? "解绑结果待核对"
          : isConnected
            ? "已连接"
            : state.connection === "disconnected"
              ? "设备已断开"
              : "连接状态未知";
    const power =
      text?.batteryPercent === null || text?.batteryPercent === undefined
        ? "电量未读取"
        : `电量 ${text.batteryPercent}%`;
    element("binding-telemetry", "p").textContent = text
      ? `${isConnected ? "" : "上次读数 · "}${power} · ${signalText(text.signalDbm)}`
      : "暂无可核验的设备读数。";
    info.replaceChildren();
    for (const [label, value] of [
      ["标识尾号", device.identifierSuffix],
      ["型号", device.modelId],
      ["协议版本", device.protocolVersion],
    ])
      info.append(create("dt", label), create("dd", value));
    reload.hidden = false;
    signIn.hidden = true;
    reconnect.hidden =
      isConnected ||
      device.status === "unbinding" ||
      state.activeOperation !== null ||
      this.activeUnbind !== null;
    messageLine.textContent = this.pending
      ? "提交结果未知，请核对原操作。"
      : device.status === "unbound"
        ? "需要重新配对才能使用该设备。"
        : !isConnected
          ? "外接设备传输当前受限。需要时请主动选择手机播放。"
          : "";
    this.renderControls();
    this.renderOperation();
  }

  private get activeUnbind(): Operation | null {
    const operation = this.observed;
    return operation?.kind === "unbind" && !finished(operation.status) ? operation : null;
  }

  private get canAdjust(): boolean {
    const state = this.snapshot;
    return (
      !!state &&
      state.binding.status === "bound" &&
      state.connection === "connected" &&
      state.telemetry !== null &&
      !state.activeOperation &&
      !this.activeUnbind &&
      !this.busy &&
      !this.reading &&
      !this.pending &&
      !guardian.open
    );
  }

  private renderControls(): void {
    const state = this.snapshot;
    if (!state) return;
    const capabilities = state.binding.capabilities;
    const telemetry = state.telemetry;
    const limits = capabilities.volume;
    controls.hidden = !limits && !capabilities.noise && !capabilities.latency;
    element("volume-row", "label").hidden = limits === null;
    if (limits) {
      volume.min = String(limits.minimum);
      volume.max = String(limits.maximum);
      volume.step = String(limits.step ?? 1);
      if (telemetry?.volume !== null && telemetry?.volume !== undefined)
        volume.value = String(telemetry.volume);
    }
    volume.hidden = telemetry?.volume == null;
    volume.disabled =
      !this.canAdjust || telemetry?.volume == null || limits?.minimum === limits?.maximum;
    volumeValue.value = telemetry?.volume == null ? "未读取" : `${telemetry.volume}%`;
    for (const [kind, input] of [
      ["noise", noise],
      ["latency", latency],
    ] as const) {
      const actual = telemetry?.[kind];
      element(`${kind}-row`, "label").hidden = !capabilities[kind];
      element(`${kind}-readout`, "span").textContent =
        actual == null ? "未读取" : actual ? "开启" : "关闭";
      input.checked = actual === true;
      input.hidden = actual == null;
      input.disabled = !this.canAdjust || actual == null;
    }
    const selected = firmwareTarget.value;
    firmwareTarget.replaceChildren(
      ...state.firmwareChoices.map(
        (item) => new Option(item.firmwareVersionId, item.firmwareVersionId),
      ),
    );
    if (state.firmwareChoices.some((item) => item.firmwareVersionId === selected))
      firmwareTarget.value = selected;
    element("firmware-panel", "details").hidden = !capabilities.firmware;
    element("firmware-current", "p").textContent =
      `当前版本 ${telemetry?.firmwareVersionId ?? "未读取"}`;
    element("firmware-picker", "label").hidden = state.firmwareChoices.length === 0;
    upgrade.hidden = !this.guardianControls || state.firmwareChoices.length === 0;
    this.renderFirmwareChoice();
    unbind.hidden = !this.guardianControls || state.binding.status !== "bound";
    unbind.disabled =
      this.busy ||
      this.reading ||
      this.pending !== null ||
      state.activeOperation !== null ||
      this.activeUnbind !== null;
  }

  renderFirmwareChoice(): void {
    const state = this.snapshot;
    const selected = state?.firmwareChoices.find(
      (item) => item.firmwareVersionId === firmwareTarget.value,
    );
    const battery = state?.telemetry?.batteryPercent;
    upgrade.disabled =
      !this.canAdjust || !selected || battery == null || battery < selected.minimumBatteryPercent;
    element("firmware-note", "p").textContent = selected
      ? `升级至少需要 ${selected.minimumBatteryPercent}% 的设备电量。请在升级期间保持供电和连接。`
      : "当前没有符合设备版本和状态的升级。";
  }

  private renderOperation(): void {
    const current = this.observed;
    operationCard.hidden = !current && !this.pending;
    if (!current || this.pending) {
      if (this.pending) operationText.textContent = "设备操作结果待核对。";
      progress.hidden = instructions.hidden = recovery.hidden = true;
      operationRead.hidden = !this.pending;
      return;
    }
    let value = "";
    if (current.actualValue !== null)
      value =
        typeof current.actualValue === "boolean"
          ? current.actualValue
            ? "开启"
            : "关闭"
          : `${current.actualValue}%`;
    const telemetry = this.snapshot?.telemetry;
    const parameter = current.commandType === "set_volume" ? "volume" : current.commandType;
    const matchesCurrent =
      current.kind === "command" &&
      (current.status === "acknowledged" || current.status === "read_back") &&
      this.snapshot?.connection === "connected" &&
      telemetry != null &&
      parameter !== null &&
      telemetry.deviceRevision === current.deviceRevision &&
      telemetry[parameter] === current.actualValue;
    const detail = value ? ` ${matchesCurrent ? "当前设备值" : "本次回执记录值"} ${value}。` : "";
    let status = statuses[current.status];
    if (current.kind === "unbind" && current.status === "queued") {
      const bindingStatus = this.snapshot?.binding.status;
      if (bindingStatus === "bound") status = "已受理，等待核对外设停录或停播回执。";
      if (bindingStatus === "unbinding") status = "等待核对设备凭据清除回执。";
    }
    operationText.textContent = `${labels[current.kind]} · ${status}${detail}`;
    progress.hidden = current.progress === null;
    if (current.progress !== null) progress.value = current.progress;
    const needsRecovery = current.kind === "upgrade" && current.status === "recovery_required";
    instructions.hidden = !needsRecovery || !current.recoveryInstructions;
    instructions.textContent = current.recoveryInstructions ?? "";
    recovery.hidden = !needsRecovery || !this.guardianControls;
    recovery.disabled =
      this.busy ||
      this.reading ||
      this.snapshot?.activeOperation?.operationId !== current.operationId;
    operationRead.hidden = finished(current.status);
  }

  volumeChanged(): void {
    const desired = volume.valueAsNumber;
    if (!this.canAdjust || !Number.isInteger(desired)) return;
    volumeValue.value = `${desired}% 待确认`;
    this.volumeTimer = resetTimer(this.volumeTimer);
    this.volumeTimer = window.setTimeout(() => void this.command("set_volume", desired), 250);
  }

  async command(kind: Setting, desired: number | boolean): Promise<void> {
    const context = this.context,
      state = this.snapshot;
    if (!context || !state?.telemetry || !this.canAdjust) return;
    const id = crypto.randomUUID();
    const revision = state.telemetry.deviceRevision;
    await this.submit(context, "command", id, () =>
      context.api.command(state.binding, kind, desired, revision, id),
    );
  }

  openGuardian(action: PhysicalAction): void {
    const state = this.snapshot;
    if (
      !state ||
      !this.guardianControls ||
      this.busy ||
      this.reading ||
      this.pending ||
      guardian.open
    )
      return;
    const release =
      action === "upgrade"
        ? (state.firmwareChoices.find((item) => item.firmwareVersionId === firmwareTarget.value) ??
          null)
        : null;
    const active = state.activeOperation;
    if (action === "upgrade" && (upgrade.disabled || !release)) return;
    if (action === "unbind" && (unbind.disabled || state.activeOperation)) return;
    if (
      action === "recover" &&
      (!active || active.kind !== "upgrade" || active.status !== "recovery_required")
    )
      return;
    const jobId = action === "recover" ? (active?.operationId ?? null) : null;
    this.intent = { action, release, upgradeJobId: jobId, bindingRevision: state.binding.revision };
    const label = labels[action];
    element("guardian-title", "h2").textContent = `确认${label} · ${state.binding.name}`;
    guardianDescription.textContent =
      action === "unbind"
        ? "解绑会停止外接设备传输并清除设备凭据。原语音档案仍可使用。"
        : action === "upgrade"
          ? `将核对固件 ${release?.firmwareVersionId} 的签名、电量和恢复条件。开始后请保持设备供电与连接。`
          : (active?.recoveryInstructions ?? "按已批准的设备方案恢复。");
    credential.value = guardianError.textContent = "";
    guardianConfirm.disabled = guardianCancel.disabled = false;
    guardian.showModal();
    this.renderControls();
  }

  closeGuardian(): void {
    if (this.busy) return;
    this.intent = null;
    credential.value = "";
    guardian.close();
    this.renderControls();
  }

  async confirmGuardian(): Promise<void> {
    const context = this.context,
      state = this.snapshot,
      intent = this.intent;
    if (
      !context ||
      !state ||
      !intent ||
      this.busy ||
      state.binding.revision !== intent.bindingRevision
    )
      return;
    const entered = credential.value.trim();
    credential.value = "";
    if (!entered) {
      guardianError.textContent = "请输入监护人一次性核验凭证。";
      return;
    }
    this.busy = true;
    guardianConfirm.disabled = guardianCancel.disabled = true;
    guardianError.textContent = "正在核验监护会话…";
    const resource = state.binding;
    try {
      const proof = await context.api.confirm(
        resource,
        intent.action,
        entered,
        intent.release?.firmwareVersionId ?? null,
        intent.upgradeJobId,
      );
      if (this.context !== context) return;
      const key = crypto.randomUUID();
      this.busy = false;
      this.closeGuardian();
      await this.submit(context, intent.action, null, () =>
        this.guardianAction(context.api, resource, intent, proof.guardianProofRef, key),
      );
    } catch (error: unknown) {
      if (this.context === context) {
        this.busy = false;
        guardianConfirm.disabled = guardianCancel.disabled = false;
        guardianError.textContent = message(error, "监护核验结果未知，请核对凭证后重试。");
      }
    }
  }

  private guardianAction(
    api: DeviceApi,
    resource: Binding,
    intent: Intent,
    proof: string,
    key: string,
  ): Promise<Operation> {
    if (intent.action === "unbind") return api.unbind(resource, proof, key);
    if (intent.action === "upgrade" && intent.release)
      return api.upgrade(resource, intent.release.firmwareVersionId, proof, key);
    if (intent.action === "recover" && intent.upgradeJobId)
      return api.recover(resource, intent.upgradeJobId, proof, key);
    return Promise.reject(new DeviceError("请重新核对操作范围。", 422));
  }

  private async submit(
    context: VerifiedContext,
    kind: Operation["kind"],
    id: string | null,
    send: () => Promise<Operation>,
  ): Promise<void> {
    this.volumeTimer = resetTimer(this.volumeTimer);
    this.busy = true;
    const previousId = this.snapshot?.latestOperation?.operationId ?? null;
    this.pending = { kind, id, previousId };
    messageLine.textContent = "正在提交设备操作…";
    this.renderControls();
    this.renderOperation();
    try {
      const value = await send();
      if (this.context !== context) return;
      if (value.kind !== kind || (id && value.operationId !== id))
        throw new DeviceError("设备操作回执范围无法核对。");
      this.observed = value;
      this.pending = null;
      if (this.snapshot)
        this.snapshot = {
          ...this.snapshot,
          activeOperation:
            finished(value.status) && value.status !== "recovery_required" ? null : value,
        };
      this.renderOperation();
    } catch (error: unknown) {
      if (this.context !== context) return;
      if (error instanceof DeviceError && error.status > 0 && error.status < 500)
        this.pending = null;
      this.showError(error, "提交结果未知，请核对原操作状态。");
    } finally {
      if (this.context === context) {
        this.busy = false;
        this.renderControls();
        this.renderOperation();
        await this.refresh();
      }
    }
  }

  private showError(error: unknown, fallback: string): void {
    const lost = error instanceof DeviceError && [401, 403, 404].includes(error.status);
    if (lost) this.reset();
    if (this.snapshot) {
      this.apply({ ...this.snapshot, connection: "unknown", firmwareChoices: [] }, false);
    }
    messageLine.textContent = navigator.onLine
      ? message(error, fallback)
      : "当前离线，连接和操作结果未知。";
    reload.hidden = false;
    signIn.hidden = !lost;
  }
}

const page = new ManagementPage();
reload.addEventListener("click", () => void page.refresh());
operationRead.addEventListener("click", () => void page.refresh());
volume.addEventListener("input", () => {
  volumeValue.value = `${volume.value}% 待确认`;
});
volume.addEventListener("change", () => page.volumeChanged());
noise.addEventListener("change", () => void page.command("noise", noise.checked));
latency.addEventListener("change", () => void page.command("latency", latency.checked));
firmwareTarget.addEventListener("change", () => page.renderFirmwareChoice());
upgrade.addEventListener("click", () => page.openGuardian("upgrade"));
unbind.addEventListener("click", () => page.openGuardian("unbind"));
recovery.addEventListener("click", () => page.openGuardian("recover"));
guardianCancel.addEventListener("click", () => page.closeGuardian());
guardian.addEventListener("cancel", (event) => {
  event.preventDefault();
  page.closeGuardian();
});
element("guardian-form", "form").addEventListener("submit", (event) => {
  event.preventDefault();
  void page.confirmGuardian();
});
window.addEventListener("pagehide", () => page.reset());
window.addEventListener("pageshow", (event) => {
  if (event.persisted) void page.load();
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) page.reset();
  else void page.load();
});
window.addEventListener("offline", () => {
  page.reset();
  messageLine.textContent = "当前离线，设备状态无法核对。";
});
window.addEventListener("online", () => {
  if (!document.hidden) void page.load();
});
void page.load();
