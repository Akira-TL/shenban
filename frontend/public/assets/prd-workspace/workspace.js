const workspaceStorage = "shenban:demo:prd-workspace:v1";
const workspaceRoutes = new Map();
const workspacePaths = new Map();
let savedSelection = "{}";

function restoreWorkspace() {
  try {
    const saved = JSON.parse(localStorage.getItem(workspaceStorage));
    if (saved?.data?.schema !== S.schema) return;
    S = saved.data;
    Object.assign(localUI, saved.selection);
    savedSelection = JSON.stringify(localUI);
  } catch {
    return;
  }
}

function persist() {
  try {
    localStorage.setItem(workspaceStorage, JSON.stringify({ data: S, selection: localUI }));
    savedSelection = JSON.stringify(localUI);
    return true;
  } catch {
    toast("浏览器无法保存修改，刷新后将丢失本次修改。");
    return false;
  }
}

function workspaceMessage(message) {
  const notice = document.createElement("p");
  notice.className = "note";
  notice.role = "alert";
  notice.textContent = message;
  $("#app").replaceChildren(notice);
}

function render() {
  const screen = SCREENS.find((item) => item.id === current);
  if (!screen || typeof VIEWS[current] !== "function") {
    workspaceMessage("此演示页面暂不可用。");
    return;
  }
  const body = VIEWS[current]();
  $("#app").innerHTML =
    screen.group === "H" ? phone(body, screen.title) : desktop(body, screen.title);
  document.title = `${screen.title} · 声伴`;
  if (JSON.stringify(localUI) !== savedSelection) persist();
}

function stopMedia() {
  clearInterval(timer);
  timer = null;
  if (recorder && recorder.state !== "inactive") {
    recorder.onstop = null;
    recorder.stop();
  }
  recorder = null;
  recordStream?.getTracks().forEach((track) => track.stop());
  recordStream = null;
  audioPlayer?.pause();
  audioPlayer = null;
  for (const audio of $$("audio")) audio.pause();
  if (audioURL) URL.revokeObjectURL(audioURL);
  audioURL = null;
  window.speechSynthesis?.cancel();
  delete localUI.speaking;
}

function showWorkspaceLocation() {
  const url = new URL(location.href);
  const legacyMembers = url.pathname === "/ops" && url.searchParams.get("view") === "members";
  const id = workspaceRoutes.get(legacyMembers ? "/ops/members" : url.pathname);
  if (id !== current) {
    stopMedia();
    $("#modalRoot").replaceChildren();
    modalSubmit = null;
    lastFocus = null;
    current = id;
  }
  render();
}

function nav(id) {
  const path = workspacePaths.get(id);
  if (!path || typeof VIEWS[id] !== "function") {
    toast("此演示页面暂不可用。");
    return;
  }
  if (id !== current) history.pushState({ prdWorkspace: true }, "", path);
  else ACT.close();
  showWorkspaceLocation();
}

function back() {
  if (history.state?.prdWorkspace) history.back();
  else nav(`${current[0]}01`);
}

async function runWorkspaceAction(control) {
  try {
    await ACT[control.dataset.action]?.(control);
  } catch (error) {
    toast(error instanceof Error ? error.message : "操作未完成，请重试。");
  }
}

document.addEventListener("click", (event) => {
  if (!(event.target instanceof Element)) return;
  const control = event.target.closest("[data-nav], [data-tab], [data-action]");
  if (!control) return;
  event.preventDefault();
  const { nav: id, tab, value, action } = control.dataset;
  if (busy && action !== "close") return;
  if (id) {
    nav(id);
  } else if (tab) {
    localUI[tab] = value;
    if (tab === "planSource") {
      plan().source = value;
      persist();
    }
    render();
  } else if (action) {
    void runWorkspaceAction(control);
  }
});

function filterWorkspace(event) {
  const input = event.target;
  if (!(input instanceof HTMLInputElement) || event.isComposing) return;
  const key = input.dataset.search;
  if (!key || localUI[key] === input.value) return;
  const { selectionStart, selectionEnd } = input;
  localUI[key] = input.value;
  render();
  const replacement = $(`[data-search="${CSS.escape(key)}"]`);
  replacement?.focus();
  replacement?.setSelectionRange(selectionStart, selectionEnd);
}

document.addEventListener("input", filterWorkspace);
document.addEventListener("compositionend", filterWorkspace);
document.addEventListener("change", (event) => {
  if (!(event.target instanceof HTMLInputElement) || event.target.name !== "compareVersion") return;
  localUI.compareVersions = $$('input[name="compareVersion"]:checked').map((input) => input.value);
  persist();
});
document.addEventListener("submit", (event) => event.preventDefault());

document.addEventListener("keydown", (event) => {
  const modal = $(".modal");
  if (event.key === "Escape" && modal) {
    event.preventDefault();
    ACT.close();
  } else if (event.key === "Tab" && modal) {
    const controls = [...modal.querySelectorAll("button, input, select, textarea, a[href]")];
    const focusable = controls.filter((element) => !element.disabled && element.offsetParent);
    const first = focusable[0];
    const last = focusable.at(-1);
    if (event.shiftKey ? document.activeElement === first : document.activeElement === last) {
      event.preventDefault();
      (event.shiftKey ? last : first)?.focus();
    }
  } else if (
    !busy &&
    (event.key === "Enter" || event.key === " ") &&
    event.target instanceof Element &&
    event.target.matches("circle[data-action]")
  ) {
    event.preventDefault();
    void runWorkspaceAction(event.target);
  }
});

$("#avatarFile").addEventListener("change", (event) => {
  const input = event.currentTarget;
  const file = input.files[0];
  input.value = "";
  if (!file) return;
  if (!["image/png", "image/jpeg", "image/webp"].includes(file.type) || file.size > 800 * 1024) {
    toast("请使用 800 KB 以内的 PNG、JPEG 或 WebP 图片。");
    return;
  }
  const selectedChild = S.children.find((item) => item.id === input.dataset.child);
  if (!selectedChild) return;
  const modal = $(".modal");
  const reader = new FileReader();
  reader.onload = () => {
    if (!S.children.includes(selectedChild) || typeof reader.result !== "string") return;
    selectedChild.avatar = reader.result;
    const saved = audit("修改头像");
    if ($(".modal") === modal) closeModal();
    render();
    if (saved) toast("头像已保存在本机");
  };
  reader.onerror = () => toast("无法读取所选图片。");
  reader.readAsDataURL(file);
});

async function openWorkspace() {
  try {
    const response = await fetch("/assets/prd-workspace/routes.json", { credentials: "omit" });
    if (!response.ok) throw new Error("无法读取演示路径。");
    for (const [path, id] of Object.entries(await response.json())) {
      const target = new URL(path, location.origin);
      if (target.origin !== location.origin || target.pathname !== path || typeof id !== "string") {
        continue;
      }
      workspaceRoutes.set(path, id);
      if (!workspacePaths.has(id)) workspacePaths.set(id, path);
    }
    restoreWorkspace();
    showWorkspaceLocation();
    window.addEventListener("popstate", showWorkspaceLocation);
    window.addEventListener("pagehide", stopMedia);
  } catch {
    workspaceMessage("无法打开演示工作区，请刷新后重试。");
  }
}

void openWorkspace();
