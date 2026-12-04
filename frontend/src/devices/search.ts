import { isUuid } from "../grants/api/primitives.ts";
import {
  DeviceError,
  deviceContext,
  message,
  sessionRemaining,
  type VerifiedContext,
} from "./api.ts";
import type { Binding, Candidate, Pairing, Platform, Scan, Workspace } from "./contracts.ts";
import { create, element, managementLink, resetTimer, searchLink, signalText } from "./dom.ts";
import {
  authorizePlatform,
  permissionMessage,
  platformPermission,
  type PlatformPermission,
} from "./platform.ts";

const childPicker = element("child-picker", "label");
const childSelect = element("device-child", "select");
const scanIcon = element("scan-icon", "i");
const scanHeading = element("scan-heading", "h2");
const candidateHeading = element("candidate-heading", "h2");
const searchMessage = element("search-message", "p");
const startButton = element("scan-start", "button");
const stopButton = element("scan-stop", "button");
const reloadButton = element("search-reload", "button");
const signIn = element("search-sign-in", "a");
const candidates = element("candidate-list", "ul");
const saved = element("saved-list", "ul");
const pairDialog = element("pair-dialog", "dialog");
const pairTarget = element("pair-target", "p");
const pairMessage = element("pair-message", "p");
const pairAction = element("pair-action", "button");
const pairCancel = element("pair-cancel", "button");

const scanMessages: Record<Scan["status"], string> = {
  scanning: "正在读取附近的声伴设备。",
  complete: "搜索已完成。",
  cancelled: "已停止搜索。",
  expired: "本次搜索已到期，可以重新搜索。",
  unknown: "暂时未取得搜索回执，正在核对原请求。",
  denied: "系统或设备接入服务拒绝了本次搜索。请查看系统权限。",
  blocked: "请在系统设置中允许附近设备或蓝牙访问后返回。",
  unsupported: "当前平台暂无获准的设备接入。",
};

const networkScanMessages: Partial<Record<Scan["status"], string>> = {
  scanning: "正在通过联测网关搜索声伴设备。",
  denied: "设备接入服务拒绝了本次联网搜索。",
  blocked: "联网搜索暂不可用，请重新读取设备接入条件。",
  unsupported: "当前设备接入服务不支持联网搜索。",
};

const pairMessages: Record<Pairing["status"], string> = {
  waiting: "请在对应硬件上确认配对。",
  confirmed: "已收到这台设备的物理确认，可以开始认证和能力读取。",
  cancelled: "配对已取消。",
  rejected: "设备没有接受配对。",
  expired: "本次配对已到期，请重新选择设备。",
  unknown: "设备尚未返回可核验的配对结果。",
  bound: "设备已通过认证，正在打开设备管理。",
};

interface ScanAttempt {
  key: string;
  platform: Platform;
  reference: string;
}

class SearchPage {
  private scope: VerifiedContext | null = null;
  private workspace: Workspace | null = null;
  private networkDiscovery = false;
  private controller: AbortController | null = null;
  private scan: Scan | null = null;
  private scanTimer: number | undefined;
  private pairTimer: number | undefined;
  private expiryTimer: number | undefined;
  private scanAttempt: ScanAttempt | null = null;
  private selected: Candidate | null = null;
  private pairing: Pairing | null = null;
  private pairKey = "";
  private bindKey = "";
  private submittingBinding = false;
  private pairEpoch = 0;
  private scanEpoch = 0;

  reset(): void {
    this.controller?.abort();
    this.controller = null;
    this.scope = this.workspace = null;
    this.scan = this.pairing = this.selected = this.scanAttempt = null;
    this.setNetworkDiscovery(false);
    this.scanTimer = resetTimer(this.scanTimer);
    this.pairTimer = resetTimer(this.pairTimer);
    this.expiryTimer = resetTimer(this.expiryTimer);
    this.pairEpoch++;
    this.scanEpoch++;
    this.submittingBinding = false;
    if (pairDialog.open) pairDialog.close();
    candidates.replaceChildren();
    saved.replaceChildren();
    childPicker.hidden = true;
    element("candidate-section", "section").hidden = element("saved-section", "section").hidden =
      true;
    startButton.hidden = stopButton.hidden = reloadButton.hidden = signIn.hidden = true;
    document.querySelector(".device-emblem")?.classList.remove("scanning");
  }

  async load(): Promise<void> {
    this.reset();
    const controller = new AbortController();
    this.controller = controller;
    searchMessage.textContent = "正在核对设备接入条件…";
    try {
      const context = await deviceContext(controller.signal);
      if (controller.signal.aborted) return;
      this.expiryTimer = window.setTimeout(
        () =>
          this.showError(new DeviceError("会话已到期，请重新验证监护会话。", 401), "会话已到期。"),
        sessionRemaining(context),
      );
      const query = new URLSearchParams(location.search);
      const requestedChild = query.get("childId");
      if (
        query.getAll("childId").length > 1 ||
        (requestedChild !== null && !isUuid(requestedChild))
      ) {
        throw new DeviceError("儿童标识无效，请从孩子管理重新打开。", 422);
      }
      if (context.childId && requestedChild && context.childId !== requestedChild) {
        throw new DeviceError("当前儿童工作区与设备页面不一致。", 403);
      }
      let childId = context.childId ?? requestedChild;
      if (!context.childId) {
        const children = await context.api.children();
        if (!childId && children.length === 1) childId = children[0]?.childId ?? null;
        if (controller.signal.aborted) return;
        childSelect.replaceChildren(new Option("请选择儿童", ""));
        for (const child of children) childSelect.add(new Option(child.nickname, child.childId));
        childSelect.value = childId ?? "";
        childPicker.hidden = children.length === 0;
      }
      if (!childId) {
        searchMessage.textContent = "请选择有权管理的儿童后搜索设备。";
        return;
      }
      const workspace = await context.api.workspace(childId);
      if (controller.signal.aborted) return;
      if (workspace.childId !== childId) throw new DeviceError("儿童设备归属无法核对。", 403);
      this.scope = context;
      this.workspace = workspace;
      const fromVoice = query.get("from") === "voice-selection";
      const back = fromVoice ? "/personal-voice/selection" : "/companion";
      const backQuery = new URLSearchParams({ childId });
      if (fromVoice) backQuery.set("source", query.get("source") === "C01" ? "C01" : "F01");
      const backPath = `${back}?${backQuery}`;
      element("device-back", "a").href = element("skip-device", "a").href = backPath;
      for (const device of workspace.bindings) saved.append(this.deviceRow(device));
      element("saved-section", "section").hidden = workspace.bindings.length === 0;
      if (!workspace.guardianControls) {
        searchMessage.textContent = "请从监护会话搜索并配对设备。";
        return;
      }
      if (!workspace.configured) {
        searchMessage.textContent = "当前没有获准的设备接入。仍可使用手机播报。";
        reloadButton.hidden = false;
        return;
      }
      if (
        workspace.networkDiscovery === true &&
        workspace.platforms.includes("web") &&
        window.isSecureContext &&
        !window.shenbanDevicePlatform
      ) {
        this.setNetworkDiscovery(true);
        searchMessage.textContent = "请确认设备已通电并联网。搜索通过联测网关进行。";
        startButton.textContent = "开始搜索";
        startButton.disabled = startButton.hidden = false;
        return;
      }
      const permission = await platformPermission(controller.signal);
      if (controller.signal.aborted) return;
      this.showPermission(permission);
    } catch (error: unknown) {
      if (!controller.signal.aborted) this.showError(error, "暂时无法读取设备服务。");
    }
  }

  private setNetworkDiscovery(enabled: boolean): void {
    this.networkDiscovery = enabled;
    scanIcon.className = enabled ? "ph ph-wifi-high" : "ph ph-bluetooth";
    scanHeading.textContent = enabled ? "搜索联网的声伴设备" : "搜索附近的声伴设备";
    candidateHeading.textContent = enabled ? "联网搜索结果" : "附近设备";
  }

  private deviceRow(device: Candidate | Binding): HTMLLIElement {
    const item = create("li");
    const bound = "bindingId" in device;
    const info = create("div");
    const details = bound
      ? device.status === "unbinding"
        ? "解绑待核对"
        : "已建立绑定"
      : signalText(device.signalDbm);
    info.append(
      create("strong", device.name),
      create("small", `尾号 ${device.identifierSuffix} · ${details}`),
    );
    if (!bound) {
      const features = [
        device.capabilities.volume && "音量",
        device.capabilities.noise && "降噪",
        device.capabilities.latency && "低延迟",
        device.capabilities.playback && "播放",
        device.capabilities.firmware && "固件",
      ];
      const offered = features.filter(Boolean).join("、");
      if (offered) info.append(create("small", offered));
    }
    const icon = create("span", undefined, "row-icon");
    icon.setAttribute("aria-hidden", "true");
    const iconClass = !bound && this.networkDiscovery ? "ph ph-wifi-high" : "ph ph-bluetooth";
    icon.append(create("i", undefined, iconClass));
    const arrow = create("i", undefined, "ph ph-caret-right");
    arrow.setAttribute("aria-hidden", "true");
    if (bound) {
      const row = create("a", undefined, "device-row");
      row.href = managementLink(device.childId, device.bindingId);
      row.append(icon, info, arrow);
      item.append(row);
    } else {
      const row = create("button", undefined, "device-row");
      row.type = "button";
      row.append(icon, info, arrow);
      row.addEventListener("click", () => this.choose(device));
      item.append(row);
    }
    return item;
  }

  private showPermission(permission: PlatformPermission): void {
    const supported = this.workspace?.platforms.includes(permission.platform) === true;
    searchMessage.textContent = supported
      ? permissionMessage(permission)
      : "此平台暂无获准的搜寻能力。仍可使用手机播报。";
    startButton.hidden =
      !supported || permission.status === "unsupported" || permission.status === "blocked";
    startButton.disabled = false;
    startButton.textContent = permission.status === "denied" ? "检查设备权限" : "开始搜索";
    reloadButton.hidden = supported && permission.status !== "blocked";
  }

  async scanStart(): Promise<void> {
    const context = this.scope;
    const workspace = this.workspace;
    const controller = this.controller;
    if (
      !context ||
      !workspace ||
      !controller ||
      !workspace.guardianControls ||
      startButton.disabled
    )
      return;
    const epoch = ++this.scanEpoch;
    this.scanTimer = resetTimer(this.scanTimer);
    startButton.disabled = true;
    searchMessage.textContent = this.networkDiscovery
      ? "正在请求联网搜索…"
      : "正在核对附近设备权限…";
    try {
      if (!this.scanAttempt && this.networkDiscovery) {
        this.scanAttempt = {
          key: crypto.randomUUID(),
          platform: "web",
          reference: "atom-echo-network",
        };
      }
      if (!this.scanAttempt) {
        const permission = await authorizePlatform(
          workspace.childId,
          context.identity.meta.sessionId,
          controller.signal,
        );
        if (this.scope !== context || epoch !== this.scanEpoch) return;
        if (
          permission.status !== "granted" ||
          !permission.platformRef ||
          !workspace.platforms.includes(permission.platform)
        ) {
          this.showPermission(permission);
          if (permission.status === "granted")
            searchMessage.textContent = "系统权限尚无可核验的设备接入凭据。";
          return;
        }
        this.scanAttempt = {
          key: crypto.randomUUID(),
          platform: permission.platform,
          reference: permission.platformRef,
        };
      }
      const pending = this.scanAttempt;
      const result = await context.api.startScan(
        workspace.childId,
        pending.platform,
        pending.reference,
        pending.key,
      );
      if (this.scope !== context || epoch !== this.scanEpoch) return;
      this.scanAttempt = null;
      this.renderScan(result);
    } catch (error: unknown) {
      if (this.scope !== context || epoch !== this.scanEpoch) return;
      if (error instanceof DeviceError && error.status > 0 && error.status < 500)
        this.scanAttempt = null;
      this.showError(error, "未收到搜索回执，可核对同一次请求。");
      startButton.disabled = false;
      if (this.scanAttempt) startButton.textContent = "核对本次搜索";
    }
  }

  private renderScan(scan: Scan): void {
    if (
      Date.parse(scan.expiresAt) <= Date.now() &&
      (scan.status === "scanning" || scan.status === "unknown")
    ) {
      scan = { ...scan, status: "expired", candidates: [] };
    }
    this.scan = scan;
    const live = scan.status === "scanning" || scan.status === "unknown";
    const unavailable = scan.status === "unsupported" || scan.status === "blocked";
    const networkMessage = this.networkDiscovery ? networkScanMessages[scan.status] : undefined;
    const emptyMessage = this.networkDiscovery
      ? "未搜索到设备。请检查设备是否已通电、已联网并接入联测网关。"
      : "未发现附近设备。请检查设备电量、距离、系统蓝牙和系统权限。";
    searchMessage.textContent =
      scan.status === "complete" && scan.candidates.length === 0
        ? emptyMessage
        : (networkMessage ?? scanMessages[scan.status]);
    document
      .querySelector(".device-emblem")
      ?.classList.toggle("scanning", scan.status === "scanning");
    const show = scan.status === "complete" || scan.status === "scanning";
    candidates.replaceChildren(
      ...(show ? scan.candidates.map((entry) => this.deviceRow(entry)) : []),
    );
    element("candidate-section", "section").hidden = !show || scan.candidates.length === 0;
    startButton.disabled = false;
    startButton.hidden = live || unavailable;
    startButton.textContent = "重新搜索";
    stopButton.disabled = false;
    stopButton.hidden = !live;
    if (this.networkDiscovery) reloadButton.hidden = !unavailable;
    this.scanTimer = resetTimer(this.scanTimer);
    if (live) this.scanTimer = window.setTimeout(() => void this.scanRead(), 1100);
  }

  async scanRead(stop = false): Promise<void> {
    const context = this.scope;
    const scan = this.scan;
    if (!context || !scan) return;
    const epoch = ++this.scanEpoch;
    this.scanTimer = resetTimer(this.scanTimer);
    if (stop) {
      stopButton.disabled = true;
      candidates.replaceChildren();
      element("candidate-section", "section").hidden = true;
      searchMessage.textContent = "正在核对停止回执…";
    }
    try {
      const result = await context.api.scan(scan.scanId, stop);
      if (this.scope === context && epoch === this.scanEpoch && result.scanId === scan.scanId)
        this.renderScan(result);
    } catch (error: unknown) {
      if (this.scope === context && epoch === this.scanEpoch) {
        this.renderScan({ ...scan, status: "unknown", candidates: [] });
        this.showError(error, "设备端状态未知，请核对原搜索请求。");
      }
    }
  }

  private choose(device: Candidate): void {
    if (!this.scan || pairDialog.open || !["scanning", "complete"].includes(this.scan.status))
      return;
    this.selected = device;
    this.pairing = null;
    this.pairKey = crypto.randomUUID();
    this.bindKey = crypto.randomUUID();
    this.submittingBinding = false;
    this.pairEpoch++;
    pairTarget.textContent = `${device.name} · 尾号 ${device.identifierSuffix}`;
    pairMessage.textContent = this.networkDiscovery
      ? "请核对设备尾号。开始配对后，按所选设备上的按键确认。"
      : "核对设备尾号后，在对应硬件上确认配对。";
    pairAction.textContent = "开始配对";
    pairAction.disabled = false;
    pairCancel.disabled = false;
    pairDialog.showModal();
  }

  async pairingAction(): Promise<void> {
    const context = this.scope,
      target = this.selected,
      scan = this.scan,
      workspace = this.workspace;
    if (!context || !target || !scan || !workspace || pairAction.disabled) return;
    const epoch = ++this.pairEpoch;
    pairAction.disabled = true;
    try {
      if (!this.pairing) {
        pairCancel.disabled = true;
        const value = await context.api.startPair(scan.scanId, target.deviceId, this.pairKey);
        if (epoch === this.pairEpoch && this.scope === context) this.renderPair(value);
      } else if (this.pairing.status === "confirmed" && !this.submittingBinding) {
        this.submittingBinding = true;
        pairCancel.disabled = true;
        pairMessage.textContent = "正在核对设备认证和能力回执…";
        const value = await context.api.bind(
          workspace.childId,
          target.deviceId,
          target.protocolVersion,
          this.pairing.pairingId,
          this.bindKey,
        );
        if (
          epoch === this.pairEpoch &&
          value.childId === workspace.childId &&
          value.deviceId === target.deviceId &&
          value.status === "bound"
        )
          location.assign(managementLink(value.childId, value.bindingId));
      } else {
        await this.readPair();
      }
    } catch (error: unknown) {
      if (epoch !== this.pairEpoch || this.scope !== context) return;
      pairMessage.textContent = message(error, "回执未知，请核对原配对操作。");
      pairAction.textContent = this.pairing ? "核对配对结果" : "核对本次配对";
      pairAction.disabled = false;
      if (
        error instanceof DeviceError &&
        error.status > 0 &&
        error.status < 500 &&
        error.code !== "DEVICE_BINDING_UNCONFIRMED"
      )
        this.submittingBinding = false;
      pairCancel.disabled = this.submittingBinding;
    }
  }

  private renderPair(value: Pairing): void {
    if (
      this.selected?.deviceId !== value.deviceId ||
      (this.pairing && value.pairingId !== this.pairing.pairingId)
    )
      return;
    this.pairing = value;
    pairMessage.textContent =
      this.networkDiscovery && value.status === "waiting"
        ? "请按所选设备上的按键确认配对。"
        : pairMessages[value.status];
    if (value.status === "bound" && value.bindingId && this.workspace) {
      location.assign(managementLink(this.workspace.childId, value.bindingId));
      return;
    }
    const awaiting = value.status === "waiting" || value.status === "unknown";
    if (["rejected", "expired", "cancelled"].includes(value.status)) this.submittingBinding = false;
    pairAction.disabled = value.status !== "confirmed" && !awaiting;
    pairCancel.disabled = this.submittingBinding;
    pairAction.textContent =
      value.status === "confirmed" && !this.submittingBinding ? "完成连接" : "核对配对结果";
    this.pairTimer = resetTimer(this.pairTimer);
    if (awaiting && Date.parse(value.expiresAt) > Date.now())
      this.pairTimer = window.setTimeout(() => void this.readPair(), 1200);
  }

  private async readPair(cancel = false): Promise<void> {
    const context = this.scope,
      target = this.pairing;
    if (!target || !context) return;
    const epoch = ++this.pairEpoch;
    this.pairTimer = resetTimer(this.pairTimer);
    try {
      const result = await context.api.pairing(target.pairingId, cancel);
      if (epoch === this.pairEpoch && this.scope === context) this.renderPair(result);
    } catch (error: unknown) {
      if (epoch === this.pairEpoch && this.scope === context) {
        pairMessage.textContent = message(error, "暂未取得配对回执。");
        pairAction.disabled = false;
      }
    }
  }

  async cancelPair(): Promise<void> {
    if (this.submittingBinding || pairCancel.disabled) return;
    if (this.pairing && ["waiting", "confirmed", "unknown"].includes(this.pairing.status)) {
      await this.readPair(true);
      if (this.pairing.status !== "cancelled" && this.pairing.status !== "expired") {
        pairMessage.textContent = "暂未收到取消确认。仍可等待本次配对到期。";
        return;
      }
    }
    this.pairTimer = resetTimer(this.pairTimer);
    this.pairEpoch++;
    pairDialog.close();
  }

  private showError(error: unknown, fallback: string): void {
    const lost = error instanceof DeviceError && [401, 403, 404].includes(error.status);
    if (lost) this.reset();
    searchMessage.textContent = navigator.onLine
      ? message(error, fallback)
      : "当前离线，设备状态无法核对。";
    reloadButton.hidden = false;
    signIn.hidden = !lost;
  }
}

const page = new SearchPage();
startButton.addEventListener("click", () => void page.scanStart());
stopButton.addEventListener("click", () => void page.scanRead(true));
reloadButton.addEventListener("click", () => void page.load());
childSelect.addEventListener("change", () => {
  if (!isUuid(childSelect.value)) return;
  const target = new URL(searchLink(childSelect.value), location.origin);
  if (new URLSearchParams(location.search).get("from") === "voice-selection") {
    target.searchParams.set("from", "voice-selection");
  }
  location.assign(target.href);
});
pairAction.addEventListener("click", () => void page.pairingAction());
pairCancel.addEventListener("click", () => void page.cancelPair());
pairDialog.addEventListener("cancel", (event) => {
  event.preventDefault();
  void page.cancelPair();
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
  searchMessage.textContent = "当前离线，设备状态无法核对。";
});
window.addEventListener("online", () => {
  if (!document.hidden) void page.load();
});
void page.load();
