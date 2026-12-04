import { adultAccountPath, adultPorts, experiences, type AdultPort } from "../destinations.ts";
import { contextReady, networkReady, operationLocked } from "../state.ts";
import type { OnboardingState, SelectedRole } from "../state.ts";
import { familyToday } from "../profile.ts";
import {
  accountLink,
  button,
  escape,
  fieldError,
  icon,
  invalid,
  loadingOrUnavailable,
  returningToChildren,
  syntheticExplanation,
} from "./components.ts";

const childPortrait = "/assets/avatars/v1/explorer-lang.webp";
const companionArtwork = `<img class="scene-child" src="${childPortrait}" alt="" width="512" height="512" />
  <img class="scene-companion" src="/assets/brand/companion.png" alt="" width="1536" height="1024" />`;

function welcome(): string {
  const features = [
    ["music-note", "更清晰地表达", "把想说的话说出来"],
    ["sparkle", "有趣的训练", "在游戏中练习发音"],
    ["article", "看见自己的进步", "记录成长，越来越棒"],
  ] as const;
  return `<div class="welcome-content">
    <img class="header-logo" src="/assets/brand/logo.png" alt="声伴" width="220" height="82" />
    <h1 id="step-title" tabindex="-1">你好！<br />我是你的发声小伙伴</h1>
    <div class="companion-scene welcome-scene">
      ${companionArtwork}
      <p class="speech-bubble">我们一起<br />用声音探索更大的世界，好吗？</p>
    </div>
    <ul class="feature-list">${features
      .map(
        ([name, title, text]) => `<li>
      <span class="feature-icon">${icon(name)}</span>
      <div><h2>${title}</h2><p>${text}</p></div></li>`,
      )
      .join("")}</ul>
  </div>`;
}

function roles(state: OnboardingState): string {
  if (state.adultPort) return adultChoices(state, state.adultPort);
  const options: readonly {
    readonly value: SelectedRole;
    readonly title: string;
    readonly text: string;
    readonly portrait: string;
  }[] = [
    {
      value: "child",
      title: "我是小朋友",
      text: "练习发音，更自信地表达",
      portrait: childPortrait,
    },
    {
      value: "guardian",
      title: "我是家长",
      text: "陪伴孩子，查看成长与报告",
      portrait: "/assets/avatars/v1/explorer-you.webp",
    },
    {
      value: "therapist",
      title: "我是老师 / 康复师",
      text: "管理计划，专业评估与指导",
      portrait: "/assets/avatars/v1/explorer-sen.webp",
    },
  ];
  return `<section class="role-content"><h1 id="step-title" tabindex="-1">你是谁？</h1>
    <p class="lead">请选择合适的身份</p>
    <fieldset class="role-list"><legend class="sr-only">选择使用界面，不授予账号权限</legend>
      ${options
        .map((option) => {
          const selected = state.role === option.value;
          return `<label class="role-card ${selected ? "selected" : ""}">
        <input type="radio" name="role" value="${option.value}" ${selected ? "checked" : ""} />
        <span class="role-avatar ${option.value}">
          <img src="${option.portrait}" alt="" width="512" height="512" />
        </span>
        <span class="role-copy"><strong>${option.title}</strong><span>${option.text}</span></span>
        <span class="radio-mark" aria-hidden="true">${selected ? icon("check") : ""}</span>
      </label>`;
        })
        .join("")}</fieldset>
    <p class="quiet role-hint">${
      state.role === "child"
        ? "这份档案需要监护人协助创建。"
        : state.role
          ? "继续后由账号服务核对实际身份和权限。"
          : "请选择一项后继续。"
    }</p></section>`;
}

function adultChoices(state: OnboardingState, selected: AdultPort): string {
  return `<section class="role-content"><h1 id="step-title" tabindex="-1">选择使用端</h1>
    <p class="lead">使用账号已获授权的工作区。</p>
    <fieldset class="role-list adult-ports" ${state.busy ? "disabled" : ""}>
      <legend class="sr-only">成人工作区</legend>
      ${Object.entries(adultPorts)
        .map(([id, port]) => {
          const active = id === selected;
          return `<label class="role-card ${active ? "selected" : ""}">
            <input type="radio" name="adultPort" value="${id}" ${active ? "checked" : ""} />
            <span class="role-avatar ${id}">${icon(port.icon)}</span>
            <span class="role-copy"><strong>${port.title}</strong><span>${port.description}</span></span>
            <span class="radio-mark" aria-hidden="true">${active ? icon("check") : ""}</span>
          </label>`;
        })
        .join("")}
    </fieldset>
    ${state.notice ? `<p class="role-hint"><a href="${escape(adultAccountPath(selected))}">前往账号服务</a></p>` : ""}
  </section>`;
}

function profile(state: OnboardingState): string {
  if (!contextReady(state) || !state.context?.rules || !state.serverTime) {
    return loadingOrUnavailable(state);
  }
  const rules = state.context.rules;
  const locked = state.busy !== null || operationLocked(state);
  const dateMode = state.draft.ageMode === "birthDate";
  return `<div>
    <figure class="default-avatar">
      <button type="button" class="avatar-edit" data-action="avatar-edit" ${locked ? "disabled" : ""}>
        <span class="avatar-picture">
          <img src="${escape(state.avatar?.previewUrl ?? "/assets/brand/companion.png")}" alt="" />
          <span class="avatar-edit-badge">${icon("pencil-simple")}</span>
        </span>
        <span class="avatar-edit-label">${state.avatar ? `${escape(state.avatar.label)} · 更换头像` : "设置头像"}</span>
      </button></figure>
    ${syntheticExplanation(state)}
    <form id="profile-form" novalidate><fieldset class="profile-fields glass-card" ${locked ? "disabled" : ""}>
      <legend class="sr-only">儿童基本资料</legend>
      <div class="form-field"><label for="nickname">昵称 <span class="required-label">必填</span></label>
        <input id="nickname" name="nickname" type="text" autocomplete="off" value="${escape(state.draft.nickname)}"
          placeholder="怎么称呼你？" aria-invalid="${invalid(state, "nickname")}"
          aria-describedby="nickname-hint nickname-error" />
        <span id="nickname-hint" class="field-hint">去除首尾空白后，最多${rules.nicknameLimit}个字符。</span>
        ${fieldError(state, "nickname")}</div>
      <div class="form-field"><span id="age-label" class="field-label">年龄
        <span class="required-label">必填一项</span></span>
        <div class="age-mode" role="group" aria-labelledby="age-label">
          <label><input type="radio" name="ageMode" value="ageYears" ${dateMode ? "" : "checked"} />
            <span>填写年龄</span></label>
          <label><input type="radio" name="ageMode" value="birthDate" ${dateMode ? "checked" : ""} />
            <span>出生日期</span></label>
        </div>
        ${
          dateMode
            ? `<label class="sr-only" for="birthDate">出生日期</label>
          <input id="birthDate" name="birthDate" type="date" value="${escape(state.draft.birthDate)}"
            max="${familyToday(state.serverTime, rules.timezone)}" aria-invalid="${invalid(state, "birthDate")}"
            aria-describedby="age-hint birthDate-error" />${fieldError(state, "birthDate")}`
            : `<label class="sr-only" for="ageYears">周岁年龄</label>
          <div class="age-input"><input id="ageYears" name="ageYears" type="text" inputmode="numeric"
            value="${escape(state.draft.ageYears)}" placeholder="填写周岁年龄" autocomplete="off"
            aria-invalid="${invalid(state, "ageYears")}" aria-describedby="age-hint ageYears-error" />
            <span>周岁</span></div>
          ${fieldError(state, "ageYears")}`
        }
        <span id="age-hint" class="field-hint">当前服务适用年龄为${rules.minAge}—${rules.maxAge}周岁，
          日期按家庭所在地时区计算。</span></div>
      <div class="form-field"><label for="gender">性别 <span class="optional-label">可选</span></label>
        <select id="gender" name="gender" aria-invalid="${invalid(state, "gender")}" aria-describedby="gender-error">
          <option value="undisclosed" ${state.draft.gender === "undisclosed" ? "selected" : ""}>不透露</option>
          <option value="boy" ${state.draft.gender === "boy" ? "selected" : ""}>男孩</option>
          <option value="girl" ${state.draft.gender === "girl" ? "selected" : ""}>女孩</option>
        </select>${fieldError(state, "gender")}</div>
    </fieldset></form>
    <aside class="profile-note glass-card"><h2>这是你的专属档案</h2>
      <p>请监护人协助填写。儿童档案会在完成监护验证和必要服务确认后建立。</p>
      ${button("undo-profile", "撤销本次基本资料修改", locked, true)}</aside></div>`;
}

function pending(state: OnboardingState): string {
  const operation = state.operation;
  if (!operation || operation.status === "draft" || operation.status === "expired") return "";
  const complete = operation.status === "completed";
  const recovered = operation.payload === null;
  return `<section class="pending-card" aria-label="原操作状态"><h2>${complete ? "正在核对已提交档案" : "请先确认原操作"}</h2>
    <p>${
      complete
        ? "服务已记录提交，仍需成功读取有权访问的儿童档案后才能展示完成。"
        : operation.status === "prepared"
          ? "服务仅保存了提交准备，此状态不代表授权生效或档案创建成功。"
          : "网络结果尚未确认。请查询原操作，避免重复创建档案。"
    }</p>
    ${recovered && !complete ? "<p>刷新后未保存的资料不会恢复。请先查询，待原操作完成或过期后再处理。</p>" : ""}
    ${button("check", "查询操作状态", state.busy !== null || !networkReady(state), true)}
    ${
      operation.status === "prepared" && operation.payload && operation.prepared
        ? button("resume", "使用原提交继续", state.busy !== null || !networkReady(state), true)
        : ""
    }
    <p class="operation-id">操作标识：${escape(operation.operationId)}</p></section>`;
}

function consent(state: OnboardingState): string {
  const context = state.context;
  const locked = state.busy !== null || operationLocked(state);
  const synthetic = context?.dataOrigin === "synthetic";
  return `<div class="consent-content">
    ${pending(state)}
    ${contextReady(state) ? "" : loadingOrUnavailable(state)}
    <div class="consent-symbol" aria-hidden="true">${icon("sparkle")}</div>
    ${syntheticExplanation(state)}
    <div class="policy-list">${
      context?.documents
        .map(
          (document, index) =>
            `<button type="button" class="policy-card" data-document="${index}">
        <span class="feature-icon">${icon(index === 1 ? "shield-check" : "article")}</span>
        <span><strong>${escape(document.title)}</strong><span>查看完整${synthetic ? "测试说明" : "文档"}</span></span>
        ${icon("caret-right")}</button>`,
        )
        .join("") ?? ""
    }
      <button class="policy-card" type="button" data-action="data-use">
        <span class="feature-icon">${icon("list-checks")}</span>
        <span><strong>数据使用说明</strong><span>查看必要服务、可选用途及撤回方式</span></span>
        ${icon("caret-right")}
      </button>
    </div>
    ${context?.documents.length === 0 ? '<p class="field-error">完整文档暂不可用，不能提交。</p>' : ""}
    <form id="consent-form" novalidate><fieldset class="consent-fields"
      ${locked || !contextReady(state) ? "disabled" : ""}>
      <legend class="sr-only">用途选择与验证引用</legend>
      <label class="consent-option"><input type="checkbox" id="service" name="service" ${state.service ? "checked" : ""}
        aria-invalid="${invalid(state, "service")}" aria-describedby="service-error" />
        <span>${
          synthetic
            ? "我已阅读上述测试说明，同意仅用虚构资料完成本次必要服务测试。"
            : "我已阅读上述文档，同意在必要服务范围内处理本次儿童档案资料。"
        }<b>必选</b></span></label>
      ${fieldError(state, "service")}
      <label class="consent-option"><input type="checkbox" id="modelImprovement" name="modelImprovement"
        ${state.modelImprovement ? "checked" : ""} aria-describedby="model-hint modelImprovement-error" />
        <span>允许资料用于模型改进 <span class="optional-label">可选，默认关闭</span></span></label>
      <p id="model-hint" class="quiet">基础表达只需必要服务授权。个人声线另行征得同意。</p>
      ${fieldError(state, "modelImprovement")}
      <div class="verification-field"><label for="verificationRef">${synthetic ? "合成资料测试许可引用" : "监护验证引用"}</label>
        <input id="verificationRef" name="verificationRef" type="password" value="${escape(state.verificationRef)}"
          autocomplete="off" spellcheck="false" placeholder="填写受信渠道签发的引用"
          aria-invalid="${invalid(state, "verificationRef")}"
          aria-describedby="verification-hint verificationRef-error" />
        <p id="verification-hint" class="field-hint">${
          synthetic
            ? "由受控终端为当前账号与准确的虚构资料签发。网页不能签发测试许可。"
            : "由已接入的受信渠道提供，服务端核验身份、资料与有效期。"
        }</p>
        ${fieldError(state, "verificationRef")}</div>
    </fieldset></form>
    <p class="quiet consent-footnote">服务端完成监护验证，并在同一事务中建立档案、监护关系及同意记录。</p></div>`;
}

function complete(state: OnboardingState, celebrate: boolean): string {
  const child = state.child;
  if (!child) return loadingOrUnavailable(state);
  return `<section class="complete-content">
    <div class="complete-mark ${celebrate ? "celebrate" : ""}" aria-hidden="true">${icon("check")}</div>
    <h1 id="step-title" tabindex="-1">${child.dataOrigin === "synthetic" ? "测试档案已创建！" : "档案已创建！"}<br />欢迎加入声伴</h1>
    <div class="companion-scene complete-scene">${companionArtwork}</div>
    <div class="feature-shortcuts" aria-label="选择第一个体验">
      ${Object.entries(experiences)
        .map(
          ([entry, feature]) =>
            `<button type="button" data-feature="${entry}" ${state.busy ? "disabled" : ""}>
          ${icon(feature.icon)}<span>${feature.title}</span>
        </button>`,
        )
        .join("")}
    </div>
    <div class="completion-profile">
      ${
        child.avatarAssetId
          ? `<img src="/api/v1/assets/avatar/${encodeURIComponent(child.avatarAssetId)}"
            alt="已保存的头像" width="44" height="44" />`
          : ""
      }
      <p class="lead">${escape(child.nickname)}，我们一起慢慢来。</p>
    </div>
    <p class="quiet">开始体验时会切换为这位孩子的工作区。返回家长管理时需要监护人重新登录。</p>
    <button class="completion-help" type="button" data-action="microphone-info" ${state.busy ? "disabled" : ""}>
      ${icon("microphone")}录音前须知
    </button>
    ${state.notice ? `<p class="quiet"><a href="${escape(accountLink("child"))}">重新核对监护账号</a></p>` : ""}
    ${child.dataOrigin === "synthetic" ? '<p class="test-caption">这是一份合成资料测试档案，当前不开放真实儿童录音。</p>' : ""}</section>`;
}

export function screenContent(state: OnboardingState, celebrate: boolean): string {
  switch (state.step) {
    case 1:
      return welcome();
    case 2:
      return roles(state);
    case 3:
      return profile(state);
    case 4:
      return consent(state);
    case 5:
      return complete(state, celebrate);
  }
}

export function footer(state: OnboardingState): string {
  const busy = state.busy !== null || state.navigating;
  if (state.step === 1) return button("start", `立即开始 ${icon("arrow-right")}`, busy);
  if (state.step === 2)
    return button(
      state.adultPort ? "enter-adult" : "role-next",
      `${state.busy === "opening" ? "正在核对账号…" : state.adultPort ? `进入${adultPorts[state.adultPort].title}` : "下一步"}
        ${icon("arrow-right")}`,
      !state.role || busy || (state.adultPort !== null && !state.online),
    );
  if (state.step === 3)
    return `${button(
      "profile-next",
      `下一步 ${icon("arrow-right")}`,
      busy || !contextReady(state) || operationLocked(state),
    )}
    ${button("cancel", "暂不建档", busy, true)}`;
  if (state.step === 4) {
    const disabled =
      busy ||
      !contextReady(state) ||
      !state.online ||
      operationLocked(state) ||
      !state.service ||
      !state.verificationRef.trim() ||
      Boolean(state.notice?.retryAt && state.notice.retryAt > Date.now());
    return `${button(
      "submit",
      `${
        state.busy === "preparing"
          ? "正在准备提交…"
          : state.busy === "uploadingAvatar"
            ? "正在处理头像…"
            : state.busy === "creating"
              ? "正在创建档案…"
              : state.busy === "checking"
                ? "正在核对结果…"
                : "同意并继续"
      } ${icon("arrow-right")}`,
      disabled,
    )}
      ${button("decline", "暂不同意，返回修改", busy || operationLocked(state), true)}`;
  }
  return `${button(
    "enter",
    `${state.busy === "opening" ? "正在进入儿童工作区…" : "开始使用"} ${icon("arrow-right")}`,
    busy || !state.child || !state.online,
  )}
    ${returningToChildren() ? button("return-children", "返回孩子管理", busy || !state.child || !state.online, true) : ""}`;
}
