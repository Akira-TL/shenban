# H09 协同对象链接

日期：2026-12-01。本次仅新增 `frontend/src/grants/flow/recipient.ts`、`recipient.test.ts`、`recipient-view.ts` 和本文。没有修改已交付后端、工作区状态、表单、公共视图、客户端或 H09 控制器。

## 固定导出

`recipient.ts` 导出：

```typescript
interface RecipientTarget {
  readonly subjectType: "person" | "organization";
  readonly subjectId: string;
  readonly orgId: string | null;
}

parseRecipientLink(value: string, origin: string): RecipientTarget;
recipientLink(target: RecipientTarget, origin: string): string;
```

标识校验复用 `children/contracts.ts` 的 `isUuid`，输出 UUID 统一为小写。未使用业务 JSON 文本或编码的数据包。

`origin` 应由控制器传入当前页面的可信 `window.location.origin`，不能取自待解析链接。只接受 `http` 或 `https` 的站点根地址，允许末尾 `/`，禁止用户信息、密码、查询、片段及其它路径。

## 链接约束

解析器接收完整绝对链接，路径严格为 `/family`，与可信站点的协议、主机、端口同源。大小写主机及默认端口按原生 URL 规则规范化；不同协议或不同端口仍为外域。可清除粘贴时外围空白，不接受内部控制字符、反斜线、相对链接、路由变体或通过路径归一化绕行的地址。

查询参数仅允许 `subjectType`、`subjectId`、`orgId`、`childId`。参数解码后逐名检查，任何重复均拒绝，即使重复值相同；编码后重名也拒绝。额外的角色、范围、权限、令牌等字段不被忽略，而是拒绝整个链接。

真人对象必须明确提供合法 `orgId`，不能仅凭个人账号标识核对。机构对象的 `orgId` 可缺省或为空，输出为 `null`；提供时必须与该机构的 `subjectId` 相同。所有对象和机构标识均须符合 UUID 格式。

可选 `childId` 必须先验证格式，然后完全忽略。它不会出现在 `RecipientTarget` 中，也不用于切换、加载或管理孩子。更换链接中的有效儿童标识，解析结果仍为同一个协同对象。

用户信息、密码和片段一律拒绝，包含空用户信息的 `@` 和空片段的 `#` 也拒绝。检查保留了规范化前的这些边界，避免原生 URL 解析省略空值后误放行。

生成器再次验证对象及机构绑定，输出同源完整 `/family` 链接，只写入 `subjectType`、`subjectId` 和非空 `orgId`，不包含 `childId`、令牌或其它附加信息。传入的目标不被修改。

错误抛出带中文说明的 `Error`，不在错误消息中回显原始链接、口令或参数值。不存在任何请求、存储、导航、上下文切换或自动授权操作。

## 纯弹层

`recipient-view.ts` 导出 `renderRecipientDialog(state): HTMLDialogElement` 及 `RecipientDialogState`。状态固定为：

| 字段     | 类型                                            |
| -------- | ----------------------------------------------- |
| `value`  | 当前输入字符串                                  |
| `notice` | 既有 `ViewNotice`，即 `tone/message`，或 `null` |
| `busy`   | 父控制器真实核对请求的在途状态                  |

固定标识和动作：

| 元素       | 标识或动作                                                                  |
| ---------- | --------------------------------------------------------------------------- |
| 原生弹层   | `family-recipient-dialog`                                                   |
| 标题       | `family-recipient-title`，`tabindex=-1`                                     |
| 表单       | `family-recipient-form`，`data-action=recipient-check`                      |
| 链接输入   | `family-recipient-link`，`name=recipientLink`，`data-action=recipient-link` |
| 提交按钮   | `type=submit`，`data-action=recipient-check`                                |
| 取消与关闭 | `type=button`，`data-action=dialog-close`                                   |

标题为“核对协同对象”，字段标签为“协同对象链接”。指引为“请粘贴康复师、教师或机构提供的声伴协同链接”；说明为“链接只用于核对对象，孩子由你在本页选择。保存配置后仍需单独确认启用。”

弹层复用现有白蓝 `family-dialog`、标题、按钮、提示及输入样式，以及 Phosphor 图标；输入框使用现有48像素输入样式，按钮至少44像素。父页面须已经加载 H09 的既有样式和图标资源，本模块不新增样式、图片或整页设计图。

输入为原生 `type=url` 且 `required`，关闭自动补全、拼写检查和自动大写。渲染使用当前 `value`，错误时不自行清空或改写控制器输入；提示经既有安全文本节点呈现。`busy` 时禁用输入和按钮并标记真实忙碌状态，不创建延迟或成功结果。

函数只创建尚未挂载的原生弹层节点，不请求数据、不注册监听、不打开或关闭弹层。父控制器负责挂载、`showModal()`、原生 `cancel/close`、取消请求及焦点恢复。

## 控制器接线

1. `input` 事件只读取 `recipient-link` 对应输入，保存到控制器草稿。
2. 仅在 `family-recipient-form` 的 `submit` 中处理 `recipient-check`，立即 `preventDefault()` 并检查 `busy`；不要再在提交按钮的点击事件中重复提交。
3. 使用 `parseRecipientLink(value, window.location.origin)` 取得对象。失败时恢复可操作状态并保留输入、呈现中文错误。
4. 将解析结果与父页面当前选定的儿童标识组合，调用真实 `readGrantContext`。当前孩子来自工作区，不来自链接中的查询参数。
5. 只有真实上下文返回并核对通过，才进入实际对象的范围编辑。解析成功不证明对方身份、机构成员资格或授权已经有效；保存配置后仍须单独确认启用。

关闭和失败不会自动切换孩子、保存配置、建立家庭关系或启用授权。没有新增 UUID 输入表单或全局账号目录。

## 作者自测

解析和生成分别先写具有固定预期的失败用例，再完成对应实现；两个红阶段均实际失败后转绿。最终8项边界测试通过，覆盖规范化与儿童标识忽略、真人和机构绑定、同源协议与端口、错误路由、用户信息及空片段、重复和编码重名参数、角色/范围/令牌注入、坏 UUID 和非法站点地址。没有编写 DOM 结构镜像测试。

定向严格 TypeScript 检查包含三个新增文件，沿用项目严格编译选项和真实共享契约；格式化只处理本次三个程序文件和本文。每个文件小于450行，代码未超过120列，无 `any`、代码注释、请求、存储或事件监听。

测试命令：

```sh
cd /home/Akira/Projects/shenban/frontend
node --test --test-isolation=none --test-reporter=spec src/grants/flow/recipient.test.ts
```

本次仅作者自测，没有启动独立验收、浏览器或服务，也未调用 Git。完整浏览器交互、真实协同对象及 H09 控制器联动由父 Agent 接续验证。
