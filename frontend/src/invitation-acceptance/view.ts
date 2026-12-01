import { roleNames } from "../account/contracts.ts";
import type { Membership } from "../account/contracts.ts";
import type { AcceptanceState } from "./contracts.ts";

const shell = `
  <div class="ia-shell">
    <header class="ia-header">
      <a href="/" class="ia-brand" aria-label="声伴，返回表达入口">
        <img src="/assets/brand/logo.png" alt="声伴" width="220" height="82" />
      </a>
      <a class="ia-header-account" href="/account?next=%2Finvitations%2Faccept" data-action="account">
        <i class="ph ph-user" aria-hidden="true"></i><span>我的账号</span></a>
    </header>
    <main id="ia-main" tabindex="-1">
      <div class="ia-heading">
        <h1>接受机构邀请</h1>
        <p>请使用这份邀请指定的账号，核验后确认加入。</p>
      </div>
      <div class="ia-layout">
        <aside class="ia-guide" aria-labelledby="ia-guide-title">
          <h2 id="ia-guide-title">协作，从确认彼此的身份开始。</h2>
          <ol class="ia-steps">
            <li><span class="ia-step-icon" aria-hidden="true"><i class="ph ph-user"></i></span>
              <div><h3>核对接受账号</h3>
              <p>使用邀请指定的账号，切换账号后重新打开原链接。</p></div></li>
            <li><span class="ia-step-icon" aria-hidden="true"><i class="ph ph-shield-check"></i></span>
              <div><h3>提供核验引用</h3>
              <p>由受控核验渠道签发，填写准确的原始引用。</p></div></li>
            <li><span class="ia-step-icon" aria-hidden="true"><i class="ph ph-check-circle"></i></span>
              <div><h3>明确确认，查看结果</h3>
              <p>只在你确认后提交，接受回执与当前资格分别核对。</p></div></li>
          </ol>
          <p class="ia-guide-foot"><i class="ph ph-info" aria-hidden="true"></i>
            <span>机构成员身份不会自动授予儿童原音或家庭资料的访问权。</span></p>
        </aside>
        <div class="ia-workspace" id="ia-workspace" aria-busy="true">
          <section id="ia-notice" class="ia-notice" role="status" tabindex="-1" hidden>
            <p id="ia-notice-text"></p>
          </section>
          <section id="ia-loading" class="ia-card" role="status">
            <span class="ia-eyebrow">正在连接</span>
            <h2>正在核对当前账号</h2><p>账号核对完成后才可继续，不会自动接受邀请。</p>
          </section>
          <section id="ia-access" class="ia-card" hidden>
            <span class="ia-eyebrow">请先确认身份</span>
            <h2 id="ia-access-title">登录后继续接受邀请</h2>
            <p>登录后请返回本页，并重新打开原邀请链接。邀请令牌和核验引用不会随登录跳转传递。</p>
            <div class="ia-actions">
              <a class="ia-button ia-primary" data-action="account"
                href="/account?next=%2Finvitations%2Faccept">前往账号页</a>
              <button class="ia-button" type="button" data-action="refresh">重新读取账号</button>
            </div>
          </section>
          <section id="ia-identity" class="ia-card ia-identity" aria-labelledby="ia-identity-title" hidden>
            <h2 class="ia-identity-label">当前接受账号</h2>
            <div class="ia-identity-row"><span class="ia-avatar" aria-hidden="true"><i class="ph ph-user"></i></span>
              <div class="ia-identity-text"><div class="ia-name-row"><h3 id="ia-identity-title"></h3>
                <span id="ia-local" class="ia-badge" hidden>本机研究测试</span></div><p id="ia-provider"></p></div>
              <a class="ia-text-link" href="/account?next=%2Finvitations%2Faccept" data-action="account">更换接受账号
                <i class="ph ph-caret-right" aria-hidden="true"></i></a></div>
            <details class="ia-identity-details"><summary>核对账号标识与核验状态</summary><dl class="ia-details">
              <div><dt>账号标识</dt><dd id="ia-user-id" class="ia-reference"></dd></div>
              <div><dt>账号核验</dt><dd id="ia-verified"></dd></div>
            </dl></details>
          </section>
          <section id="ia-reference-panel" class="ia-notice" role="status" hidden>
            <h2>原提交标识</h2><p>这些标识用于核对原操作，不能作为接受成功的证明。</p>
            <dl class="ia-details">
              <div><dt>操作标识</dt><dd id="ia-operation-id" class="ia-reference"></dd></div>
              <div><dt>邀请标识</dt><dd id="ia-pending-id" class="ia-reference"></dd></div>
            </dl>
            <p id="ia-reference-hint"></p>
            <button class="ia-button" type="button" data-action="refresh">查询原接受操作</button>
          </section>
          <section id="ia-form-panel" class="ia-card" aria-labelledby="ia-form-title" hidden>
            <div class="ia-card-heading"><h2 id="ia-form-title">确认这份邀请</h2></div>
            <p id="ia-channel-hint" class="ia-channel-hint"></p>
            <form id="ia-form" autocomplete="off">
              <div class="ia-field"><label for="ia-invitation-id">原邀请标识</label>
                <input id="ia-invitation-id" type="text" required maxlength="36"
                  pattern="[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
                  autocomplete="off" autocapitalize="off" spellcheck="false"
                  placeholder="由邀请链接读取，或填写邀请人提供的标识" /></div>
              <div class="ia-field"><label for="ia-token">邀请令牌</label>
                <input id="ia-token" type="password" required minlength="32" maxlength="128"
                  pattern="[A-Za-z0-9_-]{32,128}" autocomplete="off" autocapitalize="off"
                  spellcheck="false" placeholder="由原邀请链接读取，或粘贴准确令牌" /></div>
              <div class="ia-field"><label id="ia-proof-label" for="ia-proof">身份核验引用</label>
                <input id="ia-proof" type="password" required maxlength="256" autocomplete="off"
                  autocapitalize="off" spellcheck="false" placeholder="填写核验渠道签发的准确引用"
                  aria-describedby="ia-proof-hint" />
                <p id="ia-proof-hint" class="ia-hint"></p></div>
              <label class="ia-confirm" for="ia-confirm"><input id="ia-confirm" type="checkbox" required />
                <span>确认使用当前账号接受邀请</span></label>
              <div class="ia-actions">
                <button id="ia-submit" class="ia-button ia-primary" type="submit">确认接受邀请</button>
                <button id="ia-retry" class="ia-button ia-primary" data-action="retry"
                  type="button" hidden>使用原标识和相同内容重试</button>
                <button id="ia-cancel" class="ia-button" type="button" data-action="cancel">取消填写</button>
                <button id="ia-stop" class="ia-button" type="button" data-action="stop"
                  hidden>停止等待</button>
              </div>
            </form>
          </section>
          <section id="ia-result" class="ia-card" aria-labelledby="ia-result-title" hidden>
            <span class="ia-success-label">已收到接受回执</span>
            <h2 id="ia-result-title" tabindex="-1">这份邀请已被接受</h2>
            <p>这是服务端保存的接受事实；当前能否访问机构资源，以下方重新读取的成员资格为准。</p>
            <dl class="ia-details">
              <div><dt>成员标识</dt><dd id="ia-member-id" class="ia-reference"></dd></div>
              <div><dt>机构标识</dt><dd id="ia-target-id" class="ia-reference"></dd></div>
              <div><dt>接受时间</dt><dd id="ia-accepted-at"></dd></div>
              <div><dt>操作标识</dt><dd id="ia-result-operation" class="ia-reference"></dd></div>
            </dl>
            <div class="ia-membership"><h3>最近核对的机构资格</h3>
              <p id="ia-membership-status"></p><p id="ia-membership-scope"></p>
              <p id="ia-membership-time" class="ia-hint"></p></div>
          </section>
          <button id="ia-refresh" class="ia-button ia-refresh" type="button" data-action="refresh" hidden>
            重新核对账号与当前资格</button>
          <p class="ia-privacy-note"><i class="ph ph-info" aria-hidden="true"></i>
            <span>隐藏或离开页面会清除令牌和核验引用；停止等待不会撤回服务端操作。</span></p>
        </div>
      </div>
    </main>
    <footer class="ia-footer">声伴 · 陪你慢慢说，让想表达的话被听见</footer>
  </div>`;

function element<T extends HTMLElement>(root: HTMLElement, id: string, kind: new () => T): T {
  const target = root.querySelector(`#${id}`);
  if (!(target instanceof kind)) throw new Error("邀请接受页缺少必要控件。");
  return target;
}

function text(root: HTMLElement, id: string, value: string): void {
  element(root, id, HTMLElement).textContent = value;
}

function show(root: HTMLElement, id: string, visible: boolean): void {
  element(root, id, HTMLElement).hidden = !visible;
}

function time(value: string): string {
  const date = new Date(value);
  return Number.isFinite(date.getTime())
    ? new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "medium" }).format(date)
    : "时间待核对";
}

function memberStatus(member: Membership, serverTime: string): string {
  const status =
    member.status === "active" && Date.parse(member.expiresAt) <= Date.parse(serverTime)
      ? "expired"
      : member.status;
  const label =
    status === "active"
      ? "有效"
      : status === "suspended"
        ? "已停用"
        : status === "expired"
          ? "已到期"
          : status === "invited"
            ? "待接受"
            : status === "revoked"
              ? "已撤销"
              : "状态待核对";
  return `${label} · ${roleNames[member.role]} · 到期 ${time(member.expiresAt)}`;
}

function renderIdentity(root: HTMLElement, state: AcceptanceState): void {
  const session = state.session;
  const local = session?.data.identityProvider === "local_research";
  text(root, "ia-identity-title", session?.data.displayName ?? "");
  text(root, "ia-user-id", session?.data.userId ?? "");
  text(root, "ia-provider", local ? "本机研究账号" : (session?.data.identityProvider ?? ""));
  text(
    root,
    "ia-verified",
    session?.data.verifiedAt ? time(session.data.verifiedAt) : "尚无账号核验时间",
  );
  show(root, "ia-local", local);
  text(root, "ia-proof-label", local ? "本机测试核验引用" : "身份核验引用");
  text(
    root,
    "ia-proof-hint",
    local
      ? "请填写本机核验工具为当前账号和邀请签发的准确引用，仅用于本机研究测试。"
      : "请填写已验证身份渠道为本次邀请签发的准确引用，不填写密码或个人证件资料。",
  );
  text(
    root,
    "ia-channel-hint",
    local
      ? "当前为本机研究测试。需先由受控命令签发匹配此邀请及当前账号的核验引用，再确认接受。"
      : "请先完成邀请指定的身份核验，再填写该渠道为本次邀请签发的准确引用。",
  );
}

function renderResult(root: HTMLElement, state: AcceptanceState): void {
  const result = state.result;
  const session = state.session;
  const allowed = result !== null && session?.data.userId === result.acceptedBy;
  show(root, "ia-result", allowed);
  text(root, "ia-member-id", allowed ? result.membershipId : "");
  text(root, "ia-target-id", allowed ? result.targetId : "");
  text(root, "ia-accepted-at", allowed ? time(result.acceptedAt) : "");
  text(root, "ia-result-operation", allowed ? result.operationId : "");
  const member = allowed
    ? session.data.memberships.find(
        (item) =>
          item.membershipId === result.membershipId &&
          item.orgId === result.targetId &&
          item.userId === session.data.userId,
      )
    : null;
  text(
    root,
    "ia-membership-status",
    !allowed
      ? ""
      : member
        ? memberStatus(member, session.meta.serverTime)
        : "当前账号接口未返回这项成员资格，请向邀请人核对当前状态。",
  );
  text(
    root,
    "ia-membership-scope",
    member
      ? `已分配 ${member.resources.length} 项资源、${member.actions.length} 项动作；实际访问仍逐次核验。`
      : "",
  );
  text(
    root,
    "ia-membership-time",
    allowed ? `核对时间：${time(session.meta.serverTime)}（本地时间）` : "",
  );
}

export function renderAcceptance(root: HTMLElement, state: AcceptanceState, focus = false): void {
  if (!root.querySelector("#ia-main")) root.innerHTML = shell;
  const busy = state.phase === "loading" || state.phase === "submitting";
  const signedIn = state.session !== null;
  const locked = state.phase !== "ready" || state.reference !== null;
  element(root, "ia-workspace", HTMLElement).setAttribute("aria-busy", String(busy));
  show(root, "ia-loading", state.phase === "loading");
  show(root, "ia-access", state.phase === "signedOut" || state.phase === "error");
  text(
    root,
    "ia-access-title",
    state.phase === "error" ? "暂时无法确认账号状态" : "登录后继续接受邀请",
  );
  show(root, "ia-identity", signedIn);
  show(root, "ia-form-panel", signedIn && !state.result && state.phase !== "loading");
  show(root, "ia-refresh", signedIn && !busy && state.result !== null);
  show(root, "ia-notice", state.notice !== null);
  text(root, "ia-notice-text", state.notice?.message ?? "");
  const notice = element(root, "ia-notice", HTMLElement);
  notice.dataset.tone = state.notice?.tone ?? "info";
  notice.setAttribute("role", state.notice?.tone === "error" ? "alert" : "status");
  show(root, "ia-reference-panel", signedIn && state.reference !== null);
  text(root, "ia-operation-id", signedIn ? (state.reference?.operationId ?? "") : "");
  text(root, "ia-pending-id", signedIn ? (state.reference?.invitationId ?? "") : "");
  text(
    root,
    "ia-reference-hint",
    state.canRetry || state.phase === "submitting"
      ? "相同内容只在当前可见页面的内存保留，重试前会再次核对接受账号。"
      : "核验资料已清除，当前不能原样重试。可查询原接受操作，核对本人接受事实与当前资格。",
  );
  const fields = [
    ["ia-invitation-id", state.draft.invitationId],
    ["ia-token", state.draft.token],
    ["ia-proof", state.draft.proof],
  ] as const;
  for (const [id, value] of fields) {
    const input = element(root, id, HTMLInputElement);
    const visible = signedIn ? value : "";
    if (input.value !== visible) input.value = visible;
    input.readOnly = locked;
  }
  const confirm = element(root, "ia-confirm", HTMLInputElement);
  confirm.checked = state.draft.confirmed;
  confirm.disabled = locked;
  show(root, "ia-submit", state.phase !== "unknown" && !state.reference);
  element(root, "ia-submit", HTMLButtonElement).disabled = locked || !state.draft.confirmed;
  show(root, "ia-retry", state.phase === "unknown" && state.canRetry);
  element(root, "ia-retry", HTMLButtonElement).disabled = busy || !state.canRetry;
  show(root, "ia-cancel", !busy && !state.reference);
  show(root, "ia-stop", state.phase === "submitting");
  renderIdentity(root, state);
  renderResult(root, state);
  if (focus) {
    const target = state.result && signedIn ? "ia-result-title" : "ia-notice";
    element(root, target, HTMLElement).focus({ preventScroll: true });
  }
}
