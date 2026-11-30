# 声伴全端整合开发需求文档

V1.0 · 2026年11月29日 · 产品 设计 客户端 服务端 算法 硬件 测试

将儿童表达与练习、家庭管理、专业评估、机构协同和模型运营统一为可实现、可追踪、可验收的产品契约。

5个角色端 · 73个主页面 · 77个补充状态 · 97组接口契约 · 40组跨端验收

开发评审基线：页面目标与工程契约已整合；新增规则以 INT 标记。12项决策须按开放门禁确认，不能把演示状态、示例分数或建议阈值当作真实结果或已批准标准。

Markdown 版 · 适合版本管理与研发协作 · 参考图来自原包

## 目录

- [01 文档基线与开发范围](#baseline)
- [02 跨端冲突与统一规则](#decisions)
- [03 身份 授权与数据边界](#roles)
- [04 跨端业务闭环](#flows)
- [05 服务端状态机与事务约束](#states)
- [06 全端交互和能力适配](#ux)
- [07 核心业务规则与计算口径](#domain)
- [08 数据字典与持久化约束](#data)
- [09 统一接口契约](#api)
- [10 隐私 安全与非功能要求](#safety)
- [11 内容资产和算法硬件依赖](#content)
- [12 测试矩阵与发布验收](#acceptance)
- [13 开发拆分与待确认决策](#delivery)
- [14 全页面开发规格](#pages)
- [15 来源追溯与需求覆盖](#trace)

> 本文由完整 HTML 版转换，正文与参考图完整保留。参考图位于同目录的 `prd_assets` 文件夹；转发时请一并携带，或使用配套 ZIP。全部规格直接展开，不依赖 HTML 的搜索与折叠功能。

<a id="baseline"></a>

## 01 文档基线与开发范围

声伴全端整合开发 PRD V1.0，日期 2026年11月29日。面向产品、设计、客户端、服务端、语音算法、硬件、测试与安全团队。目标是把儿童表达与练习、家庭陪伴、专业评估、机构协同和模型治理连接为可追踪的业务闭环。

本文件是整合开发基线，不是已上线能力清单。原材料明确为可操作原型与设计规格，账号、授权、模型服务、真实设备、统计和签发等仍存在缺口。文内“必须”定义目标验收要求；新增技术规则标为 INT 建议基线，需技术评审后冻结。待确认项不得由研发自行当作临床、法律或硬件事实。

| 来源代码 | 版本与内容 | 覆盖 |
| --- | --- | --- |
| S1 | 声伴儿童端 PRD v3，原型版本名仍为 v2 | 41主页面、77补充状态、166模块 |
| S2 | 声伴家长端 PRD V1.0，V5交互基线 | H01至H09、HMSG、HME，共11页 |
| S3 | 声伴康复师端 PRD V1.0 | T01至T08，共8页 |
| S4 | 声伴协同与运营管理端 PRD，20261129 | K01至K05及M01至M08，共13页 |
| 合计 | 四个压缩包，五个角色端 | 73主页面；不把弹层当作新增主页面 |

### 实施形态

沿用材料的移动 App 页面作为儿童及家长体验基准；康复师、协同、运营采用桌面 Web。响应式 H5 可承担试用和基础业务，但蓝牙、后台音频、系统权限和本地模型通过能力适配层实现，不保证浏览器与 App 功能等价。客户端框架、云厂商和硬件协议留给技术选型，不构成本文指定采购。

| 交付阶段 | 包含 | 不满足时的策略 |
| --- | --- | --- |
| R0 基础与核心闭环 | 认证与监护关系、逐对象授权、档案、确认式表达、预设TTS、基础训练、计划版本与任务流水、家长记录、审计 | P0安全、隔离、真实性用例不通过不开放真实儿童数据 |
| R1 专业与协同 | 识别适配、专业评估与签发、标注复核、批量分发、协同事项、真实内容与趋势、模型治理 | 量表、采集阈值或内容未审核的模块保持关闭 |
| R1 条件能力 | 个人声线、外接设备、OTA | 独立授权、平台能力、真实服务和硬件门禁全部通过后开放；不能阻塞基础表达 |
| R2 激励扩展 | 装扮兑换、勋章、伙伴成长细化 | 无真实账本时不显示虚构余额或排名 |

阶段是整合建议，不是已承诺排期；P0代表启用对应能力前必须满足的门禁，不能因为功能在R2就放松交易幂等或隐私要求。本文不新增现金支付、诊断工具、实时家校聊天、真人远程治疗、通用大模型开放聊天或未经授权的声音克隆。

<a id="decisions"></a>

## 02 跨端冲突与统一规则

以下规则覆盖同主题页面中的原型差异。原始字段和值保留在页面“来源记录”中，供核对而非直接复制上线。后续变更应修改本表、对应数据契约及验收用例，不能只改某一端文案。

| 编号 | 原材料差异 | 统一开发规则 | 状态 |
| --- | --- | --- | --- |
| INT-01 | 儿童昵称1至12字；家长最长20字符 | 建议统一昵称 trim 后1至12个Unicode码点；emoji组合不按视觉字数计。所有端共用校验；已有13至20字记录只读保留，编辑时提示缩短，不截断 | 产品确认 |
| INT-02 | 儿童年龄1至18岁；家长1至17岁 | 建议试点统一1至17周岁；优先存出生日期并按家庭时区计算年龄，允许仅年龄档。18岁存量不删除，只限制新建并进入成人适用性评审 | 专业及产品确认，阻断招募边界 |
| INT-03 | 儿童图片≤5MB且image/*；家长PNG/JPEG/WebP≤800KB | 统一允许JPEG/PNG/WebP原文件≤5 MiB，安全解码、剥离EXIF后生成≤800 KiB头像；SVG/GIF不接收；不默认留存原照片 | 技术建议 |
| INT-04 | 三端编辑同一计划且可发布 | 单儿童一个active计划版本；任何修改创建草稿，不改已发布快照。H/T/K共用revision与生效日策略；专业建议不被家长静默覆写，另记修改来源并通知 | 产品确认生效策略 |
| INT-05 | 儿童要求确认播报；其他现有实现可能有自动播报 | 本次以S1为准：所有ASR、快捷短语、手动修改均经C04显式确认；禁止高置信度自动外放 | 整合确定 |
| INT-06 | B识别档案与G个人声线命名接近 | RecognitionProfile与VoiceProfile独立模型、授权、状态、版本；H07仅管理识别适配；复用音频另验合成用途 | 整合确定 |
| INT-07 | 原型report/profile/annotation/goal为全局对象 | 按childId、assessmentId、sampleId、planVersionId归属；共享示例对象不得迁移为真实儿童记录 | 上线阻断 |
| INT-08 | 儿童模块C01-M05重复用于底栏与新入口 | 本文件采用CH-C01-04及CH-C01-05等顺序唯一需求号；同时保留原编号加名称溯源，不按原编号单独做数据库主键 | 整合确定 |
| INT-09 | 取消评估仍可继续；同儿童不同评估覆盖分数 | 取消和完成为终态；答案唯一键assessmentId+questionId；继续仅限未终态任务 | 上线阻断 |
| INT-10 | 冻结数据集可解冻改划分；训练可选验证集 | 冻结版本永久只读，修改新建版本；训练输入仅train，validation仅评估，test仅隔离验收；以说话人分组防泄漏 | 上线阻断 |
| INT-11 | 计划消息按列表位置路由 | 统一eventType+childId+resourceId+resourceVersion；点击时重新验权，禁止按第几条判断目的地 | 上线阻断 |
| INT-12 | K03撤回只改批次标签；发布无送达回执 | 服务端撤销未来未开始实例，已开始/已完成保留；发布成功、投递成功、端接收、用户阅读分别记录 | 整合确定 |
| INT-13 | 各端固定78%、86%、76%、55.2%等 | 全部删除生产兜底示例值；统一统计窗口和分母。完成率、ASR指标、人工分和算法分不互换 | 整合确定 |
| INT-14 | 家长归档至少保留一儿童，删除语义不清 | 建议允许归档最后一关联，展示无儿童空态；归档不删数据、不影响其他有效监护人。删除另走受控请求 | 产品确认 |
| INT-15 | S1删除手机号验证码登录补充页；全端又缺认证 | 保留删除决定，不重建A01-S2；通过独立身份服务和监护验证流程接入。具体认证方式未确定，不能以角色卡替代登录 | 身份方案上线阻断 |
| INT-16 | 冻结/批准/灰度状态用本地布尔和复选框模拟 | 后台用资源版本、独立审核人、证据快照、调度器回执和审计；复选框不能代替检测 | 上线阻断 |

<a id="roles"></a>

## 03 身份 授权与数据边界

INT 安全基线：角色权限 ∩ 组织成员有效性 ∩ 对象归属 ∩ 有效监护授权 ∩ 使用目的 ∩ 资源状态，全部满足才允许操作。前端隐藏按钮仅改善体验，服务端每次读取、写入、试听、下载和异步执行均重新验权。

| 角色 | 可见范围 | 允许操作 | 禁止或附加门禁 |
| --- | --- | --- | --- |
| 儿童受限会话 | 监护人激活的单一childId | 表达、练习、绘本、个人进度；提交自己的确认结果 | 不能授权他人、签发报告、修改组织角色；解绑、声线启用等需监护确认 |
| 监护人 | 有效guardian_child关系中的儿童 | 档案、家庭记录、家庭计划、逐对象授权、导出和删除申请 | 专业签发结论只读；无法授予超出本人管理权的权限 |
| 康复师 | 本机构成员资格且被授权的儿童 | 评估、标注、专业计划、报告草稿 | 签发需资格与独立复核；原音需单独范围；不能自授数据改进用途 |
| 协同人员及教师 | 所属机构/班组且在授权对象范围内 | 只读报告投影、训练进度、计划分发、事项 | 进入T02/T07只读投影不获得康复师编辑权；教师不默认见原音 |
| 算法研发 | 授权项目的脱敏数据版本和模型产物 | 训练申请、评测、发布申请 | 不能自审发布、默认不能访问儿童实名档案；数据使用须有效用途 |
| 数据标注 | 分配的sampleId集合和最小上下文 | 标注及按权限复核其他人的标注 | 不得读取全部儿童资料；自己提交的修订不能自审 |
| 运营支持 | 服务监控与脱敏日志 | 告警处置、经授权导出 | 无原音和自由表达全文；不能默认批准模型发布 |
| 审核员及发布执行人 | 被授权模型/环境 | 独立审批；执行人按批准版本灰度/回滚 | submitterId≠reviewerId；审批内容变化即失效 |
| 机构或平台管理员 | 明确组织和资源范围 | 成员邀请、角色分配、停用、审计 | 不因管理员身份自动获得儿童原音；保护最后管理员，禁止权限自提升 |

### 授权模型

Grant按childId+subjectType+subjectId独立管理，subjectType为person或organization。scope包含report.read、plan.read、plan.write、progress.read、audio.read等动作，界面仍展示评估报告、训练计划、训练进度、原始音频；写权限单独确认，不能从“看计划”推定。purpose为service、recognition_adaptation、voice_synthesis、model_improvement；后两类默认关闭，声线合成必须独立同意。组织授权对成员只给其角色允许的子集，不扩散到其他组织。

### 授权生效与撤回

配置范围不会自动启用；启用时验证监护关系、政策版本、对象、用途、有效期。expiresAt为exclusive截止时刻；界面选择某日时转换为家庭时区次日00:00的UTC时间。撤回事务先标revoked并提升grantVersion，再失效缓存和新媒体访问，取消未执行数据任务，写入审计；在途任务执行前再检查。已下载副本不能声称远程擦除，应记录导出并履行后续通知。

### 家庭与组织关系

家庭是儿童数据所有权域，机构是受授权处理域；不因“转交儿童”修改所有权。组织请求的orgId由会话上下文与成员关系确认，不能信任客户端自报tenantId。共享对象读取始终以childId和Grant联查。多个监护人的添加、争议和最高管理权归属需身份政策确定，在确定前只允许主监护人邀请、撤销和批准删除。

### 媒体与会话

敏感媒体经鉴权代理流式读取或支持即时撤销的媒体网关；单纯未过期的存储签名URL无法保证撤销立即生效，不得采用这种方式宣称达标。网页不将长期令牌、原音或报告明文写localStorage；移动端使用系统安全存储。切换儿童时取消旧请求、停止媒体、清空旧儿童详情后再加载，迟到响应按contextId丢弃。

<a id="flows"></a>

## 04 跨端业务闭环

| 流程 | 页面链路 | 数据与事件顺序 | 异常与不变式 |
| --- | --- | --- | --- |
| FL-01 注册 | A01→A02→A03→A04→A05→C01 | 成人认证→监护关系验证→必要同意→创建档案及关系事务 | 任一步失败保留非敏感草稿，不显示完成；拒绝可选用途仍可用基础表达 |
| FL-02 表达 | C01→C02→C03→C04↔C05→C06→H08 | 上传已提交片段→ASR原文→用户确认文本版本→TTS播放回执→记录 | 取消不接受迟到识别；断连不自动外放；rawText永不被纠正覆盖 |
| FL-03 识别适配 | B01至B06↔H07→M03/M02 | 采集批次→质量检查→样本确认→适配Job→验证→候选RecognitionProfile→启用 | 样本不足不可提交；任务失败保留合格样本；停用模型不等于删除样本 |
| FL-04 个人声线 | G01→G02→G03→G04→可选G05/G06 | 独立合成同意→样本→VoiceJob→安全验证→ready→监护人启用→保存默认声线 | 未ready不可选；拒绝或撤回仍有预设声线；复用B音频再次验用途 |
| FL-05 计划训练 | T08/H05/K03→D01至D08/E03→H01/H04/T01/K04 | 草稿→发布快照→排程实例→儿童接收→会话/题目结果→完成事件→统计及奖励 | 编辑冲突409；部分分发逐人记录；未同步不能发已到账奖励 |
| FL-06 评估报告 | T03→T04→T05/T06→T07→H06/K02 | 评估任务→逐题答案→计算结果→草稿→独立复核→签发不可变快照→通知 | 取消终态；不把示例五题结果折算为临床评分；家长记录另存 |
| FL-07 人工标注 | T05→T06→M04→M03 | 原始样本→标注修订→独立复核→标注库→有用途授权后选入数据集 | 标注通过不等于已授权训练；授权撤回触发样本与衍生物影响分析 |
| FL-08 机构协同 | H09→K01/K02→K03/K05→T/H | 监护授权→组织及成员校验→分发或事项→负责人处理→关闭结果 | 分配事项不授予权限；转交负责人失权时提示重新分配 |
| FL-09 模型上线 | M04→M03→M02→M06→M05/M07 | 冻结数据集→训练与评测→申请及证据→独立审批→灰度观察→全量→持续监控 | 任一授权/质量/回滚门禁失效阻断；回滚须服务回执而非改标签 |

所有跨端跳转携带稳定资源ID和来源路由，不传可编辑角色身份。接收端重新验权；权限不足展示403空态并允许返回，不能回退成演示数据。通知发送失败不撤销已提交业务事务，由Outbox重试；同一eventId去重。

<a id="states"></a>

## 05 服务端状态机与事务约束

INT 统一状态码建议。中文界面可本地化，数据库与接口不得保存中文展示文本作为状态。除明示的重开流程外，终态只读；非法迁移返回409 STATE_TRANSITION_INVALID并保留原数据。

| 资源 | 正常迁移 | 失败或取消 | 校验约束 |
| --- | --- | --- | --- |
| 录音及表达 | idle→permission_pending→recording→captured→uploading→recognizing→awaiting_confirmation→synthesizing→playing↔paused→completed | 权限拒绝回idle；取消/中断→cancelled；上传/识别/合成失败→failed并保留可恢复草稿；recording时禁止示范播放 | 确认版本+sessionId校验；完成仅由真实播放结束或有效设备回执 |
| 采集样本 | local_draft→uploaded→quality_pending→accepted或rejected→confirmed | 重录产生新attempt；旧confirmed在新样本确认前不替换；删除后不计数 | 唯一collectionId+itemId有效确认版本；质量原因与算法版本必存 |
| 适配及声线任务 | queued→running→validating→succeeded；任一非终态→cancel_requested→cancelled | failed可新建关联重试任务；accepted不等于started；取消失败不能显示cancelled | 服务端jobId权威；进度可null；就绪和启用是两个状态 |
| 计划与分发 | draft→published→superseded或withdrawn；delivery pending→delivered→acknowledged | 撤回请求期间withdrawing；失败回published并记失败；部分批次completed_with_errors | published内容不可变；版本递增仅成功提交一次 |
| 训练实例 | scheduled→in_progress→completed；scheduled→withdrawn/expired | in_progress可暂停/恢复；评估失败题目标unscored；重复完成返回原结果 | 跳题不是完成；无评分不强制为0；撤回不抹除已开始和完成 |
| 评估任务 | not_started→in_progress↔paused→completed；非终态→cancelled | 已取消和已完成不允许继续；新评估复制方案而不复制答案 | 完成先校验所有必答项，未评分观察仍可独立存草稿 |
| 标注修订 | draft→submitted→approved或returned→新draft | 只能独立审核；退回理由必填；审批后修改产生新修订 | approved不可覆盖原识别证据；复核引用确切revision |
| 报告 | draft→in_review→approved→signed；in_review→returned→draft | 签发后修改创建version+1草稿；签发前内容变动使审批失效 | signed快照不可改；signedBy/reviewedBy/serverTime及hash留存 |
| 协同事项 | open→in_progress→closed；closed→open | 关闭必填结果；重开必填原因；转派需有权限ownerId | 历史追加；截止过期标记overdue不改变业务状态 |
| 数据集 | draft→in_review→approved→frozen；任意可用态→blocked | 冻结内容、split和manifest不变；修改新版本重审；撤回标blocked不擦掉历史 | train/validation/test按speakerKey跨版本隔离 |
| 训练调度 | pending_dispatch→queued→running→succeeded/failed；非终态→cancel_requested→cancelled | 超时查询权威调度器；重试新runId并重新验权，原记录保留 | 训练数据只能train；验证集仅evaluation配置 |
| 发布 | pending_review→approved/rejected→deploying→canary→promoting→full | canary/full→rolling_back→rolled_back或rollback_failed；批准过期需重新审核 | 首次0<ratio<100；每次放量都验证观察窗和健康证据，内容变化作废审批 |
| 成员邀请 | invited→active→suspended或expired；suspended→active需仍有效 | 邀请过期/撤销不可接受；恢复不能绕过邀请接受和身份验证 | 停用撤销会话；最后管理员不得停用 |
| 授权 | configured→active→revoked或expired | 配置保存与启用分离；扩范围须再次确认，缩范围立即收紧 | revoked不自动恢复；重新同意生成新版本 |
| 设备 | disconnected→scanning→pairing→authenticating→connected | 扫描超时回disconnected；断连停止发送与播放；OTA updating→verifying→ready或recovery_required | 设备能力读取及握手成功才connected；ACK含commandId及真实参数 |

### 一致性和重试

所有创建、发布、完成、签发、兑换、导出、分发及调度操作接受Idempotency-Key。相同操作者、路由、键、请求哈希返回同一资源；同键异载荷409。建议去重记录保留7天，任务完成与奖励另有永久业务唯一键。更新使用If-Match或expectedRevision，数据库事务CAS校验；冲突返回最新revision而不覆盖本地草稿。业务提交与Outbox同事务，事件消费者按eventId幂等。

<a id="ux"></a>

## 06 全端交互和能力适配

| 主题 | 统一要求 |
| --- | --- |
| 儿童导航 | 对话C01、训练D01、绘本E01、成长F05、我的F01；成长是勋章墙而非家长报告。C01/F01双建档入口首屏可见，卡高≥78 CSS px，触控区域≥48×48。 |
| 家长导航 | 首页H01、训练H05、报告H06、消息HMSG、我的HME；不添加体验设置或动效调试菜单。 |
| 返回 | 有历史回真实来源；B01直链兜底C01，G01兜底F01，成人子页兜底各端首页。跨儿童导航先确认未保存修改。取消编辑不写入，切页停止媒体。 |
| 页面状态 | 每个远程页面至少实现loading、ready、empty、error、forbidden、stale/offline；列表分页追加失败保留已加载项。不能拿示例数填空态。 |
| 表单 | 统一trim、长度及整数校验；错误定位字段、保留输入、中文说明。提交期间禁重入，不以560ms等演示延迟作为保存成功依据；超时提供查询状态而非盲目新建。 |
| 日期 | 存UTC时间戳及IANA timezone；展示家庭/组织时区，默认Asia/Shanghai。时间查询[start,end)，日期选择包含末日后转换；未来观察日期默认不允许。 |
| 布局 | 移动390×844为设计基准；验收320/390/430/698宽及软键盘、安全区、横竖屏、200%文字缩放。桌面验收1280/1440/1920宽。长表可局部横向滚动，不能缩小全文字。 |
| 无障碍 | 成人触控≥44×44；可见焦点、键盘操作、弹层焦点锁定与恢复、明确标签；错误不只靠颜色。录音支持点按启停，不能只支持按住手势。 |
| 动效 | 普通前进280ms；按钮120至140ms；弹层220至300ms；图表仅在真实数据就绪后600至750ms绘制。录音脉冲仅随真实录制开始；prefers-reduced-motion时取消循环和位移。欢迎功能介绍保持静态。 |
| 互斥媒体 | 统一AudioSession管理示范、录音、原音试听、TTS与设备播放；页面离开、系统中断、锁屏或退后台默认停录，未提交片段不上传。后台播报仅在平台策略和用户明确允许时支持。 |
| 平台适配 | Web能力不足时隐藏不可用扫描控件并解释，保留文字/短语/本机播放；App分别处理Android附近设备权限和iOS蓝牙权限。权限拒绝、永久拒绝和系统不支持分别说明，不循环弹窗。 |

### INT 默认限额建议

表达及单条采集最长60秒；表达确认文本1至500码点；识别等待15秒提示慢、30秒终止等待并可查询/重试；设备扫描30秒，指令ACK等待5秒。以上为可配置工程建议，不是材料既定算法阈值。音频编码按客户端能力协商，上传服务安全解码后转内部标准格式；建议内部16kHz单声道PCM，声线服务若要求更高采样率不得从低采样率伪恢复。单文件上传建议≤20 MiB并校验真实解码时长。

<a id="domain"></a>

## 07 核心业务规则与计算口径

### 表达与记录

ExpressionSession区分rawText、candidates、editDraft、confirmedText和confirmedRevision。候选只来自真实识别结果，不按情绪推断未说内容。确认动作固定文本哈希与声线版本，TTS只接受该确认版本；重复播放可生成新PlaybackAttempt，不重复创建表达记录。H08修改仅新增人工修订和分类，原文不可变；原音缺失则隐藏原音按钮或明确显示合成音试听。记录类别为daily、training、custom。

### 训练排程和计划竞争

INT建议：任务保留name、contentVersionId、weekdayMask、minutesPerDay；每周天数days为weekdayMask计数，避免“每周3天”无法生成哪三天的实例。开始/结束日期、家庭时区及生效日必填；默认下一本地日生效，可明确选择今天且仅替换未开始实例。全儿童同一时刻只存在一个active计划；H/T/K修改相同draft通过revision冲突解决。专业来源计划修改后记录derivedFromPlanVersionId，通知原专业负责人；不冒充专业签发。

### 发布与批量撤回

发布预览必须显示目标儿童、版本、任务、频次、每周预计分钟数及生效区间；任务必须至少一条且引用已审核资源。发布返回planVersionId与deliveryId，不宣称已阅读。批次冻结模板快照、目标集合与预期版本，逐儿童事务；失权或并发冲突仅失败该对象。默认不全选，明确选择目标并二次确认。仅重试失败项，已成功对象保持版本不变。撤回精确按planVersionId及effectiveAt作用于scheduled实例；已完成/进行中保留且有撤回原因。

### 训练完成与激励

TrainingAttempt记录sessionId、taskInstanceId、itemId、contentVersion、评分版本与状态。任务实例的completionPolicy由审核过的课程定义，包含必练项和允许跳过项；不能以点击下一题当完成。会话有效时长扣除暂停、后台及重复区间，取客户端单调时钟与服务端合理性校验。完成事件唯一键taskInstanceId+completion；奖励账本唯一键childId+sourceEventId+ruleVersion。离线完成展示待同步，服务确认后才入账。自由表达次数不直接成为可无限刷取星星的依据。

### 评估与报告

正式量表必须拥有scaleId、version、许可与适用人群、题目、计分说明、缺失题处理及解释边界。原型五题和0至3人工评分只可用于明确标记的演示量表，不能自动生成临床总分。每题观察草稿不依赖是否已评分；完成检查必答项及记录归属。独立复核后才能签发；报告持久化评估快照、算法版本、分数来源、作者、复核人、签发人、时间及内容哈希。家庭观察不修改签发内容。

### 数据集与模型治理

入训练集前逐样本验证监护用途同意、有效期、来源质量和标注审批。使用不可逆内部speakerKey进行训练/验证/测试说话人分组隔离，跨版本检查泄漏；不在界面暴露声纹或儿童实名。冻结记录manifest哈希、资源清单、授权快照及验证报告；运行时再次检查实时授权。撤回触发停止新训练、影响分析及关联模型受控停用/重训决策，不宣称已训练参数自动删除。

### 发布和回滚

发布申请绑定artifactHash、datasetVersionIds、evaluationReportId、consentSnapshotId、baselineDeploymentId和目标环境。审批后产物、数据或证据变化需重新审批；灰度各步均需健康观察证据，首次不能100%。具体比例阶梯、观察窗和质量阈值见待确认项，未配置不允许发布。回滚执行记录旧/新部署ID、原因、执行人、调度回执；失败告警并保留真实流量状态。

| 指标 | 统一计算 | 空值和展示 |
| --- | --- | --- |
| 训练完成率 | completed实例数 / 有效计划实例数 ×100%；按同儿童或授权群组、同周期；撤回且未开始实例排除 | 分母0显示暂无安排，非100%；群组按总完成数/总实例数而非平均儿童百分比 |
| 训练时长 | 有效训练会话区间去重求秒数，除60显示分钟；计划预计负担另算Σdays×minutes | 真0显示0；采集缺失/未同步显示未知或待同步，不混为0 |
| 连续训练天数 | 家庭时区内存在至少一个有效完成事件的连续自然日；同日多次不重复加天 | 允许按补传事件发生日期修复，校验异常时间；奖励不随修复重复发 |
| 能力指标 | 量表/算法版本、任务来源、样本n、量纲、周期与更新时间随值返回 | 样本不足返回null+reason，不填固定分或从ASR置信度折算 |
| ASR质量 | 默认报告CER=(替换+删除+插入)/参考字符数，附规范化版本；必要时另报告WER | 不把1-CER无说明写为准确率；相同数据集、分群、规范化才能对比 |
| 周期变化 | 同比较同儿童/同群组/同指标的上一等长窗口；增长率=(本期−基期)/基期 | 基期0或缺失不算增长率；百分比指标差值标百分点 |
| 服务成功率 | 业务成功请求数/纳入统计请求数；客户端取消单列；重复幂等请求不重复记业务量 | 每个指标附统计窗口、排除项、样本量及数据更新时间 |
| 延迟p95 | 明确服务接收至结果就绪或端到端起止点；对同服务/版本/环境的请求分布计算 | 不平均各机器p95；流式首包与完成延迟分开 |
| 告警 | pending→firing→acknowledged→resolved；自动恢复来自监控回执 | 接单不等于恢复；去重key=规则+资源+窗口 |

<a id="data"></a>

## 08 数据字典与持久化约束

INT 建议逻辑模型，不指定数据库产品。ID统一为服务端生成的不透明UUID字符串；int均为整数；timestamp为RFC3339 UTC；date为YYYY-MM-DD；?代表可空，否则必填。枚举详见状态机。业务实体统一含createdAt、updatedAt、createdBy；可变实体含revision，未在每行重复。字符串长度按Unicode码点；文本统一NFC及trim后校验。

| 实体 | 字段 类型和范围 | 唯一键及业务约束 |
| --- | --- | --- |
| User | userId:ID; identityProvider:string; identitySubject:string; displayName:string≤30; status:enum; verifiedAt:timestamp? | provider+subject唯一；不存明文验证码或密码；登录方案另评审 |
| Membership | membershipId:ID; userId:ID; orgId:ID; role:enum; resources:ID[]; actions:string[]; status:enum; expiresAt:timestamp; revision:int | 角色与资源均受可授予权限上限约束；支持邀请生命周期 |
| Child | childId:ID; ownerFamilyId:ID; nickname:string[1,12]; birthDate:date?; ageYears:int[1,17]?; gender:boy\|girl\|undisclosed; avatarAssetId:ID?; status:active\|archived | birthDate与ageYears至少一项；性别默认undisclosed；不含主要表达情况或自动诊断字段 |
| GuardianChild | relationshipId:ID; guardianId:ID; childId:ID; role:primary\|co_guardian; status:pending\|verified\|revoked; verificationRef:ID; verifiedAt:timestamp? | 有效监护关系单独验证，不能从child创建者字段推定所有访问权限 |
| Consent | consentId:ID; childId:ID; guardianId:ID; purpose:enum; policyVersion:string; evidenceRef:ID; grantedAt:timestamp; expiresAt:timestamp?; revokedAt:timestamp? | 必要服务、适配、声线合成、模型改进分别记录；政策不可变版本 |
| Grant | grantId:ID; childId:ID; subjectType:person\|organization; subjectId:ID; scopes:string[]; purposes:string[]; consentId:ID; expiresAt:timestamp; status:enum; revision:int | 同对象独立；范围非空；当前版本唯一；缩权/撤销即时强制 |
| Scene | sceneId:ID; childId:ID?; name:string[1,12]; phrases:string[1,30][1..4]; source:system\|custom; revision:int | 系统八场景；自定义按childId+规范化名称唯一；取消候选不保存 |
| Recording | recordingId:ID; childId:ID; consentIds:ID[]; purpose:enum; mime:string; byteSize:int; durationMs:int; sampleRate:int; channels:int; storageKey:secret; sha256:string; retentionUntil:timestamp; status:enum | 只返回鉴权媒体路径，不返回storageKey；服务器解码和哈希为准；删除有tombstone |
| Collection | collectionId:ID; childId:ID; kind:recognition\|voice; collectionPlanVersionId:ID; status:enum; confirmedItemIds:ID[]; revision:int | 计划决定目标数和最低条件；不硬编码20/30/10或10为算法要求 |
| Sample | sampleId:ID; collectionId:ID?; childId:ID; recordingId:ID; itemId:ID; attemptId:ID; quality:{status,reasons,metrics,algorithmVersion}; confirmed:bool | itemId归属计划；合格计数只统计当前有效且confirmed样本 |
| Inference | inferenceId:ID; sampleId:ID?; sessionId:ID?; modelVersionId:ID; rawText:string; confidence:number[0,1]?; segments:{startMs,endMs,phoneme}[]; createdAt:timestamp | 模型原始输出不可变；置信度允许null；片段0≤start<end≤duration |
| ExpressionSession | sessionId:ID; childId:ID; sceneId:ID; source:audio\|text\|phrase; recordingId:ID?; rawText:string?; candidates:string[]; confirmedText:string[1,500]?; confirmedRevision:int?; status:enum | 取消会话不接受迟到推理；记录与播报绑定确认版本 |
| ExpressionRecord | recordId:ID; childId:ID; sessionId:ID; rawText:string?; confirmedText:string; category:daily\|training\|custom; durationMs:int?; recordingId:ID?; occurredAt:timestamp; revision:int | rawText不可被PATCH；修订留历史；duration缺失为null而非假秒数 |
| PlaybackAttempt | playbackId:ID; sessionId:ID; confirmedRevision:int; voiceVersionId:ID; target:phone\|device; deviceId:ID?; status:enum; startedAt:timestamp?; endedAt:timestamp?; errorCode:string? | 一次真实播放一记录；设备accepted和played区分 |
| RecognitionProfile | profileId:ID; childId:ID; version:int; modelVersionId:ID; sourceSampleIds:ID[]; consentId:ID; status:pending\|ready\|disabled\|revoked; active:bool | 每儿童独立；启用前验证模型质量；不改变voiceId |
| VoiceProfile | voiceId:ID; childId:ID?; version:int; kind:preset\|personal; consentId:ID?; sourceSampleIds:ID[]; safetyReportId:ID?; status:enum; enabled:bool | 个人声线需本人及监护授权与ready；预设不继承个人授权 |
| Job | jobId:ID; childId:ID?; kind:recognition_adaptation\|voice_build\|export\|deletion; inputSnapshot:object; status:enum; progress:number[0,100]?; parentJobId:ID?; resultRef:ID?; errorCode:string? | 无可靠进度返回null；重试新job关联父job，重复提交同幂等键不新建 |
| PlanVersion | planId:ID; planVersionId:ID; childId:ID; version:int; revision:int; source:guardian\|therapist\|batch; authorId:ID; derivedFrom:ID?; goal:string[1,2000]; startDate:date; endDate:date; timezone:string; tasks:PlanTask[]; status:enum | 草稿revision递增；已发布version不可变；单childId仅一个active版本 |
| PlanTask | planTaskId:ID; name:string[1,40]; contentVersionId:ID; weekdayMask:int[1,127]; days:int[1,7]; minutesPerDay:int[1,60]; completionPolicyId:ID | days=weekdayMask位计数；任务资源必须已审核；每日总时长阈值未冻结时仅提醒不宣称安全剂量 |
| TaskInstance | taskInstanceId:ID; childId:ID; planVersionId:ID; planTaskId:ID; scheduledDate:date; status:enum; completionEventId:ID? | 唯一planVersionId+planTaskId+scheduledDate；已开始/完成不随撤回删除 |
| TrainingSession | trainingSessionId:ID; childId:ID; taskInstanceId:ID?; startedAt:timestamp; activeIntervals:interval[]; endedAt:timestamp?; effectiveDurationMs:int; status:enum | 按区间去重计时；离线operationId唯一；自由练习可无计划实例 |
| TrainingAttempt | attemptId:ID; trainingSessionId:ID; itemId:ID; contentVersionId:ID; recordingId:ID?; score:number?; scoreVersion:ID?; status:valid\|unscored\|invalid\|skipped; reasons:string[] | 无有效录音不计错误分；重试独立attempt不覆盖历史 |
| Assessment | assessmentId:ID; childId:ID; type:articulation\|expression_social\|reassessment; scaleVersionId:ID; reason:string[1,1000]; status:enum; cursor:ID?; revision:int | 类型必须对应已批准量表；取消原因留存；新任务答案为空 |
| AssessmentAnswer | assessmentId:ID; questionId:ID; score:int?; observation:string≤2000; recordingId:ID?; revision:int | 联合唯一assessmentId+questionId；演示评分0至3，正式范围由量表定义 |
| AnnotationRevision | annotationId:ID; childId:ID; sampleId:ID; revision:int; confirmedText:string[1,100]; types:(substitution\|omission\|addition\|other)[]; note:string≤1000; status:enum; authorId:ID; reviewerId:ID? | other必须说明；允许types为空表示无错误/文本纠正；不得自审 |
| ReportVersion | reportId:ID; reportVersionId:ID; childId:ID; assessmentId:ID?; period:{start,end,tz}; version:int; revision:int; scores:Metric[]; conclusion:string[1,10000]; status:enum; reviewedBy:ID?; signedBy:ID?; signedAt:timestamp?; snapshotHash:string? | 签发不可变；签发前重新核验儿童、量表、复核人和版本 |
| FamilyObservation | observationId:ID; childId:ID; authorId:ID; date:date; text:string[1,2000]; revision:int | 日期不晚于家庭今天；独立于报告签发版本 |
| BatchDistribution | batchId:ID; templateSnapshot:PlanVersion; targetChildIds:ID[]; results:{childId,status,planVersionId,errorCode}[]; status:enum | 子对象单独事务；失败重试不增加成功对象版本 |
| Collaboration | collaborationId:ID; orgId:ID; childId:ID; title:string[1,80]; ownerId:ID; deadline:date; note:string≤2000; result:string≤2000; status:enum; revision:int | 新建截止日≥机构今天；改为过去日期需理由及权限；关闭/重开留原因 |
| ContentVersion | contentId:ID; versionId:ID; type:phoneme\|word\|sentence\|book\|scenario\|avatar\|outfit\|badge; locale:string; ageRange:object; assets:ID[]; licenseRef:ID; reviewStatus:enum; completionPolicy:object? | 已发布版本不可变；书籍每页文字、插画、音频匹配；内容下架保留历史引用 |
| ReadingProgress | childId:ID; bookVersionId:ID; pageIndex:int; toolDraft:object?; revision:int | 页码范围由该版本pages.length决定；草稿按页隔离 |
| RewardLedger | entryId:ID; childId:ID; sourceEventId:ID; ruleVersionId:ID; delta:int; balanceAfter:int≥0; createdAt:timestamp | 不可变账本；兑换原子扣减+入拥有清单；禁现金支付 |
| DeviceBinding | bindingId:ID; childId:ID; guardianId:ID; deviceId:ID; protocolVersion:string; capabilities:string[]; status:enum; pairedAt:timestamp | 设备物理确认及认证；同device绑定限制由协议策略确认 |
| DatasetVersion | datasetId:ID; datasetVersionId:ID; name:string[1,80]; split:train\|validation\|test; sampleIds:ID[]; manifestHash:string; consentSnapshotId:ID; isolationReportId:ID; status:enum | 样本数由清单计算；冻结不可修改；授权撤回立刻blocked |
| TrainingRun | runId:ID; name:string[1,60]; modelFamily:string; trainDatasetVersionId:ID; validationDatasetVersionId:ID?; seed:int[0,2147483647]; codeCommit:string; parameters:object; parentRunId:ID?; status:enum | 训练只能train；重试重新检查授权；产物关联hash与评估 |
| ModelVersion | modelId:ID; family:general_asr\|personal_asr\|pronunciation\|tts; versionId:ID; artifactHash:string; datasetVersionIds:ID[]; metrics:Metric[]; evaluationReportId:ID | 版本字符串不是全局主键；双版本比较必须同家族同评测口径 |
| Release | releaseId:ID; modelVersionId:ID; environment:string; baselineDeploymentId:ID; evidenceSnapshotId:ID; submitterId:ID; reviewerId:ID?; state:enum; ratio:number[0,100]; revision:int | 仅真实部署回执更新生效比例；独立审批、健康证据和回滚可用性 |
| Notification | notificationId:ID; recipientId:ID; eventId:ID; eventType:string; childId:ID?; resourceId:ID; resourceVersion:int?; readAt:timestamp?; createdAt:timestamp | recipientId+eventId唯一；内容最小化；目标路由白名单 |
| AuditEvent | auditId:ID; actorId:ID; orgId:ID?; childId:ID?; resourceType:string; resourceId:ID; action:string; diff:object; purpose:string?; requestId:ID; serverTime:timestamp; result:string | 追加式；diff默认只存字段名、版本和安全摘要，敏感正文独立加密历史而不进入通用日志 |
| Metric | key:string; value:number?; unit:string; sampleCount:int; period:{start,end,timezone}; calculationVersion:string; updatedAt:timestamp; reason:string? | 样本不足或未知value=null；不得回填示例分 |
| ExportRequest | exportId:ID; requesterId:ID; childId:ID?; resourceType:string; filterSnapshot:object; format:json\|pdf; purpose:string[1,200]; status:enum; expiresAt:timestamp; fileRef:ID? | 生成前和下载时双验权；导出包含版本、范围及时间；原音不随普通记录导出 |
| Invitation | invitationId:ID; inviterId:ID; inviteeIdentityHash:string; targetType:family\|organization; targetId:ID; role:enum; scopes:string[]; expiresAt:timestamp; acceptedBy:ID?; status:invited\|accepted\|expired\|revoked | 一次性令牌只存哈希；接受者身份匹配；邀请不自动授予儿童原音范围 |
| Alert | alertId:ID; ruleVersionId:ID; resourceId:ID; environment:string; severity:critical\|high\|medium\|low; state:enum; firedAt:timestamp; acknowledgedAt:timestamp?; resolvedAt:timestamp?; ownerId:ID?; revision:int | 去重规则+资源+窗口；恢复时间仅由监控结果写入，接单不能自动恢复 |
| Entitlement | entitlementId:ID; childId:ID; itemId:ID; sourceEventId:ID; acquiredAt:timestamp; slot:string? | childId+itemId唯一；兑换扣款与获取同事务；装备引用有效拥有记录 |
| BadgeUnlock | unlockId:ID; childId:ID; badgeId:ID; ruleVersionId:ID; conditionProgress:object; unlockedAt:timestamp?; celebrationSeenAt:timestamp? | childId+badgeId+ruleVersionId唯一；所有条件满足才解锁，查看不再发奖励 |
| DeliveryReceipt | deliveryId:ID; eventId:ID; recipientId:ID; targetClientId:ID?; state:pending\|sent\|delivered\|acknowledged\|failed; attempts:int; deliveredAt:timestamp?; acknowledgedAt:timestamp? | 发布事务成功、渠道送达、客户端接收和用户阅读分别记录；失败可退避重试 |
| DeviceCommand | commandId:ID; deviceId:ID; type:string; desiredValue:object; state:queued\|sent\|acknowledged\|failed\|unknown; expectedDeviceRevision:int; actualValue:object?; ackAt:timestamp? | ACK带commandId、协议版本与真实参数；超时未知先回读，不能盲目重放不可逆升级命令 |

### 查询与存储

儿童高频查询索引childId+occurredAt+id；评估答案assessmentId+questionId唯一；授权索引childId+subjectId+status+expiresAt；通知recipientId+createdAt；审计orgId+serverTime+requestId。对象存储与关系库分离，不直接暴露桶地址。敏感历史支持加密与访问审计；数据删除以关系图遍历原音、转写、声线、适配模型、导出缓存和备份策略。

### 离线与同步

业务草稿按childId+resourceId+revision隔离。操作队列包含operationId、baseRevision、occurredAt和payloadHash；服务器拒绝失权写入，冲突不自动覆盖。录音原文件只有明确同意上传才入队，取消不上传。音频本地暂存使用系统加密；网页默认会话内保存且离开提示。服务端时间是审计权威，客户端时间仅辅助训练区间复核。

<a id="api"></a>

## 09 统一接口契约

INT 建议统一前缀 /api/v1，以下均是目标接口而非已部署接口。GET/POST等组合行表示分别实现对应方法；“或”表示两条独立路径，共用资源契约。原材料中的/children和/v1/therapist等仅为草案，不应各端另建不同业务数据源。认证提供商回调、硬件传输帧和算法内部RPC需单独技术设计；此处定义产品服务边界。

| 规则 | 约定 |
| --- | --- |
| 请求 | Authorization由身份接入方案决定；Cookie会话需Secure、HttpOnly、SameSite及CSRF保护。写请求JSON UTF-8，非上传限制body≤1 MiB；请求关联X-Request-ID，服务端不信任其中身份。 |
| 返回 | 成功 {data,meta:{requestId,serverTime,revision?}}；列表 {data:[],meta:{nextCursor,hasMore,requestId}}。创建201；异步202+jobId；无内容204。GET默认20条、最大100，按时间+ID游标稳定排序。 |
| 版本 | 所有可变写入expectedRevision，或统一If-Match；二者不可互相矛盾。业务创建和不可重复动作必须Idempotency-Key。服务端用事务和唯一键防重复，而非只禁按钮。 |
| 错误 | {error:{code,message,fieldErrors:[{field,code,message}],retryable,requestId,currentRevision?}}；message为安全中文说明，不含存储密钥或儿童隐私。 |
| 错误状态 | 401 SESSION_EXPIRED；403 GRANT_DENIED；404 RESOURCE_NOT_FOUND（可统一隐藏越权对象存在性）；409 REVISION_CONFLICT/STATE_TRANSITION_INVALID/IDEMPOTENCY_MISMATCH；410 RESOURCE_EXPIRED；413 FILE_TOO_LARGE；415 MEDIA_UNSUPPORTED；422 VALIDATION_FAILED；429 RATE_LIMITED含Retry-After；503 SERVICE_UNAVAILABLE。 |
| 语音错误 | MIC_DENIED、NO_AUDIO、QUALITY_REJECTED、INSUFFICIENT_SAMPLES、ASR_TIMEOUT、VOICE_NOT_READY、CONSENT_REVOKED、DEVICE_DISCONNECTED、ACK_TIMEOUT、MODEL_UNAVAILABLE。错误与正常低分分开。 |
| 重试 | GET可退避重试；写入只用同幂等键重试，超时先查job/资源状态。403不自动重试；409保留编辑内容并显式合并；422逐字段提示；5xx不得显示已保存。 |
| 事件 | SSE或WebSocket可选；统一eventId、type、resourceId、childId?、resourceVersion、occurredAt、payload摘要。支持lastEventId恢复；断流可轮询GET Job。事件中不携带原音、敏感全文。 |

| 编号 | 方法及路径 | 请求字段 | 响应数据 | 服务端约束 | 关联页面 |
| --- | --- | --- | --- | --- | --- |
| API-01 | GET /me | 无 | User+memberships+guardianChildIds+capabilities | 认证后返回当前可用身份，角色选择不授予权限 | A02 HME M08 |
| API-02 | POST /session/logout | sessionId | 204 | 撤销会话并清本机敏感缓存；认证接入另见Q01 | HME M08 |
| API-03 | GET/POST /children | GET q?,cursor?,limit?；POST nickname,birthDate或ageYears,gender?,avatarAssetId?,verificationRef,consentId | GET Child[]；POST 201 Child | 认证监护人创建，关系与档案事务；禁止继承旧孩子授权 | A03 A05 H02 T02 K02 |
| API-04 | GET/PATCH /children/{childId} | PATCH nickname?,birthDate?,gender?,avatarAssetId?,expectedRevision | Child | 白名单字段；部分更新仍校验完整适用年龄 | A03 H02 T02 K02 |
| API-05 | POST /children/{childId}/archive | reason,expectedRevision | Child | 解除本人的活动关联，不删除记录或其他监护关系 | H02 |
| API-06 | POST /assets/avatar | multipart file,childId? | 201 assetId,width,height,byteSize | 5 MiB输入、真实解码、去EXIF、≤800 KiB产物；临时资产有清理TTL | A03 H02 |
| API-07 | GET/POST /children/{childId}/consents | POST purpose,policyVersion,evidenceRef,expiresAt? | Consent或Consent[] | 监护验证；拒绝可选目的不拒基础服务 | A04 G01 H09 |
| API-08 | POST /consents/{consentId}/revoke | reason,expectedRevision | Consent+impactJobId | 即时阻断新处理并生成衍生物处置任务 | A04 H09 G01 |
| API-09 | GET/PUT /children/{childId}/grants/{subjectId} | PUT subjectType,scopes,purposes,expiresAt,status,consentId,expectedRevision | Grant | 配置与启用分开；expiry必须未来；跨对象不修改 | H09 |
| API-10 | POST /family-invitations | childId,inviteeContact,role,expiresAt | 201 invitationId,status=invited | 邀请令牌一次性且限时；账号绑定后验证接受，日志不含令牌 | H09 |
| API-11 | POST /invitations/{invitationId}/accept | token,identityProofRef | relationshipId或membershipId,status | 接受者身份匹配；重复同人幂等；过期410 | H09 M08 |
| API-12 | GET /children/{childId}/overview | query start,end,timezone | metrics:Metric[],activePlan,recentReportId | 统一真实口径，未采集返回null | H01 T01 |
| API-13 | GET /children/{childId}/analysis | query start,end,analysisVersion? | phonemes,errors,sampleCount,confidence,algorithmVersion,examples | 原音单独验权，分数来源明确 | H03 |
| API-14 | GET /children/{childId}/trends | query start,end,granularity=day\|week\|month,metricKeys | series:Metric[],comparison | 空周期[]，不自动生成默认曲线 | H04 T01 T07 |
| API-15 | GET/POST /children/{childId}/scenes | POST name,phrases；GET无 | Scene[]或201 Scene | 系统八场景，自定义名不重复；1至4条短语 | C01 |
| API-16 | PATCH/DELETE /scenes/{sceneId} | PATCH name?,phrases?,expectedRevision；DELETE expectedRevision | Scene或204 | 只改本人自定义；系统场景只读 | C01 |
| API-17 | POST /recordings/uploads | childId,purpose,consentId,mime,byteSize,expectedDurationMs,sha256 | 201 uploadId,uploadUrl,expiresAt | URL仅能写指定对象且限大小；客户端上传未完成不算Recording | B03 C02 G02 H07 T04 |
| API-18 | POST /recordings/uploads/{uploadId}/complete | sha256 | 202 jobId | 校验实际文件、解码、时长、病毒/格式安全；处理完成产生Recording | B04 C03 G03 H07 T04 |
| API-19 | GET/DELETE /recordings/{recordingId} | GET无；DELETE reason,expectedRevision | Recording元数据或202 deletionJobId | 原音访问另走media；删除关联关系与用途影响检查 | B05 H07 T05 |
| API-20 | GET /recordings/{recordingId}/media | query purpose；Range可选 | 音频流 | 每次取流实时验权；不返回不可撤销的长期直链 | B05 H08 T05 T06 |
| API-21 | POST /children/{childId}/expression-sessions | source,sceneId,recordingId?或text?或phraseId? | 201 ExpressionSession | source条件校验；audio引用只能为当前孩子且处理完成 | C01 C03 |
| API-22 | POST /expression-sessions/{sessionId}/recognize | expectedRevision | 202 inferenceJobId | 仅submitted音频；jobId可查询，取消后拒迟到结果 | C03 |
| API-23 | POST /expression-sessions/{sessionId}/confirm | confirmedText,selectedCandidateId?,expectedRevision | confirmedRevision,recordId,textHash | trim后1至500字；原识别不覆盖；不在此接口自动播放 | C04 C05 H08 |
| API-24 | POST /expression-sessions/{sessionId}/playbacks | confirmedRevision,voiceId,voiceVersion,target,deviceId? | 202 playbackId,status | 强制确认版本，个人声线实时验授权及ready | C06 G04 |
| API-25 | POST /playbacks/{playbackId}/events | eventId,type=started\|paused\|resumed\|ended\|failed,positionMs,deviceReceipt? | PlaybackAttempt | 客户端事件带会话校验，硬件播放成功优先设备回执；缺回执标未知 | C06 G06 |
| API-26 | POST /expression-sessions/{sessionId}/cancel | expectedRevision | ExpressionSession | 取消服务任务及媒体；保留明确已提交的记录，不再自动播报 | C02 C03 |
| API-27 | GET /children/{childId}/expression-records | query category?,q?,start?,end?,cursor?,limit? | ExpressionRecord[] | 按时间倒序稳定分页 | H08 |
| API-28 | PATCH/DELETE /expression-records/{recordId} | PATCH confirmedText?,category?,expectedRevision；DELETE reason,expectedRevision | ExpressionRecord或202 deletionJobId | 禁止更新rawText；保留安全修订历史 | H08 |
| API-29 | GET/POST /children/{childId}/collections | POST kind,collectionPlanVersionId,consentId | Collection[]或201 Collection | 已审核采集计划版本；续采返回真实样本进度 | B01 B02 G01 G02 |
| API-30 | POST /collections/{collectionId}/samples | itemId,attemptId,recordingId | 202 sampleId,qualityJobId | 录音归属校验；质量异步，不立即显示通过 | B03 B04 G02 G03 |
| API-31 | POST /samples/{sampleId}/confirm | expectedRevision,replacesSampleId? | Sample+confirmedCount | accepted才可确认；替换原样本与计数同事务 | B04 B05 G03 |
| API-32 | POST /collections/{collectionId}/build | purpose,consentId,expectedRevision | 202 jobId | 最低有效样本规则来自已批准配置；用途再次检查 | B05 B06 G03 H07 |
| API-33 | GET /jobs/{jobId} | 无 | Job | 只显示真实阶段与进度；用途授权已撤回则限制访问 | B06 G03 H07 |
| API-34 | POST /jobs/{jobId}/cancel 或 /retry | expectedRevision,reason? | 202 Job | 取消等待执行回执；retry新任务parentJobId，重验权限 | B06 H07 |
| API-35 | GET/PATCH /children/{childId}/recognition-profile | PATCH active,expectedRevision | RecognitionProfile | 停用不删样本；授权失效不可恢复 | H07 B06 K02 |
| API-36 | GET /children/{childId}/voices | 无 | VoiceProfile[]+selectedVoiceId | 仅本人个人声线与预设；未ready返回disabledReason | G04 |
| API-37 | PUT /children/{childId}/selected-voice | voiceId,voiceVersion,expectedRevision | voiceId,voiceVersion,revision | 试听不触发此接口；拒绝不可用/失权声线 | G04 |
| API-38 | GET/POST /children/{childId}/plans | GET status?,cursor?；POST goal,tasks,startDate,endDate,timezone,derivedFrom? | PlanVersion[]或201 draft | 所有端共用同一计划服务；创建不发布 | H05 T08 K03 |
| API-39 | PUT /plans/{planId}/draft | goal,tasks,startDate,endDate,timezone,expectedRevision | PlanVersion+weeklyMinutes | 全量草稿替换；任务名/整数/资源和days一致性校验 | H05 T08 K03 |
| API-40 | POST /plans/{planId}/publish | expectedRevision,effectiveAt,previewHash | 201 planVersionId,version,deliveryId | 服务端重算预览hash；新版本/排程/Outbox同事务 | H05 T08 |
| API-41 | POST /plan-versions/{planVersionId}/withdraw | effectiveAt,reason,expectedRevision | 202 withdrawalId | 只取消未来scheduled，异步回执前withdrawing | H05 K03 |
| API-42 | GET /children/{childId}/task-instances | query date,status? | TaskInstance[] | 儿童只见自己的已生效任务；撤回结果同步 | D01 F01 H01 |
| API-43 | POST /training-sessions | childId,taskInstanceId?,contentVersionId | 201 TrainingSession | 任务归属及资源版本一致；自由练习明确区分 | D01 D02 D08 E04 |
| API-44 | POST /training-sessions/{trainingSessionId}/attempts | attemptId,itemId,recordingId?,answer?,activeIntervals | 202 TrainingAttempt+scoringJobId? | 有效/不可评分/跳过分开；不以转写相同替代发音评分 | D02至D06 D08 E02 E04 |
| API-45 | POST /training-sessions/{trainingSessionId}/complete | operationId,expectedRevision,endedAt | completionEventId,taskStatus,rewardStatus,summary | completionPolicy校验；业务完成唯一键，奖励事件去重 | D07 E04 F01 |
| API-46 | GET /contents | query type,category?,ageBand?,locale,cursor? | ContentVersion[] | 只返回审核通过且有版权授权的版本 | D01 E01 E03 T08 |
| API-47 | GET /contents/{versionId} | 无 | ContentVersion+pages/items+assetRefs | 资源版本一致；失效有明确原因，不能换无关素材 | D02至D08 E02 E04 |
| API-48 | GET/PUT /children/{childId}/reading-progress/{bookVersionId} | PUT pageIndex,toolDraft?,expectedRevision | ReadingProgress | 书籍页数越界422；创编草稿不因换工具丢失 | E01 E02 |
| API-49 | GET /children/{childId}/rewards | query cursor? | balance,ledger,level,badges,ownedItemIds,outfit | 所有值来自事件账本；不返回排名假值 | F01至F06 |
| API-50 | POST /children/{childId}/exchanges | itemId,priceVersion,expectedBalanceRevision | 201 exchangeId,balance,ownedItemId | 价格服务器权威，余额锁定原子扣减；已拥有409 | F03 |
| API-51 | PUT /children/{childId}/outfit | slots:{slot:itemId},expectedRevision | outfit,revision | 只能装备已拥有且适配部位的物品；取消不提交 | F02 F04 |
| API-52 | GET/POST /assessments | GET childId,status?,cursor?；POST childId,type,scaleVersionId,reason | Assessment[]或201 Assessment | 仅授权康复师；类型与量表匹配；新任务空答案 | T03 |
| API-53 | GET /assessments/{assessmentId} | 无 | Assessment+answers+scaleSnapshot | 刷新按task恢复进度，不用全局题号 | T04 |
| API-54 | POST /assessments/{assessmentId}/transition | action=start\|pause\|resume\|cancel,reason?,expectedRevision | Assessment | cancel原因必填；终态不允许resume | T03 T04 |
| API-55 | PUT /assessments/{assessmentId}/answers/{questionId} | score?,observation?,recordingId?,expectedRevision | AssessmentAnswer+cursor | 无分也可保存观察；评分合法范围由scale版本决定 | T04 |
| API-56 | POST /assessments/{assessmentId}/complete | expectedRevision | assessmentStatus,reportDraftId | 必答完整性校验；汇总规则未批准时拒绝正式报告 | T04 T07 |
| API-57 | GET /samples/{sampleId} | 无 | Sample+Inference[]+annotations+mediaAccess | 原文只读；片段时间不超音频 | T05 T06 |
| API-58 | POST /samples/{sampleId}/annotations | confirmedText,types,note?,action=save\|submit,expectedRevision? | 201 AnnotationRevision | 最多100字；other说明必填；submit生成不可变待复核修订 | T06 |
| API-59 | POST /annotations/{annotationId}/review | revision,decision=approve\|return,reason? | AnnotationRevision | reviewerId!=authorId；退回必填；不自动进入训练集 | T06 M04 |
| API-60 | GET /children/{childId}/reports | query start?,end?,status?,cursor? | ReportVersion[] | 家长只见已签发和明确标注的非专业周期摘要 | H06 T07 K02 |
| API-61 | GET/PATCH /reports/{reportId}/draft | PATCH conclusion,scoresRef?,expectedRevision | ReportVersion | 签发后修改新建version+1草稿；分数不允许手改伪造来源 | T07 |
| API-62 | POST /reports/{reportId}/review | version,expectedRevision,action=submit\|approve\|return,reason? | ReportVersion | 提交与审核权限分离；退回理由必填 | T07 |
| API-63 | POST /reports/{reportId}/sign | version,expectedRevision,snapshotHash | ReportVersion+notificationEventId | approved才可签；签发资格和独立复核校验；不可变快照 | T07 H06 |
| API-64 | GET/POST /children/{childId}/observations | POST date,text；GET start?,end?,cursor? | FamilyObservation[]或201 FamilyObservation | 日期和内容校验，监护人不能修改专业结论 | H06 |
| API-65 | POST /plan-batches | templatePlanVersionId,targetChildIds,expectedRevisions,effectiveAt,previewHash | 202 batchId | 逐对象授权与版本检查；目标去重；建议每批≤100人 | K03 |
| API-66 | GET /plan-batches/{batchId} | 无 | BatchDistribution | 保留历史，逐对象状态与错误；不只留最新批次 | K03 |
| API-67 | POST /plan-batches/{batchId}/retry 或 /withdraw | childIds,reason?,expectedRevision | 202 batchOperationId | retry仅失败对象；withdraw精确已发布版本和未来实例 | K03 |
| API-68 | GET /organizations/{orgId}/metrics | query groupId?,start,end,granularity | metrics,series,authorizedChildCount | 成员权限及监护授权交集；总览和趋势同口径 | K01 K04 |
| API-69 | GET/POST /collaborations | GET childId?,orgId?,q?,status?,cursor?；POST childId,orgId,title,ownerId,deadline,note? | Collaboration[]或201 Collaboration | 负责人必须在可分配清单且有儿童访问权；创建不转移权限 | K05 T02 |
| API-70 | PATCH /collaborations/{collaborationId} | ownerId?,deadline?,status?,result?,changeReason?,expectedRevision | Collaboration+history | 关闭结果必填，重开原因必填，审计追加 | K05 |
| API-71 | GET/PATCH /notifications | GET cursor?,unreadOnly?；PATCH ids或allBefore,read=true | Notification[]或updatedCount | 仅当前收件人；全已读限定查询快照时刻 | HMSG T01 |
| API-72 | POST /exports | resourceType,childId?,filters,format,purpose | 202 ExportRequest | H08导出默认当前孩子全部类别，明确预览范围；报告PDF仅正式已签发快照 | H06 H08 K04 M07 |
| API-73 | GET /exports/{exportId}/download | 无 | 鉴权文件流 | 导出完成且未过期；再验实时权限并审计 | H06 H08 K04 M07 |
| API-74 | POST /deletion-requests | childId,resourceTypes,reason,guardianProofRef | 202 Job+impactSummary | 二次身份验证，衍生物处理及保留例外告知；不能以归档冒充删除 | H02 H07 HME G01 |
| API-75 | POST /device-bindings | childId,deviceId,pairingProof,protocolVersion | 201 DeviceBinding | 物理配对凭据由协议确定；不接收客户端自报connected | G05 |
| API-76 | GET/DELETE /device-bindings/{bindingId} | DELETE guardianProofRef,expectedRevision | binding+telemetry或202 unbindJobId | 解绑阻断发送并清凭据；不默认删除语音档案 | G06 |
| API-77 | POST /devices/{deviceId}/commands | commandId,type=set_volume\|noise\|latency,desiredValue,expectedDeviceRevision | 202 commandStatus | 能力校验，ACK后生效；超时未知并回读，不假成功 | G06 |
| API-78 | POST /devices/{deviceId}/firmware-upgrades | firmwareVersionId,guardianProofRef | 202 upgradeJobId | 签名、电量、型号、恢复方案检查；OTA期间禁止解绑 | G06 |
| API-79 | GET/POST /ops/datasets | GET q?,split?,cursor?；POST name,split,sampleIds,consentSnapshotId | DatasetVersion[]或201 draft | 样本数服务计算，不能只登记数量作为真数据集 | M04 |
| API-80 | POST /ops/datasets/{datasetVersionId}/review 或 /freeze | expectedRevision,decision?,reason?,isolationReportId? | DatasetVersion | frozen必须approved、授权有效、分组隔离证据通过；冻结版本只读 | M04 |
| API-81 | POST /ops/training-runs | name,modelFamily,trainDatasetVersionId,validationDatasetVersionId?,seed,codeCommit,parameters | 202 TrainingRun | 只用frozen且可用train；validation不可作为训练输入 | M03 |
| API-82 | GET /ops/training-runs | query q?,status?,cursor? | TrainingRun[] | 返回真实调度状态、日志摘要和进度 | M01 M03 |
| API-83 | POST /ops/training-runs/{runId}/cancel 或 /retry | reason?,expectedRevision | 202 TrainingRun | 取消等回执，重试新runId且重验授权 | M03 |
| API-84 | GET /ops/model-versions | query family,compareIds?,cursor? | ModelVersion[]+comparableReason | compareIds恰好2个，同家族评测口径；不同口径标不可直接对比 | M02 |
| API-85 | POST /ops/releases | modelVersionId,baselineDeploymentId,evidenceSnapshotId,environment | 201 Release | 校验产物hash和基线可用；申请流量0 | M02 M06 |
| API-86 | POST /ops/releases/{releaseId}/review | decision,reason?,gateEvidenceIds,expectedRevision | Release | 真实userId独立审核；reject必填原因，证据必须通过非复选框 | M06 |
| API-87 | POST /ops/releases/{releaseId}/promote | targetRatio,healthEvidenceId,expectedRevision | 202 deploymentOperationId | 首轮不可100，后续严格大于现值；观察窗和授权重新验证 | M06 |
| API-88 | POST /ops/releases/{releaseId}/rollback | baselineDeploymentId,reason,expectedRevision | 202 deploymentOperationId | 真实发布服务回执后rolled_back；失败产生告警 | M06 |
| API-89 | GET /ops/metrics | query service?,modelVersionId?,environment,start,end,granularity | Metric[]+resourceUsage | 质量/成功率/时延使用不同口径；不复用儿童图表说明 | M01 M05 |
| API-90 | GET/PATCH /ops/alerts | GET status?,cursor?；PATCH alertId,ownerId,action=ack\|transfer,expectedRevision | Alert[]或Alert | ack不是resolved，恢复由监控事件；处理人需有效成员 | M05 |
| API-91 | GET /ops/logs | query requestId?,service?,status?,start,end,cursor? | 脱敏日志页 | 后端白名单字段，禁止先返回明文再前端隐藏 | M07 |
| API-92 | GET/POST /ops/members | POST inviteeContact,name,role,resourceIds,actions,expiresAt | Membership[]或201 invitation | 新成员invited；不能直接设active绕过接受 | M08 |
| API-93 | PATCH /ops/members/{membershipId} | role?,resourceIds?,actions?,expiresAt?,status?,expectedRevision | Membership | 禁止非法自授权/停用最后管理员；停用撤销会话 | M08 |
| API-94 | GET /audit-events | query resourceId?,actorId?,start,end,cursor? | AuditEvent[] | 按组织和权限过滤；敏感正文不进入通用审计列表 | HME K05 M08 |
| API-95 | PATCH /voice-profiles/{voiceId} | enabled,guardianProofRef,expectedRevision | VoiceProfile | 仅本人监护人启停；启用须ready且合成同意有效；停用中断新合成、不删除源样本，删除走API-74 | G01 G03 G04 |
| API-96 | GET /report-versions/{reportVersionId} | 无 | ReportVersion完整快照 | 家长及协同角色仅可读授权已签发版本；查询历史版本不切换当前儿童上下文 | H06 T07 K02 HMSG |
| API-97 | DELETE /samples/{sampleId} | expectedRevision,reason | 204 | 解除该采集批次有效确认并重算数量；被已发布版本引用时保留历史快照；录音物理删除另走生命周期任务 | B05 G03 H07 |

### 关键事件目录

plan.published、plan.withdrawn、task.completed、report.signed、annotation.approved、grant.revoked、profile.ready、voice.ready、batch.item_failed、collaboration.assigned、release.state_changed、member.suspended。消费者先验证当前权限再显示可访问内容；保留事件类型与资源版本，绝不按通知列表位置路由。

```json
{
  "data": {
    "planVersionId": "pv_example",
    "version": 4,
    "deliveryId": "delivery_example",
    "status": "published"
  },
  "meta": {
    "requestId": "req_example",
    "serverTime": "2026-11-29T08:00:00Z"
  }
}
```

以上响应仅为字段格式示例，不代表已有真实儿童计划或服务已部署。

<a id="safety"></a>

## 10 隐私 安全与非功能要求

| 编号 | 目标要求 | 验证方式和未决项 |
| --- | --- | --- |
| NFR-01 | 敏感传输TLS；原音、照片、报告与声线密钥托管加密；最小权限服务账号 | 安全评审、权限用例、配置检查；不将秘密写入HTML或前端包 |
| NFR-02 | 撤回/到期后立即拒绝新访问，停止新的处理；缓存撤销广播目标≤5秒 | 请求级实时验权不依赖5秒缓存；在途音频流尽快关闭，已接收字节无法收回 |
| NFR-03 | 隐私政策明确数据类别、目的、处理者、期限、撤回和删除；儿童原音不用于通用训练默认勾选 | Q02保留/删除期限未确认前不开放持久化生产采集；试验环境仅用合成或明确授权测试资料 |
| NFR-04 | 导出默认仅授权字段；媒体与日志导出有用途、对象、时限及审计 | INT建议下载有效期24小时、每次最多10000条且后台任务执行；生产阈值须配置和评审 |
| NFR-05 | 业务API建议p95≤500ms、p99≤1500ms，不含媒体/模型异步任务 | 参考压测：100并发、持续30分钟、100万元数据行，异常率<0.1%；容量假设需上线评审，不是现有性能结论 |
| NFR-06 | 核心服务月可用性建议99.9%；RPO≤24小时、RTO≤4小时 | 备份加密、季度恢复演练；指标为建议SLO，须运维预算确认 |
| NFR-07 | ASR/TTS/发音评分延迟、准确性和声线安全有独立基准集 | Q04/Q05/Q06确定真实数据和算法阈值；M05原型312ms等不作为已测SLO |
| NFR-08 | 生产禁用示例数据兜底与原型“模拟成功”入口；演示环境明显水印 | 构建扫描固定分值与mock flag；production缺真实结果时空态/不可用 |
| NFR-09 | 观测含traceId、jobId、modelVersion、latency、errorCode，不含原音或自由文本全文 | 日志白名单、脱敏测试、越权导出测试；用户内容无法做日志标签 |
| NFR-10 | 依赖扫描、文件解码隔离、限流、上传配额、恶意文件检测、CSRF/XSS/IDOR防护 | 发布门禁包含安全测试；上传文件名不作为磁盘路径 |
| NFR-11 | 断网可读已授权缓存、明确待同步状态，失权缓存清除；离线写不保证成功 | 离线期间到期不得继续访问敏感缓存；网络恢复先验证授权，再上传 |
| NFR-12 | 硬件停录/播放/音量与OTA实际ACK验收 | 服务器连接在线不证明物理采音或出声；无停录确认须明确状态未知，不能宣传物理断麦 |

### 删除和保留生命周期

删除申请经监护确认后立即阻断该范围新增使用，异步遍历对象存储、转写、样本、模型关联、导出缓存；记录受影响资源和处置结果。需保留的法定/审计记录最小化且限制访问，向申请人说明依据。备份按批准的保留策略到期清理，恢复时重放删除清单。模型遗忘、重训或停用方案经算法与隐私评审，不能保证简单删除文件就移除模型影响。

### 儿童保护

不公开排名、不羞辱低分、不以连续签到损失或伙伴愧疚诱导使用；可暂停、跳过、休息。训练星星不能现金充值。语音功能不承诺诊断或疗效；正式专业意见只在有资质和适用范围的人工签发流程中提供。个人声线仅用于授权本人表达辅助，不提供任意他人克隆入口。

<a id="content"></a>

## 11 内容资产和算法硬件依赖

| 依赖 | 需要交付的版本化资产 | 开放门禁 |
| --- | --- | --- |
| 发音及训练 | 声母/韵母/音节/词语/句子题库；汉字、拼音、音素、示范音、口型提示、图片、年龄适配与completionPolicy | 专业审核、版权、示范音与文字一致；b/a原生清晰提示保留 |
| 绘本 | bookId+version及逐页插画/文字/配音/分类/页数；跟读、问答和创编提示 | 不复用一页假装全书；生活/童话映射准确；自由创编非唯一正确答案 |
| 情景 | 学校、家庭、购物、医院、公园五类，各有完整步骤、参考表达、允许回答和跳过规则 | 不把学校句子复用于全部场景；语义可接受而非逐字强制 |
| 采集计划 | 识别与声线各自采集计划、最小有效样本条件、质量阈值、失败原因、适用语言与设备 | S1的20/30/10和10条仅示例，算法签字前不能宣称达标 |
| 专业评估 | 获准量表、版本、授权文件、题目、评分锚点、总分计算、缺题处理和解释边界 | 五道示例及静态78/72/68/82不得进入真实报告 |
| 模型服务 | ASR、TTS、发音分析、识别适配、声线生成的输入输出、超时、计费/配额、安全策略及评测报告 | 按真实基准评测和用途授权验收，不以安装成功替代业务成功 |
| 硬件 | 型号/协议版本、配对认证、音频编解码、指令及ACK、能力表、OTA签名与恢复、音量安全范围 | 固件及真机矩阵联调；旧协议不能假定兼容新协议 |
| 伙伴资产 | 9款虚拟头像、装扮部位及兼容映射、价格版本、勋章条件、成长等级规则 | 二维PNG不得宣称360度；兑换只训练星星；价格和奖励规则待确认 |

<a id="acceptance"></a>

## 12 测试矩阵与发布验收

本章为待执行的产品验收用例，不是本次已通过的系统测试。输入包中的“已验证”仅对应其原型和当时版本，不能迁移为生产结论。本次交付检查只验证文档结构、来源覆盖和阅读功能。

| 用例 | 级别 | 页面或服务 | 操作与前提 | 期望结果 |
| --- | --- | --- | --- | --- |
| AT-01 | P0 | A02 A04 H09 | 未认证用户选择康复师；直接请求别家childId | 角色选择不提权；请求403/404且无敏感响应 |
| AT-02 | P0 | A04 H09 G01 | 仅同意必要服务；拒绝模型改进与声线 | 基础文字/预设声音可用，训练用途和声线任务被拒 |
| AT-03 | P0 | H09 T05 M03 | 撤销audio.read及model_improvement，再取流/新建训练 | 新访问立即被拒；链接不能继续取得新字节；训练任务重新验权 |
| AT-04 | P0 | 全端儿童上下文 | 快速切换两个儿童，并让第一个请求迟到 | 不闪现旧儿童数据，迟到响应被丢弃；写入绑定原资源ID |
| AT-05 | P0 | A03 H02 | 昵称空白、12/13码点；17/18岁；5MiB边界和伪装PNG | 按INT-01至03统一校验；原图EXIF不出现在产物；非法文件拒绝 |
| AT-06 | P0 | C01至C06 | 快捷短语、低/高置信识别及修改后分别操作 | 均停C04确认；未经确认无TTS播放请求；取消修改恢复原值 |
| AT-07 | P0 | C02 B03 G02 T04 | 拒权限、来电、切后台、离页、连续启停 | 不生成假录音；音轨释放；未提交片段不上传；不并行示范和录音 |
| AT-08 | P0 | C03 C06 | 识别超时后新建表达，旧响应再返回；播放设备断开 | 旧响应不替换新文；不自动外放；保留确认文本和真实失败态 |
| AT-09 | P0 | H08 | 修正文字、换类别、导出、删除取消和确认 | rawText不变；分类更新；导出明确当前儿童全部类别；删除走确认与审计 |
| AT-10 | P1 | B01至B06 H07 | 无声/噪声/短音；重录后失败；不足样本提交 | 无效不计数；旧确认样本仍在；未达条件不可建模；无假进度 |
| AT-11 | P0 | G01至G04 | 将B样本直接用于G；未ready或已撤回声线被选择 | 缺合成用途拒绝；ready前禁选；试听不改变默认声线 |
| AT-12 | P0 | H05 T08 | 两个角色同revision编辑同计划；发布重复提交 | 后一提交409保留草稿；旧发布快照不变；只生成一个新版本和通知事件 |
| AT-13 | P0 | K03 | 三儿童分发，其中一人失权一人版本冲突 | 逐人结果1成功2失败；只重试失败，不再次增加成功儿童版本 |
| AT-14 | P0 | H05 K03 D01 | 撤回计划，含未开始、进行中和已完成实例 | 只撤未开始；其余及统计证据保留；服务失败不能显示撤回完成 |
| AT-15 | P0 | D02至D07 | 无有效音频、评分服务失败、跳题、重复完成提交 | 不可评分不是0分；跳题不算完成；奖励唯一入账 |
| AT-16 | P1 | D07 F01 | 离线完成再补传，同一event重复到达 | 待同步与已到账分开；有效时长不翻倍，连续天数按家庭日期修复 |
| AT-17 | P0 | T03 T04 | 取消后继续；同儿童创建两次评估；刷新续评 | 取消终态拒绝；答案按assessmentId隔离；未评分观察保存并恢复 |
| AT-18 | P0 | T06 | 自己审批、其他说明空白、退回理由空白 | 全部拒绝；修订历史不可覆盖；通过不自动授予训练用途 |
| AT-19 | P0 | T07 H06 | 未复核签发；签发后编辑；家长修改专业结论 | 未复核拒绝；编辑新版本；家长仅增家庭观察 |
| AT-20 | P1 | H01 H04 K01 K04 | 分母0、样本不足、基期0、两个时区跨日 | 分别暂无安排/不足以评估/不算增长率；窗口边界不重计 |
| AT-21 | P0 | HMSG | 插入新计划通知置顶再点击；撤权后打开历史通知 | 按类型和资源ID正确定位版本；失权不展示内容 |
| AT-22 | P1 | K05 | 给无权限成员派单；关闭无结果；重开无原因 | 均阻止；合法转派保存前后值与操作者，儿童关联明确可见 |
| AT-23 | P0 | M03 M04 | 选validation/test训练；冻结后改split；跨说话人泄漏 | 均拒绝；修改新版本重新审；freeze需要自动隔离检测证据 |
| AT-24 | P0 | M03 | 任务运行中取消；撤销用途后重试 | 取消先cancel_requested，回执后cancelled；重试被授权门禁阻断 |
| AT-25 | P0 | M06 | 提交人自审；首次100%；无观察证据放量 | 全部拒绝；每次操作服务端校验，隐藏按钮不可绕过 |
| AT-26 | P0 | M06 M05 | 回滚服务超时/失败；人工接单告警 | 回滚不假成功，真实状态未知/失败并告警；接单不等于恢复 |
| AT-27 | P0 | M08 | 邀请未接受直接恢复；停用最后管理员；改请求扩大范围 | 均拒绝；停用普通成员后旧令牌无法访问 |
| AT-28 | P0 | M07 H08 | 无用途导出、越权过滤、导出后撤权再下载 | 拒绝；导出文件只含白名单字段，下载再验权 |
| AT-29 | P0 | G05 G06 | 同名设备、假握手、无ACK开关、断连、OTA中解绑 | 尾号和物理确认；无握手不connected；无ACK回读或失败；OTA中拒解绑 |
| AT-30 | P1 | E01 E02 | 封面/类别/末页/切书/换阅读工具/离开草稿 | 封面对应bookId，类别就地更新，页码不越界且独立；草稿恢复，音频停止 |
| AT-31 | P1 | E03 E04 D08 | 切五个情景；自由表述；句块撤销清空重排 | 不复用学校参考句；语义可接受，不强制逐字；词块状态正确 |
| AT-32 | P0 | F03 F04 | 余额不足、已拥有、价格过期、重复兑换并发 | 不负余额不重复扣款；服务价格权威；装扮仅已拥有且确认保存生效 |
| AT-33 | P1 | F05 F06 | 不同badgeId、重复进入解锁页 | 条件和获得时间对应勋章，奖励与庆祝不重复入账 |
| AT-34 | P0 | 全端API | 401/403/409/422/429/5xx、断网与超时重试 | 保留适当输入，不泄露数据；错误码与中文提示准确，幂等不重复产生资源 |
| AT-35 | P1 | 全端UI | 移动320/390/430/698与桌面1280/1440/1920；键盘及减少动态 | 无页面级横溢；触控/焦点/软键盘合格；动画不阻断操作 |
| AT-36 | P0 | 隐私生命周期 | 删除申请、导出缓存、备份恢复、相关模型处置 | 有影响清单、真实处置回执和例外说明；恢复不复活已删除数据 |
| AT-37 | P0 | 生产构建 | 无真实服务数据时打开全部73页 | 显示空态或不可用，不出现示例分、假成功、模拟配对或调试身份切换 |
| AT-38 | P1 | C01 F01 | 390×844首屏点击两入口分别返回 | B01/G01直达，真实来源返回，卡高/触控范围满足规范且主控不遮挡 |
| AT-39 | P0 | 统计与调度 | 事件重复、乱序、消费者重启、Outbox失败重发 | 完成、通知、账本不重复；失序以资源版本判断，死信可人工重放 |
| AT-40 | P1 | 性能运维 | 执行NFR压测与恢复演练 | 提供环境、数据量、并发、原始结果；未达目标有阻断清单，不能宣称现已达标 |

### 统一页面测试模板

每个第14章页面执行PX-{pageId}-01入口/返回、02主要动作和成功后果、03字段边界及取消、04空态/错误/失权、05儿童切换和迟到响应、06键盘/适配/媒体中断。页面不存在的操作标N/A并解释，不能盲目判通过。记录构建版本、接口版本、测试数据ID、请求响应、截图/日志、实际结果、执行人和时间。

### 上线通过条件

启用功能范围内P0用例全部通过；无未关闭的跨儿童越权、授权绕过、数据丢失、重复交易/奖励、虚构结果或危险硬件状态缺陷；P1核心链路通过。产品签范围、专业人员签内容/量表、隐私负责人签授权与保留、硬件负责人签真机协议、技术和QA签接口与回归。仅关闭尚未准备能力，不得删掉安全门禁凑上线。

<a id="delivery"></a>

## 13 开发拆分与待确认决策

| 工作包 | 主责 | 依赖和完成条件 |
| --- | --- | --- |
| WP-01 身份权限与基础数据 | 后端/安全/客户端 | Q01/02/03；API-01至11；AT-01至05；先实现服务端隔离再接真实资料 |
| WP-02 表达及媒体 | 客户端/语音/后端 | WP-01；API-15至28；AT-06至09；确认式播报闭环与真实记录 |
| WP-03 训练内容和计划 | 内容/专业/前后端 | WP-01；API-38至48；Q07/10；AT-12至16/30/31 |
| WP-04 评估报告与标注 | 专业/算法/前后端 | WP-01/02；Q05/12；API-52至64；AT-17至19 |
| WP-05 家庭与机构协同 | 前后端 | WP-01/03/04；API-65至74；AT-20至22/28 |
| WP-06 识别适配与声线 | 语音/安全/客户端 | WP-01/02；Q04/06；API-29至37；AT-10/11 |
| WP-07 数据和模型平台 | 算法工程/后端/运维 | WP-01/04；Q09；API-79至94；AT-23至27 |
| WP-08 硬件连接 | 硬件/客户端/后端 | Q08；API-75至78；AT-29；真机录音/播放/停录/OTA矩阵 |
| WP-09 伙伴与激励 | 产品/前后端 | WP-03；Q10；API-49至51；AT-32/33 |
| WP-10 联调上线 | QA/安全/运维 | 所有启用工作包；AT-34至40；已批准决策及上线检查表 |

| 决策号 | 事项 | 责任角色 | 需确认的内容 | 确认前策略 | 门禁 |
| --- | --- | --- | --- | --- | --- |
| Q01 | 认证与监护验证 | 产品/身份安全/隐私 | 账号方式、主监护认定、共同监护权限、成年转换和争议处理 | 保持身份服务适配口，不恢复已删除手机号登录补充页；无验证不采集真实儿童数据 | R0上线阻断 |
| Q02 | 数据期限与处理地区 | 隐私/法务/运维 | 原音/照片/转写/报告/日志/导出/备份保留期，删除SLA，处理服务商与跨境范围 | 全部配置化；不得写假天数或默认永久存储 | R0生产采集阻断 |
| Q03 | 适用年龄与档案统一 | 产品/专业 | 确认1至17岁、昵称12码点、5MiB转800KiB及归档最后儿童规则 | 按INT-01至03/14开发可配置校验；旧数据不截断 | 招募及档案验收前 |
| Q04 | 采集质量与样本门槛 | 算法/专业 | 两类建档最小样本、音量/噪声/时长阈值及录音采样率 | 配置缺失不允许build，不以示例60/10条代表合格 | B/G能力开放阻断 |
| Q05 | 量表与发音评分 | 专业/算法/产品 | 正式量表授权、分值范围、计算、缺题策略、最小样本及解释文案 | 演示题隔离；评分缺依据返回unscored | 专业评估上线阻断 |
| Q06 | 个人声线服务与安全 | 算法/隐私/安全 | 服务商、本人验证、合成范围、水印/溯源、安全评测、撤回衍生模型策略 | 预设TTS先用；个人声线关闭 | 个人声线开放阻断 |
| Q07 | 计划最终决策权与负担 | 产品/专业 | 家长改专业计划的审核边界、今日生效规则、每日建议负担、休息策略 | 采用草稿和版本来源可追溯，超量提示不宣称医学安全剂量 | 计划发布评审前 |
| Q08 | 硬件协议与平台矩阵 | 硬件/客户端 | 蓝牙或网络协议、身份认证、停录ACK、音量范围、电量门槛、OTA恢复和目标OS版本 | 所有设备状态能力化；不假设现有旧固件兼容 | 硬件功能开放阻断 |
| Q09 | 模型发布门禁 | 算法/运维/安全 | 评测集、CER等指标阈值、分群、公平性、灰度步长/观察窗、基线恢复与紧急处置权限 | 不配置就不允发布；复选框不能代替证据 | 生产模型发布阻断 |
| Q10 | 内容与激励规则 | 内容/专业/产品 | 完整题库、绘本版权、五场景、奖励次数、等级阈值、商店价格、勋章条件 | 缺素材不显示假完整课程；无规则不发虚拟余额 | 对应模块开放前 |
| Q11 | 容量与平台选择 | 架构/运维/产品 | 目标用户/并发、部署地域、服务预算、App技术栈、Web能力、SLO与灾备 | 按NFR建议做容量验证，不将建议当承诺 | 技术方案冻结前 |
| Q12 | 报告用途及签发责任 | 专业/机构/隐私 | 是否构成正式康复文书、签发资格、复核身份、撤销/更正流程和PDF版式 | 默认辅助记录非医疗诊断；签发采用独立复核且不可变版本 | 正式报告开放阻断 |

### 变更与接口冻结

将INT、API、AT、页面需求号作为研发任务引用。评审结论记录decisionId、批准人、日期、适用版本和变更影响；更新接口契约及测试后才能冻结。后续后端输出OpenAPI/迁移DDL，客户端输出组件和能力适配设计，算法/硬件输出内部协议。这些详细设计不应凭空写成已验证实现；本PRD已经定义其必须满足的输入输出与验收边界。

<a id="pages"></a>

## 14 全页面开发规格

本章每页分为“整合目标”“页面条目”和“来源现状”。整合目标与第02至11章具有规范性；来源现状只用于追溯，不把本机演示和固定数据要求复制上线。页面名称、主入口和关键交互保留原材料，统一数据/权限规则优先。

每页配有原包提供的参考截图，可点击放大；它们是原型视觉参考，不是本次新系统运行截图。所有页面统一执行第06章页面状态、返回、媒体互斥和第12章PX测试模板。模块编号已重排为唯一号，原编号同时保留以解决C01-M05重复。

<a id="page-A01"></a>

## A01 欢迎引导

儿童端 · REQ-A01

### 整合目标

保留品牌与伙伴呈现，功能价值介绍完全静态，不可点击。立即开始仅导航一次至A02；不重新加入功能预览或手机号登录补充页。

### 服务依赖

复用身份、内容及来源路由服务；本页不新增写接口

PX-A01-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![A01 原包参考截图](prd_assets/A01.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\A01.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-A01-01 | A01-M01 品牌与伙伴入场 | 首次进入 | 品牌淡入，伙伴轻浮动；不阻塞按钮；目标 A01 | 减少动态时保持静止 |
| CH-A01-02 | A01-M02 功能价值介绍 静态展示 | 仅阅读，不响应点击 | 保留三条功能介绍，删除跳转和该区域动效；目标 A01 | 不得出现手型、按压缩放或功能预览页 |
| CH-A01-03 | A01-M03 立即开始 | 点击主按钮 | 进入身份选择；目标 A02 | 连续点击只导航一次 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：欢迎页功能介绍已静态；品牌与插画只是呈现，不应假定已有伙伴语音或介绍动效。

<a id="page-A02"></a>

## A02 选择角色

儿童端 · REQ-A02

### 整合目标

角色单选且无默认同意；儿童由监护人协助到A03，成人进入身份服务确认后对应工作台。角色卡仅选择界面，不改变访问权限。

### 服务依赖

API-01

PX-A02-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![A02 原包参考截图](prd_assets/A02.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\A02.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-A02-01 | A02-M01 步骤指示器 | 切换步骤 | 进度从第1步移动到第2步；目标 A02 | 进度条不允许跳过授权 |
| CH-A02-02 | A02-M02 儿童角色卡 | 点击我是小朋友 | 蓝色描边与勾选出现，保持单选；目标 A02-S1 | 默认角色需用户主动确认 |
| CH-A02-03 | A02-M03 家长与康复师身份 | 选择家长或康复师并继续 | 分别进入家长首页H01或康复师工作台T01；目标 A02-S2 | 组织权限由服务端校验，选择身份不等于获得权限 |
| CH-A02-04 | A02-M04 下一步与返回 | 选择儿童后下一步 | 进入儿童档案；返回保留选择；目标 A03 | 未选角色按钮禁用 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：角色卡只切换前端角色，成人端跳转不做实际认证。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| A02-S1 | 儿童身份已选 | 这份档案由监护人协助创建。；✓ 我是小朋友；○ 我是家长；○ 我是老师 / 康复师 | 下一步 → A03 | 重新选择 |
| A02-S2 | 选择使用端 | 家长陪伴管理，康复师专业指导。；家长端：儿童管理、训练与成长报告；康复师端：评估、标注与康复计划；协同管理与运营后台：桌面工作台 | 进入家长端 → H01 | 返回身份选择 |

<a id="page-A03"></a>

## A03 创建儿童档案

儿童端 · REQ-A03

### 整合目标

三组九款虚拟头像与相册、摄像头先预览再确认；表单按INT-01至03统一昵称、年龄、图片规则，性别可不透露。不收集主要表达情况；取消恢复旧头像与表单。

### 服务依赖

API-03、API-04、API-06

PX-A03-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![A03 原包参考截图](prd_assets/A03.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\A03.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-A03-01 | A03-M01 虚拟头像 相册 摄像头 | 点击头像编辑 | 打开三个来源；虚拟头像有3组9款；相册与拍摄均先预览再确认；目标 A03-S1 | 拒绝相册权限仍可用默认头像 |
| CH-A03-02 | A03-M02 昵称年龄性别 | 编辑字段/点下拉 | 仅编辑昵称、年龄、性别；不收集主要表达情况；目标 A03-S2 | 昵称空值提示；不使用医疗诊断标签 |
| CH-A03-03 | A03-M04 下一步校验 | 提交档案 | 昵称与年龄通过后进入授权；目标 A04 | 保留已填内容并定位错误字段 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：昵称空值校验、三种头像来源可操作；图片裁切、真正摄像头兼容和服务端处理待实现。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| A03-S1 | 设置头像 | 选择一个喜欢的形象，也可以使用自己的照片。；选择虚拟头像；从相册上传；选择摄像头 | 选择虚拟头像 → A03-S3 | 取消 |
| A03-S2 | 完善基本资料 | 请监护人协助填写，可稍后修改非必填项。；昵称：萌萌；年龄：6岁；性别：可选择不透露 | 保存资料 → A04 | 取消 |
| A03-S3 | 选择虚拟头像 | 3组9款统一风格形象，选择后可随时更换。；探索伙伴：小朗 / 小悠 / 小森；软萌动物：软软 / 暖暖 / 喵喵；幻想伙伴：星星 / 小蓝 / 云朵 | 使用此头像 → A03 | 返回头像来源 |

<a id="page-A04"></a>

## A04 监护人授权

儿童端 · REQ-A04

### 整合目标

法律全文必须可读可返回；必要服务、模型改进及其他用途分开。监护身份验证和实际同意记录均成功才进入A05；默认全部未勾选，查看不等于同意。

### 服务依赖

API-07、API-08

PX-A04-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![A04 原包参考截图](prd_assets/A04.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\A04.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-A04-01 | A04-M01 协议与隐私入口 | 点击协议/隐私政策 | 打开全文并提供返回；目标 A04-S1 | 查看文本不等同于同意 |
| CH-A04-02 | A04-M02 数据授权说明 | 点击数据使用说明 | 说明采集用途、保留期限、撤回方式；目标 A04-S1 | 模型改进授权独立可选且默认关闭 |
| CH-A04-03 | A04-M03 监护人确认 | 监护人主动勾选 | 仅必要服务同意被记录；目标 A04-S2 | 初始不勾选；儿童误触不视为监护人验证 |
| CH-A04-04 | A04-M04 同意并继续 | 监护人验证及同意后提交 | 完成初始化；目标 A05 | 未同意不可提交；可返回或退出 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：协议入口展示通用补充面板；必要同意只会话有效，可选模型改进复选框尚未绑定授权记录。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| A04-S1 | 授权内容详情 | 正式上线必须替换为经审阅的完整法律文本。；必要：创建儿童档案与提供表达服务；可选：用于模型改进 · 默认关闭；访问与撤回：监护人设置；数据保留期限：上线前确认 | 已了解，返回 → A04 | 关闭 |
| A04-S2 | 监护人确认 · 默认未同意 | 必须由监护人完成身份验证和主动同意。；□ 我已阅读必要服务条款；□ 我同意语音用于模型改进（可选）；监护人验证方式：待产品/法务确定 | 验证并同意（演示） → A05 | 暂不同意 |

<a id="page-A05"></a>

## A05 初始化完成

儿童端 · REQ-A05

### 整合目标

仅服务端建档与监护关系成功才展示完成；开始到C01。首次主动录音才申请麦克风，不强制完成B/G建档。

### 服务依赖

API-03

PX-A05-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![A05 原包参考截图](prd_assets/A05.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\A05.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-A05-01 | A05-M01 完成反馈 | 创建成功返回 | 对勾缩放进入，彩纸一次性播放；目标 A05 | 仅服务端成功后显示完成 |
| CH-A05-02 | A05-M02 功能快捷介绍 | 点表达/训练/故事 | 预览对应核心功能；目标 A05-S1 | 介绍不触发录音或自动播放 |
| CH-A05-03 | A05-M03 开始使用 | 点击开始使用 | 进入实时表达首页；目标 C01 | 保存初始化完成标记 |
| CH-A05-04 | A05-M04 首次语音权限（补充） | 首次使用需要录音的功能 | 说明用途后再请求系统授权；目标 A05-S2 | 拒绝后仍可用文字与快捷短语 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：完成反馈仅完成本机引导，不代表账号创建或服务授权已写入后台。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| A05-S1 | 选择第一个体验 | 可以从最轻松的功能开始。；随时表达 → 对话首页；趣味训练 → 训练中心；互动故事 → 绘本书架 | 先试试表达 → C01 | 稍后选择 |
| A05-S2 | 麦克风用途说明 | 只在你主动开始录音时采集声音。；用于语音识别与跟读练习；拒绝后仍能使用文字与快捷短语；系统授权弹窗由操作系统提供 | 继续申请（演示） → C01 | 暂不录音 |

<a id="page-B01"></a>

## B01 语音档案入口

儿童端 · REQ-B01

### 整合目标

区分未建档、已有、未完成草稿、停用；继续恢复collectionId与已确认样本。清除需确认且不删除已发布模型；C01/F01来源返回。

### 服务依赖

API-29

PX-B01-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![B01 原包参考截图](prd_assets/B01.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\B01.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-B01-01 | B01-M01 档案价值介绍 | 进入建档 | 说明个性化识别及训练用途；目标 B01 | 不承诺医疗疗效或准确率 |
| CH-B01-02 | B01-M02 个性化能力列表 | 点击能力说明 | 解释识别、训练、持续优化；目标 B01-S1 | 未完成适配仍保留通用功能 |
| CH-B01-03 | B01-M03 开始建档 | 点击开始建档 | 进入采集计划；目标 B02 | 网络不可用可暂缓建档 |
| CH-B01-04 | B01-M04 已有档案续采（补充） | 检测到未完成草稿 | 选择继续或清除后重建；目标 B01-S2 | 清除前再次确认 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：独立入口已接入。主按钮开始建档；已有档案状态、续采进度需服务支持。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| B01-S1 | 专属识别档案 | 帮助系统更好地理解你的发音特点。；录音会经过质量检查；可分多次采集，不必一次完成；这不是医学诊断或疗效保证 | 开始建档 → B02 | 稍后 |
| B01-S2 | 发现未完成草稿 | 上次的进度还在。；合格样本：12 / 60（示例）；下一项：常用词语；清除草稿需再次确认 | 继续采集 → B03 | 保留稍后 |

<a id="page-B02"></a>

## B02 语音采集计划

儿童端 · REQ-B02

### 整合目标

采集数量、类别、预计用时来自已审核collectionPlanVersion，20/30/10和5至8分钟为原型示例。分类详情不伪装已完成；拒绝权限可稍后。

### 服务依赖

API-29

PX-B02-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![B02 原包参考截图](prd_assets/B02.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\B02.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-B02-01 | B02-M01 三步采集进度 | 进入采集计划 | 高亮采集录音步骤；目标 B02 | 步骤状态来自真实采集记录 |
| CH-B02-02 | B02-M02 采集类别清单 | 点击单音节/词语/短句 | 查看20/30/10条任务与说明；目标 B02-S1 | 原图勾选不代表已采集；开发需分开状态 |
| CH-B02-03 | B02-M03 时长提示 | 查看预计时长 | 提示约5–8分钟，可随时暂停；目标 B02 | 耗时仅预估，不强制连续完成 |
| CH-B02-04 | B02-M04 开始采集 | 点击并授予录音权限 | 进入跟读采集；目标 B03 | 拒绝权限显示去设置或稍后 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：采集数量和时长为示例；分类点击进入说明状态，不是实际题库加载。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| B02-S1 | 采集任务详情 | 每次完成一小组，也很棒。；单音节：20个，例 ba / ma；常用词语：30个，例妈妈 / 喝水；短句：10句，例我想喝水；可随时暂停，已确认样本会保存 | 从第一题开始 → B03 | 返回计划 |
| B02-S2 | 未开启麦克风 | 无法开始采集，但其他功能仍可用。；到系统设置允许麦克风；也可以稍后再来建档；不会自动更改系统权限 | 查看设置指引 → B02 | 稍后采集 |

<a id="page-B03"></a>

## B03 跟读采集

儿童端 · REQ-B03

### 整合目标

按itemId显示示范，示范与录音互斥；按住或点按替代启停；真实幅值波形和时长。中断停录且未确认不上传；每次重录生成attemptId。

### 服务依赖

API-17、API-30

PX-B03-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![B03 原包参考截图](prd_assets/B03.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\B03.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-B03-01 | B03-M01 示范词与播放 | 点击扬声器 | 播放标准词音；播放期间不收音；目标 B03 | 播放失败可重试，不丢当前题 |
| CH-B03-02 | B03-M02 录音按钮与波形 | 按住录音，松开结束 | 显示时长与随输入变化的波形；目标 B03-S1 | 来电/切后台终止录音，不上传未确认片段 |
| CH-B03-03 | B03-M03 题目进度 | 本题合格后 | 题号递增，保留此前样本；目标 B04 | 不合格不会计入完成数 |
| CH-B03-04 | B03-M04 噪声与无声提示（补充） | 输入过低或无音频 | 提示靠近麦克风后重录；目标 B03-S2 | 不靠动画推断录音质量 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：按键进入示意录音状态，未访问麦克风、未采样、无真实样本累积。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| B03-S1 | 正在采集 · 妈妈 | 按住录音，松开完成。；00:03 · 示例时长；请自然地说，不必用力；上滑可取消本次录音 | 松开并检查 → B04 | 取消录音 |
| B03-S2 | 这次声音有点轻 | 没有足够清晰的声音，请再试一次。；靠近麦克风一点；选择安静环境；此前合格样本仍保留 | 重新录音 → B03 | 稍后继续 |

<a id="page-B04"></a>

## B04 录音质量检查

儿童端 · REQ-B04

### 整合目标

质量服务返回真实音量、噪声、时长结果及原因；不合格不计数。下一题按实际题序，最后有效样本到B05；新样本确认前保留旧样本。

### 服务依赖

API-18、API-30、API-31

PX-B04-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![B04 原包参考截图](prd_assets/B04.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\B04.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-B04-01 | B04-M01 录音完成反馈 | 录音质量检查返回 | 只在真实检查通过时显示对勾；目标 B04 | 上传失败不显示检查成功 |
| CH-B04-02 | B04-M02 质量三项 | 音量/噪声/时长检查 | 逐项展示结果，不合格指出原因；目标 B04-S1 | 阈值需算法验证，不能把2.4秒写死 |
| CH-B04-03 | B04-M03 下一题 | 通过后点击 | 继续B03；达到采集阶段则进入样本确认；目标 B03 | 样本计数决定下一路由 |
| CH-B04-04 | B04-M04 重录 | 点击重录 | 回到同题录音并替换前确认；目标 B04-S2 | 保留旧样本直到新样本确认 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：质量与2.4秒为固定样例；下一题固定回B03，尚未完成题目索引与自动结束逻辑。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| B04-S1 | 质量未通过 | 这次环境声音有点大。；✓ 音量适中；! 背景噪声偏高；✓ 时长可用；本条暂不计入合格样本 | 重录本题 → B03 | 稍后继续 |
| B04-S2 | 替换当前录音？ | 新录音确认前，仍保留原样本。；只重录本题，不清除整份档案；返回后可继续试听原样本 | 开始重录 → B03 | 保留原样本 |

<a id="page-B05"></a>

## B05 样本确认

儿童端 · REQ-B05

### 整合目标

展示真实合格及确认数量，逐条鉴权试听、移除或重录；同刻一段音频。最低条件来自算法配置，未配置不允许启动；确认后API-32异步返回jobId。

### 服务依赖

API-19、API-20、API-31、API-32、API-97

PX-B05-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![B05 原包参考截图](prd_assets/B05.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\B05.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-B05-01 | B05-M01 完成数与样本列表 | 进入页面 | 显示实际合格样本数/目标60；目标 B05 | 原图12/60为示例，不能当已完成 |
| CH-B05-02 | B05-M02 样本播放与检查 | 点击一条样本 | 逐条试听；同一时刻只播一个；目标 B05-S1 | 可删除或重录，计数同步更新 |
| CH-B05-03 | B05-M03 确认生成档案 | 达到服务端最低样本条件 | 确认上传并启动模型适配；目标 B06 | 最低样本数未定义，需产品算法确认 |
| CH-B05-04 | B05-M04 继续采集 | 点击继续采集 | 回到下一条未完成任务；目标 B03 | 不足条件时提示还需采集 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：12/60及样本列表为固定样例；试听只有提示与高亮，不播放正式音频。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| B05-S1 | 试听当前样本 | 妈妈 · 2.4秒（原图示例）；播放 / 暂停互斥；可重录此条或移除；移除后合格样本数减少 | 确认这条 → B05 | 重新录制 |
| B05-S2 | 还需要更多合格样本 | 达到算法要求后才能启动适配。；当前：12 / 60（参考图）；最低启动条件：待算法确认；可以保存进度，稍后继续 | 继续采集 → B03 | 保存稍后 |

<a id="page-B06"></a>

## B06 模型适配中

儿童端 · REQ-B06

### 整合目标

按jobId恢复排队/运行/验证/成功/失败/取消状态，无真实百分比显示不确定加载。成功产生识别档案版本，离页不取消任务；重试不重复建档。

### 服务依赖

API-32、API-33、API-34、API-35

PX-B06-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![B06 原包参考截图](prd_assets/B06.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\B06.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-B06-01 | B06-M01 适配进度环 | 任务状态轮询/推送 | 进度只跟随服务端真实值；目标 B06-S1 | 无百分比时显示不确定加载，不伪造78% |
| CH-B06-02 | B06-M02 分阶段状态 | 阶段回执更新 | 分析→建模→适配→验证；目标 B06 | 后一步不得早于前一步完成 |
| CH-B06-03 | B06-M03 后台进行提示 | 点击返回 | 可后台等待，回访恢复进度；目标 C01 | 离开页面不取消服务端任务 |
| CH-B06-04 | B06-M04 失败与重试（补充） | 任务失败/连接中断 | 说明失败原因，保留样本重试；目标 B06-S2 | 重试幂等，不重复建档 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：78%进度为固定样例，完成态由按钮打开，无后台任务或自动完成检测。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| B06-S1 | 专属识别档案已就绪 | 模型完成验证后，可以开始使用。；✓ 特征分析完成；✓ 模型适配完成；✓ 服务端验证通过后启用 | 体验实时表达 → C01 | 查看档案 |
| B06-S2 | 适配暂未完成 | 网络或服务暂不可用，样本不会丢失。；保留已确认样本；重试使用同一任务标识；离开后可继续查看进度 | 重新查询 → B06 | 返回首页 |

<a id="page-C01"></a>

## C01 表达首页·待录音

儿童端 · REQ-C01

### 整合目标

保留八类场景与场景内短语管理，新增场景1至12字、1至4条每条≤30字。场景候选确认才生效；双建档入口首屏直达B01/G01；快捷短语到C04不直接播放。

### 服务依赖

API-15、API-16、API-21

PX-C01-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![C01 原包参考截图](prd_assets/C01.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\C01.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-C01-01 | C01-M01 交流场景选择与管理 | 点击场景下拉/齿轮 | 选择日常/学校/家庭/购物/医院/公园/交通/就餐；支持新增场景，切换后回表达首页；目标 C01-S1 | 场景仅辅助识别，不强行改写原意 |
| CH-C01-02 | C01-M02 按住说话主控 | 按住麦克风 | 进入正在录音，触感确认；目标 C02 | 权限拒绝转文字与快捷短语 |
| CH-C01-03 | C01-M03 快捷短语卡 | 点击我要喝水等 | 直接带入待确认短语，用户决定播报；目标 C04 | 不得误触后立即高声自动播报 |
| CH-C01-04 | C01-M05 底部导航 | 点击训练/绘本/成长/我的 | 分别进入D01/E01/F05/F01；目标 D01 | 统一导航口径，原图各页标签有差异 |
| CH-C01-05 | C01-M05 语音档案独立入口 | 首屏卡片点击 | 直接进入目标页面，复用实际访问栈返回；目标 B01 | 不增加介绍中间页；按来源返回；触控面积至少48px |
| CH-C01-06 | C01-M06 声线建档独立入口 | 首屏卡片点击 | 直接进入目标页面，复用实际访问栈返回；目标 G01 | 不增加介绍中间页；按来源返回；触控面积至少48px |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：新增双入口首屏可见。快捷短语进入确认页；录音按钮点击跳转，不具备按住采样能力。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| C01-S1 | 交流场景 | 选择当前场景，声伴会提供相关的常用表达。；日常交流 / 在学校 / 在家里 / 去购物；去医院 / 在公园 / 乘坐交通 / 就餐；新增场景：填写名称和常用表达；选择后回到首页，不自动录音或播报 | 使用此场景 → C01 | 取消 |
| C01-S3 | 新增交流场景 | 用熟悉的名字，让表达更轻松。；场景名称；常用表达（每行一条）；仅保存为本人的场景；不自动共享 | 保存场景 → C01-S1 | 取消 |

<a id="page-C02"></a>

## C02 正在录音

儿童端 · REQ-C02

### 整合目标

真实录音计时和波形，松开/结束提交，上滑/取消丢弃。切导航前确认丢弃，系统中断立即停录；不以动画或按钮高亮作为采音证明。

### 服务依赖

API-17、API-26

PX-C02-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![C02 原包参考截图](prd_assets/C02.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\C02.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-C02-01 | C02-M01 录音状态与计时 | 按住进入 | 计时从0开始，按真实输入驱动；目标 C02 | 演示动画不代表真实麦克风在工作 |
| CH-C02-02 | C02-M02 实时音量波形 | 收到音频帧 | 波形高度随幅值变化；目标 C02 | 静音显示低幅并提示 |
| CH-C02-03 | C02-M03 松开结束 | 松开指针/结束按钮 | 停止收音并提交识别；目标 C03 | 触摸与键盘均有开始/结束替代 |
| CH-C02-04 | C02-M04 取消与中断（补充） | 上滑取消或系统中断 | 丢弃未提交片段，回待录音；目标 C02-S2 | 录音时导航切换需先确认丢弃 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：00:03与波形为固定/循环演示，不是真实计时；结束按钮仅切到识别页。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| C02-S1 | 录音进行中 | 示意动效，不访问麦克风。；00:03；波形跟随真实音量的实现待接入；松开结束 / 上滑取消 | 结束并识别 → C03 | 取消录音 |
| C02-S2 | 录音已中断 | 可能有来电或应用切到后台。；未提交的片段不会上传；已完成记录不受影响；请准备好后重新开始 | 重新录音 → C01 | 回到首页 |

<a id="page-C03"></a>

## C03 AI识别处理中

儿童端 · REQ-C03

### 整合目标

实际上传及识别阶段响应驱动；高/低置信均到C04，低置信可提供2至3真实候选。超时允许取消、同键重试或文字输入；旧会话响应丢弃。

### 服务依赖

API-18、API-21、API-22、API-26

PX-C03-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![C03 原包参考截图](prd_assets/C03.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\C03.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-C03-01 | C03-M01 伙伴等待动画 | 录音提交成功 | 星星轻浮动，处理中明确可见；目标 C03 | 减少动态时显示静态图标与文字 |
| CH-C03-02 | C03-M02 增强/识别/理解进度 | 收到各阶段结果 | 依次勾选，不制造虚假完成；目标 C03 | 低置信度不能自动转播报 |
| CH-C03-03 | C03-M03 识别结果路由（补充） | 识别完成 | 高置信进入确认，低置信给备选；目标 C04 | 候选结果由用户确认 |
| CH-C03-04 | C03-M04 超时恢复（补充） | 超过产品设定等待阈值 | 取消、重试或手动输入；目标 C03-S2 | 不无限旋转，无声样本回C01 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：阶段文字为示例，需点击查看识别结果才继续；无识别接口或超时响应。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| C03-S1 | 我听到了几个可能的意思 | 请选择你真正想说的。；我想喝水；我想喝果汁；都不是，我再说一遍 | 选择第一句 → C04 | 重新说 |
| C03-S2 | 等待时间有点长 | 识别服务暂未响应。；你可以重试本次识别；也可以直接输入文字；取消后不再自动播报任何结果 | 重试识别 → C03 | 手动输入 |

<a id="page-C04"></a>

## C04 表达识别确认

儿童端 · REQ-C04

### 整合目标

显示原识别与候选，用户确认保存confirmedText及revision；试听需主动点击且明确为合成。确认后才发起选定声线播报；修改到C05。

### 服务依赖

API-23

PX-C04-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![C04 原包参考截图](prd_assets/C04.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\C04.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-C04-01 | C04-M01 识别文字与试听 | 点击扬声器 | 仅按用户操作试听当前文本；目标 C04 | 保存用户原始输入，修改结果另存 |
| CH-C04-02 | C04-M02 对就是这个 | 点击确认 | 以选定声线播报确认文本；目标 C06 | 朗读前检查媒体音量与设备状态 |
| CH-C04-03 | C04-M03 不是我要修改 | 点击修改 | 进入修改与重试；目标 C05 | 低置信度默认停留此页 |
| CH-C04-04 | C04-M04 歧义候选（补充） | 存在多条近似结果 | 展示2–3个候选及重新说；目标 C04-S1 | 不根据情绪推断用户未说的内容 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：可确认或转修改；试听只演示；没有基于真实置信度的候选选择。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| C04-S1 | 请选择表达内容 | 没有自动替你决定答案。；○ 我想喝水；○ 我想喝果汁；○ 都不是 | 确认选择 → C04 | 重新说 |
| C04-S2 | 先不要播报 | 不确定时可以重新说或改文字。；原始文字仍保留；确认后才开始语音合成 | 修改文字 → C05 | 返回确认 |

<a id="page-C05"></a>

## C05 修改表达内容

儿童端 · REQ-C05

### 整合目标

编辑草稿与已确认值分离；清空可撤销，空白不能提交；取消恢复原内容，重录保留草稿。确认修改返回C04而非直接播报；软键盘不挡操作。

### 服务依赖

API-23

PX-C05-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![C05 原包参考截图](prd_assets/C05.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\C05.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-C05-01 | C05-M01 可编辑文本框 | 点击文本 | 唤起键盘并定位光标；目标 C05-S1 | 滚动保持输入框不被键盘遮挡 |
| CH-C05-02 | C05-M02 重新说一遍 | 点击重新说 | 保留原文草稿后重录；目标 C02 | 取消重录可恢复原文 |
| CH-C05-03 | C05-M03 手动修改文字 | 修改后提交 | 返回确认页，不直接播报；目标 C04 | 原图缺保存键，补充确认修改动作 |
| CH-C05-04 | C05-M04 清空与撤销 | 点击清空 | 清空并短暂提供撤销；目标 C05-S2 | 空白文本不能播报 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：输入直接写draft.text，取消返回不会恢复原稿；清空、撤销、长度限制未实现。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| C05-S1 | 手动修改文字 | 修改完成后，还会请你确认。；表达内容：我想喝温水；光标可移动，支持系统键盘；底部操作区跟随键盘上移 | 确认修改 → C04 | 取消修改 |
| C05-S2 | 内容为空 | 先写下一句话，再确认表达。；清空后短暂提供撤销入口；不允许把空文本提交给播报服务 | 撤销清空 → C05 | 继续编辑 |

<a id="page-C06"></a>

## C06 清晰播报

儿童端 · REQ-C06

### 整合目标

播放、暂停、恢复、结束、失败互斥且按实际音频回调。设备断开不自动外放，用户主动选择手机；失败留文本；结束后允许重新表达而非自动录音。

### 服务依赖

API-24、API-25

PX-C06-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![C06 原包参考截图](prd_assets/C06.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\C06.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-C06-01 | C06-M01 播报声场动效 | TTS开始播放 | 声波随音量变化，显示正在播报；目标 C06 | 需用户确认后播放，不自动录音 |
| CH-C06-02 | C06-M02 当前文本与波形 | 点击文本卡 | 暂停/继续播放，保留文本；目标 C06-S1 | 切到后台按音频会话策略处理 |
| CH-C06-03 | C06-M03 表达完成 | 播放结束回调 | 显示完成，再提供重新表达；目标 C01 | 原图同时出现播报/完成，开发需互斥 |
| CH-C06-04 | C06-M04 播放失败（补充） | 输出设备断连或合成失败 | 提示切手机扬声器或重试；目标 C06-S2 | 不自动切扬声器外放隐私内容 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：确认文本可展示；点击试听按钮只切本地标志/提示，没有TTS；播放标题未随局部按钮更新形成完整状态机。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| C06-S1 | 播报已暂停 | 我想喝水；当前声线：标准播报；进度：00:01 / 00:03（示例）；点继续，从当前位置播放 | 继续播报 → C06 | 结束播报 |
| C06-S2 | 播放设备已断开 | 为了保护隐私，未自动切换外放。；保留已确认文字；可以重新连接设备；或主动选择手机扬声器 | 使用手机播放 → C06 | 暂不播放 |

<a id="page-D01"></a>

## D01 训练中心

儿童端 · REQ-D01

### 整合目标

四模块直接进入D02/D05/D08/E03，无中间模块选择页。计划任务显示taskInstanceId来源、有效版本和继续进度；训练设置只放时长、音频与休息，不加入体验调试。

### 服务依赖

API-42、API-43、API-46

PX-D01-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![D01 原包参考截图](prd_assets/D01.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\D01.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-D01-01 | D01-M01 主题训练横幅 | 进入训练中心 | 展示推荐主题与伙伴反馈；目标 D01 | 不依据未确认诊断直接推荐 |
| CH-D01-02 | D01-M02 训练中心直接入口 | 选择发音/词语/句子/社交 | 点击图标直接进入发音D02、词语D05、句子D08、社交E03，不经过选择训练模块页；目标 D02 | 句子和社交练习为补充模块说明 |
| CH-D01-03 | D01-M03 开始训练 | 选定课程后点击 | 进入当前难度的首题；目标 D02 | 支持从上次进度继续 |
| CH-D01-04 | D01-M04 训练设置 | 点击齿轮 | 设置每次时长与音频提示；目标 D01-S2 | 监护人可限制单次练习时间 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：四模块卡片直接跳转；训练设置是通用补充面板，计划任务未由后台下发。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| D01-S2 | 本次训练设置 | 建议由监护人协助安排。；单次时长：5分钟（建议值）；标准示范：手动播放；休息提醒：开启；难度：根据已确认档案推荐 | 保存设置 → D01 | 取消 |

<a id="page-D02"></a>

## D02 声母练习

儿童端 · REQ-D02

### 整合目标

声母b文本清晰：双唇轻轻闭合，短暂蓄气后迅速打开。发音短而轻，不要用力送气。提示经专业审核；实际跟读结果带itemId进入D06。

### 服务依赖

API-43、API-44、API-47

PX-D02-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![D02 原包参考截图](prd_assets/D02.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\D02.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-D02-01 | D02-M01 题号与字母卡 | 进入本题 | 显示b及题号；字卡轻淡入；目标 D02 | 原图b发音文字需专业人员校对 |
| CH-D02-02 | D02-M02 标准发音试听 | 点击听标准发音 | 播放一次，可再次点按重听；目标 D02 | 示范播放结束后才开启跟读 |
| CH-D02-03 | D02-M03 声母 b 清晰口型提示 | 点击口型说明 | 原生文字：双唇轻轻闭合，短暂蓄气后迅速打开。发音短而轻，不要用力送气。；目标 D02-S1 | 口型图是静态示意，不当作精准医学模型 |
| CH-D02-04 | D02-M04 跟读与上一题下一题 | 点击麦克风开始/结束 | 录音后进入反馈，可前后切题；目标 D06 | 拒绝权限仍可听示范与看提示 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：b提示已清晰重建；跟读按钮直接到D06固定反馈，无实际录音评分。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| D02-S1 | 声母 b · 口型说明 | 先听示范，再轻松跟读。；双唇轻轻闭合。；短暂蓄气后迅速打开。；发音短而轻，不要用力送气。 | 听完开始跟读 → D02 | 返回 |
| D02-S2 | 没有收到有效录音 | 我们再试一次，不计为错误。；检查麦克风权限；播放示范时不采集声音；说完后点击结束 | 再试一次 → D02 | 先听示范 |

<a id="page-D03"></a>

## D03 韵母练习

儿童端 · REQ-D03

### 整合目标

韵母a文本清晰：嘴自然张大，舌头放平，舌尖轻抵下齿背。放松发声，发出a的声音。示范互斥，没声音不计错误，允许休息。

### 服务依赖

API-44、API-47

PX-D03-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![D03 原包参考截图](prd_assets/D03.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\D03.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-D03-01 | D03-M01 韵母字卡 | 进入本题 | 显示a与本题进度；目标 D03 | 字卡、拼音与音频必须一致 |
| CH-D03-02 | D03-M02 听标准发音 | 点击扬声器 | 播放韵母示范；目标 D03 | 播放互斥，不与录音同时进行 |
| CH-D03-03 | D03-M03 韵母 a 清晰口型提示 | 点击口型卡 | 原生文字：嘴自然张大，舌头放平，舌尖轻抵下齿背。放松发声，发出 a 的声音。；目标 D03-S1 | 不要求儿童长时间憋气或用力 |
| CH-D03-04 | D03-M04 跟读与切题 | 点麦克风录音结束 | 进入反馈；下一题为音节；目标 D06 | 无有效音频则重录，不显示0分惩罚 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：a提示已清晰重建；跟读按钮直接到D06固定反馈，无实际录音评分。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| D03-S1 | 韵母 a · 口型说明 | 保持嘴部放松，按照示范练习。；嘴自然张大，舌头放平。；舌尖轻抵下齿背。；放松发声，发出 a 的声音。 | 开始跟读 → D03 | 稍后 |
| D03-S2 | 先休息一下也可以 | 没有声音不等于发音错误。；当前题不计分；已完成的题目仍保留 | 重新开始 → D03 | 回训练中心 |

<a id="page-D04"></a>

## D04 音节练习

儿童端 · REQ-D04

### 整合目标

ba/pa/ma选中后字卡、音频、评分目标同步；录音中先结束或取消再换题。切换不得携带上题评分，返回保留真实完成项。

### 服务依赖

API-44、API-47

PX-D04-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![D04 原包参考截图](prd_assets/D04.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\D04.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-D04-01 | D04-M01 音节字卡及试听 | 点击听标准发音 | 播放选中音节；目标 D04 | ba/pa/ma与录音题绑定 |
| CH-D04-02 | D04-M02 音节切换 | 点击ba/pa/ma | 选中项滑块180ms切换；目标 D04-S1 | 录音中禁止直接换题，先结束或取消 |
| CH-D04-03 | D04-M03 示范伙伴 | 查看示范 | 伙伴轻反馈，不遮挡口型或字卡；目标 D04 | 避免用夸张动画干扰练习 |
| CH-D04-04 | D04-M04 录音与题目导航 | 录音结束 | 提交本音节评估；目标 D06 | 返回保留已完成题目 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：ba/pa/ma点击可更新字卡；当前未保存题目上下文或实际发音音频。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| D04-S1 | 切换到 pa | 当前未在录音，可以切换。；ba / pa / ma 为同组示例；新音节与标准音频同步；切换后不沿用旧题评分 | 练习 pa（示意） → D04 | 取消 |
| D04-S2 | 结束录音再换题 | 当前正在采集 ba。；直接换题会导致音频错配；可以提交当前录音或取消 | 结束并评估 → D06 | 取消本条 |

<a id="page-D05"></a>

## D05 词语练习

儿童端 · REQ-D05

### 整合目标

汉字、拼音、图片、标准音按同一contentVersionId绑定；前后导航跳题不当完成。无声/噪声/多人输入按质量规则重录；不固定“苹果”结果。

### 服务依赖

API-44、API-47

PX-D05-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![D05 原包参考截图](prd_assets/D05.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\D05.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-D05-01 | D05-M01 图片词语拼音 | 进入本题 | 苹果图片、汉字、拼音联合展示；目标 D05 | 内容需词库校对，不能只复用图片文字 |
| CH-D05-02 | D05-M02 标准发音 | 点击听标准发音 | 播放词语示范音；目标 D05 | 可降速试听但不改变原始训练音频 |
| CH-D05-03 | D05-M03 词语跟读 | 点击录音再结束 | 进入音节级反馈；目标 D06 | 检测过短、噪声、多人声音则重录 |
| CH-D05-04 | D05-M04 上下题导航 | 点击下一题/上一题 | 切换题卡并更新进度；目标 D05-S1 | 跳题不等于完成，保留未练标记 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：苹果图片与拼音为示例；下一题直达D06，未积累有效练习结果。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| D05-S1 | 词语选择 · 补充状态 | 每个词语绑定独立图片、拼音与音频。；当前：苹果 píng guǒ；下一词示例：喝水 hē shuǐ；其他词语图片待补，未冒用原图 | 返回当前练习 → D05 | 关闭 |
| D05-S2 | 这段录音不太清楚 | 请在安静一点的地方再试试。；不展示惩罚性分数；上一题结果保持不变 | 重新录制 → D05 | 跳过本题 |

<a id="page-D06"></a>

## D06 发音反馈

儿童端 · REQ-D06

### 整合目标

只显示当前attempt的真实分或unscored原因，附算法/量表版本；音素对应及建议经审核。再试返回原itemId，低分可继续，不强制反复练习。

### 服务依赖

API-44、API-47

PX-D06-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![D06 原包参考截图](prd_assets/D06.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\D06.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-D06-01 | D06-M01 本次评分环 | 评分返回 | 从0至实际分数过渡600ms；目标 D06 | 86%为参考图示例，不是检测结论 |
| CH-D06-02 | D06-M02 音节拆解结果 | 点问题音节 | 展开示范对比和具体练习建议；目标 D06-S1 | 示例苹果与p/ing/guo映射需专业校对 |
| CH-D06-03 | D06-M03 AI建议 | 查看建议 | 用正向具体句子说明改进方向；目标 D06 | 不显示临床诊断，不作疗效保证 |
| CH-D06-04 | D06-M04 再试一次/下一题 | 点击再试或继续 | 重试回当前题；完成题组到总结；目标 D07 | 低分也允许继续，不能强迫重复 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：86%及发音分解是固定样例；再试一次固定到D05，而非记住实际来源题。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| D06-S1 | 一起练习需要改进的部分 | 先听一遍，再慢慢跟读。；当前问题音节：guǒ（原图示例）；标准示范与自己的录音可对比；建议内容以专业审阅词库为准 | 再练一次 → D05 | 下一题 |
| D06-S2 | 评估暂时不可用 | 本次练习已保留，暂不生成分数。；可重试评估；或继续练习其他题；不把网络失败显示为低分 | 重新评估 → D06 | 继续练习 |

<a id="page-D07"></a>

## D07 训练完成

儿童端 · REQ-D07

### 整合目标

真实完成提交成功才显示已同步总结和奖励；离线展示待同步，禁止重复结算。星星、连续天数、题数、有效时长均来自服务，不显示固定提升百分比。

### 服务依赖

API-45、API-47

PX-D07-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![D07 原包参考截图](prd_assets/D07.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\D07.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-D07-01 | D07-M01 表扬与伙伴 | 训练成功提交 | 彩纸及伙伴表扬仅播放一次；目标 D07 | 先落库后奖励，断网不伪造已入账 |
| CH-D07-02 | D07-M02 星星连续天数能力 | 结算返回 | 展示本次星星、连续训练记录；目标 D07-S1 | 能力提升需历史计算，不固定+3% |
| CH-D07-03 | D07-M03 训练收获 | 查看训练总结 | 列出练习内容与建议复习项；目标 D07 | 只基于本次有效训练数据 |
| CH-D07-04 | D07-M04 回训练中心 | 点击返回 | 返回训练中心，更新状态；目标 D01 | 重复进入完成页不重复发奖励 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：星星、天数、音节数固定展示，无奖励幂等与真实完成事件。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| D07-S1 | 本次奖励明细 | 每份努力都值得记录。；星星：10（原图示例）；训练时长与完成题数按实际记录；奖励交易标识保证不重复入账 | 去看我的伙伴 → F01 | 返回训练 |
| D07-S2 | 记录同步中 | 你已经完成练习，我们会继续同步。；本地保存训练结果；网络恢复后重试；奖励未确认前显示待同步 | 回训练中心 → D01 | 查看同步状态 |

<a id="page-D08"></a>

## D08 句子拼一拼

儿童端 · REQ-D08

### 整合目标

词块有实例ID，支持排序、删除、撤销、清空和下一句；整句试听与跟读互斥。保持题目上下文，不用追加字符串冒充可排序拼句。

### 服务依赖

API-43、API-44、API-47

PX-D08-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![D08 原包参考截图](prd_assets/D08.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\D08.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-D08-01 | D08-M01 词语块排序 | 点击词语块 | 组合为我想喝水，可撤销重排；目标 D08 | 无有效语音不扣分；保留已完成题目 |
| CH-D08-02 | D08-M02 整句试听与跟读 | 点击试听/录音 | 试听已组合句子；录音结束后确认；目标 D06 | 无有效语音不扣分；保留已完成题目 |
| CH-D08-03 | D08-M03 下一句与返回 | 点击下一句或返回 | 题目按任务单推进；返回训练中心；目标 D01 | 无有效语音不扣分；保留已完成题目 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：词块点击仅追加文本；排序、撤销、清空、下一句未实现；跟读仍到固定反馈。

<a id="page-E01"></a>

## E01 绘本书架

儿童端 · REQ-E01

### 整合目标

生活/动物/情绪/童话分类就地更新对应书单，空类有空态。封面携带bookVersionId直达E02，恢复该书页码；书架独立入口不拦截封面。

### 服务依赖

API-46、API-48

PX-E01-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![E01 原包参考截图](prd_assets/E01.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\E01.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-E01-01 | E01-M01 绘本主题横幅 | 点击推荐绘本 | 进入当前推荐书阅读页；目标 E02 | 未下载时先展示加载状态 |
| CH-E01-02 | E01-M02 分类导航 | 点击生活/动物/情绪/童话 | 点击分类图标就地更新下方书单，不弹说明页，不进入书架；目标 E01 | 无内容显示空态，不用无关书填充 |
| CH-E01-03 | E01-M03 绘本封面直接阅读 | 点击封面/我的书架 | 每张封面直接打开对应绘本和已保存页码；书架只由独立书架按钮进入；目标 E02 | 我的书架区别于热门推荐 |
| CH-E01-04 | E01-M04 开始阅读 | 点击开始阅读 | 进入选中书籍续读页；目标 E02 | 缺资源给重新下载入口 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：分类可筛选并按bookId直达阅读。生活分类当前显示全部，童话复用彩虹，需正式内容映射。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| E01-S1 | 绘本分类 · 生活故事 | 先选一本想读的故事。；小熊的新朋友 · 原图已有封面；勇敢的小火车 · 原图已有封面；彩虹是什么 · 原图已有封面 | 阅读小熊的故事 → E02 | 返回 |
| E01-S2 | 我的书架 · 空态 | 第一次阅读后，会在这里留下进度。；还没有收藏或阅读记录；可先从热门绘本开始 | 去读一本书 → E01 | 返回书架 |

<a id="page-E02"></a>

## E02 绘本阅读

儿童端 · REQ-E02

### 整合目标

页码、插画、正文、配音匹配资源版本；首末页禁越界。跟读、问答、说一说、创编页内展开可收起；草稿按书页保存，离开提示；不加入中间说明页。

### 服务依赖

API-44、API-47、API-48

PX-E02-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![E02 原包参考截图](prd_assets/E02.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\E02.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-E02-01 | E02-M01 故事插画与文本 | 进入当前页/点击朗读 | 展示本页插画和原文，朗读需用户触发；目标 E02 | 不能把第2页素材伪装成整本8页 |
| CH-E02-02 | E02-M02 上一页下一页 | 点击翻页 | 在同一阅读页更新插画、文本和页码；无翻页规格补充页；目标 E02 | 到首页/末页禁用越界按钮 |
| CH-E02-03 | E02-M03 跟读/问答/说一说 | 点功能 | 阅读页下方就地切换跟读、问答、说一说面板，不跳转阅读小任务页；目标 E02 | 自由表达不给唯一正确答案 |
| CH-E02-04 | E02-M04 创编故事 | 点击创编故事 | 阅读页就地展开创编输入，确认后保存草稿；不出现中间说明页；目标 E02 | 创编为补充交互；先确认再保存 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：书籍页码独立保存，工具页内展开。小熊各页复用插画；录音按钮为示意；创编输入切换/离页会丢失；阅读工具暂无显式收起按钮。

<a id="page-E03"></a>

## E03 情景对话选择

儿童端 · REQ-E03

### 整合目标

五场景选择才进入E04，不自动录音。我的练习用真实实例；资源失败可重试或使用已授权缓存，不展示不存在内容。

### 服务依赖

API-46

PX-E03-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![E03 原包参考截图](prd_assets/E03.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\E03.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-E03-01 | E03-M01 情景引导 | 首次进入 | 明确选择情景再开始练习；目标 E03 | 不直接录音 |
| CH-E03-02 | E03-M02 五个情景入口 | 点击学校/家庭/购物/医院/公园 | 进入该情景任务；目标 E04 | 仅学校有原图；其他场景内容待补素材 |
| CH-E03-03 | E03-M03 我的练习 | 点击我的练习 | 展示进行中和已完成任务；目标 E03-S1 | 未练习显示友好空态 |
| CH-E03-04 | E03-M04 场景资源加载（补充） | 场景未缓存 | 显示下载进度或重试；目标 E03-S2 | 离线优先提供已缓存任务 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：五场景可以选择；无远程资源加载、练习记录或任务列表服务。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| E03-S1 | 我的情景练习 | 记录从真实完成的任务产生。；在学校 · 进行中（示例）；在家里 · 尚未开始；其他场景素材待补 | 继续学校练习 → E04 | 返回选择 |
| E03-S2 | 资源暂未加载 | 这次可以先练习已有内容。；检查网络后重试；已缓存内容仍可使用；未下载完成不显示空白插画 | 重试加载 → E03 | 使用学校示例 |

<a id="page-E04"></a>

## E04 学校情景·表达需求

儿童端 · REQ-E04

### 整合目标

题问、参考回答、反馈对应所选场景；真实识别后可改、试听、确认、重说或跳过。语义可接受，不要求逐字；步骤由任务版本驱动，原型5步不硬编码。

### 服务依赖

API-43、API-44、API-45、API-47

PX-E04-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![E04 原包参考截图](prd_assets/E04.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\E04.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-E04-01 | E04-M01 任务进度与提问 | 进入第2步 | 展示老师提问，可点击重听；目标 E04 | 问题朗读和收音互斥 |
| CH-E04-02 | E04-M02 按住说话 | 按住说话，松开提交 | 识别后将句子放入结果卡；目标 E04-S1 | 允许孩子使用快捷短句替代语音 |
| CH-E04-03 | E04-M03 回答结果与试听 | 点击播放/确认 | 试听老师我想喝水，保留可修改；目标 E04 | 语义可接受即可，不强制逐字匹配 |
| CH-E04-04 | E04-M04 重说一次/下一步 | 点击重说或下一步 | 重录当前步；完成5步后总结；目标 E04-S2 | 未有有效答案也提供跳过而非死锁 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：标题随场景变更；除家庭外参考句均复用学校句，反馈是通用补充状态。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| E04-S1 | 轮到你说啦 | 你想和老师说什么呢？；正在录音 · 00:03（示意）；可以说：老师，我想喝水；只需表达清楚意思，不必逐字一致 | 结束并确认 → E04 | 取消录音 |
| E04-S2 | 情景练习完成 | 这是第5步完成后的补充状态。；✓ 完成需求表达；✓ 学会礼貌地发起交流；可以再练一次，也可以休息 | 回场景列表 → E03 | 再练一次 |

<a id="page-F01"></a>

## F01 我的伙伴

儿童端 · REQ-F01

### 整合目标

首屏双入口B01/G01优先于伙伴；等级与成长值从账本读取，无数据不伪填720/1000。任务与足迹显示真实事件，不制造依赖或愧疚。

### 服务依赖

API-42、API-45、API-49

PX-F01-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![F01 原包参考截图](prd_assets/F01.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\F01.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-F01-01 | F01-M01 伙伴反馈与问候 | 进入伙伴页 | 展示与今天训练相关的鼓励；目标 F01 | 不制造伙伴依赖或愧疚感 |
| CH-F01-02 | F01-M02 等级与成长值 | 奖励入账 | 进度条变化，满级后更新等级；目标 F01-S1 | 720/1000是示例，真实值来自账本 |
| CH-F01-03 | F01-M03 装扮伙伴/勋章成就 | 点击入口 | 分别进入装扮和勋章墙；目标 F02 | 成长导航统一至F05 |
| CH-F01-04 | F01-M04 任务中心/成长足迹 | 点击入口 | 查看任务及历史成长记录；目标 F01-S2 | 原图未提供独立详情，标注补充设计 |
| CH-F01-05 | F01-M05 语音档案独立入口 | 首屏卡片点击 | 直接进入目标页面，复用实际访问栈返回；目标 B01 | 不增加介绍中间页；按来源返回；触控面积至少48px |
| CH-F01-06 | F01-M06 声线建档独立入口 | 首屏卡片点击 | 直接进入目标页面，复用实际访问栈返回；目标 G01 | 不增加介绍中间页；按来源返回；触控面积至少48px |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：双入口已放在首屏顶部；等级与成长值为固定示例，任务和足迹仍是通用状态面板。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| F01-S1 | 等级提升 · 示例 | 成长值达到阈值后触发。；Lv.6 → Lv.7（示意）；新装扮解锁按真实规则展示；只播放一次庆祝，不重复发奖 | 去装扮伙伴 → F02 | 稍后 |
| F01-S2 | 今日任务与足迹 | 这里记录你的努力，不与别人比较。；完成一次发音练习；读一页绘本并说一说；用自己的方式表达一个需求；成长记录按日期查看 | 去训练 → D01 | 返回伙伴 |

<a id="page-F02"></a>

## F02 伙伴装扮

儿童端 · REQ-F02

### 整合目标

分类实际过滤拥有物品；试穿只改草稿，离开可保存或放弃。未拥有到F03预览，不立即扣星；不同部位兼容规则由资产定义。

### 服务依赖

API-49、API-51

PX-F02-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![F02 原包参考截图](prd_assets/F02.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\F02.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-F02-01 | F02-M01 服饰饰品特效场景 | 点击顶部分组 | 内容交叉淡入，保留各类选择；目标 F02 | 未保存装扮只在本地预览 |
| CH-F02-02 | F02-M02 伙伴与左右切换 | 切换已拥有服饰 | 伙伴保持位置，装备淡入；目标 F02-S1 | 未拥有物品引导商店，不直接扣星星 |
| CH-F02-03 | F02-M03 分类网格 | 点击上衣/帽子/眼镜等 | 过滤对应物品；目标 F02 | 无拥有物品展示空态和商店入口 |
| CH-F02-04 | F02-M04 商店与预览 | 点击衣服图标或试穿 | 商店购买后到装扮预览；目标 F03 | 离开未保存状态前确认 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：标签和道具高亮可操作，不改变实际伙伴装备或分类资源。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| F02-S1 | 试穿星空卫衣 | 这是未保存的本地预览。；上衣：星空卫衣；帽子：星星帽；可继续搭配或去预览保存 | 查看完整搭配 → F04 | 取消试穿 |
| F02-S2 | 离开前保存吗？ | 当前搭配尚未保存。；离开可放弃本次修改；原来保存的装扮不会受影响 | 去保存 → F04 | 放弃修改 |

<a id="page-F03"></a>

## F03 服饰商店

儿童端 · REQ-F03

### 整合目标

商品列表支持分类与已拥有；确认价格、余额和物品后兑换。服务端原子扣减与入库，余额不足/已拥有/重复提交不得扣款；不引入现金补足。

### 服务依赖

API-49、API-50

PX-F03-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![F03 原包参考截图](prd_assets/F03.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\F03.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-F03-01 | F03-M01 商店筛选 | 点击推荐/热门/限定/已拥有 | 展示对应物品列表；目标 F03 | 限定规则需明确，避免倒计时施压 |
| CH-F03-02 | F03-M02 商品与星星价格 | 点击星空卫衣等 | 预览价格、余额与确认兑换；目标 F03-S1 | 只使用训练星星；不引入现金支付 |
| CH-F03-03 | F03-M03 兑换确认（补充） | 点击兑换 | 检查余额、扣除星星并入库；目标 F04 | 请求幂等；余额不足不扣减 |
| CH-F03-04 | F03-M04 关闭商店 | 点击关闭 | 返回伙伴装扮，保留选择；目标 F02 | 取消兑换不改变余额 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：展示固定商品和价格，均到同一兑换说明，无余额/拥有状态/扣款实现。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| F03-S1 | 确认兑换星空卫衣 | 只使用训练获得的星星。；价格：200星星；当前余额：260（示例）；兑换后余额：60（示例）；再次点击不会重复扣除 | 确认兑换（演示） → F04 | 取消 |
| F03-S2 | 星星还不够 | 可以继续使用已经拥有的装扮。；当前余额：120（示例）；需要：200星星；不提供现金补足入口 | 去看已拥有 → F02 | 返回商店 |

<a id="page-F04"></a>

## F04 装扮预览

儿童端 · REQ-F04

### 整合目标

预览按真实装备资产合成，移除更新草稿；仅2D时禁旋转，放大1至2倍为建议。保存成功才回F01；失败保留草稿，原装备不改变。

### 服务依赖

API-49、API-51

PX-F04-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![F04 原包参考截图](prd_assets/F04.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\F04.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-F04-01 | F04-M01 全身试穿预览 | 进入预览 | 保持伙伴形象与装扮搭配；目标 F04 | 静态原图非真实3D模型 |
| CH-F04-02 | F04-M02 旋转放大 | 点击旋转/放大 | 有3D资产才旋转；无资产仅放大2D；目标 F04-S1 | 不能宣称现有PNG具备360度模型 |
| CH-F04-03 | F04-M03 已搭配及移除 | 点击物品叉号 | 移除该部位并更新预览；目标 F04 | 未保存只改变草稿 |
| CH-F04-04 | F04-M04 保存装扮 | 点击保存 | 保存成功后返回伙伴页；目标 F01 | 保存失败保留草稿且可重试 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：移除只改变当前元素透明度；保存按钮仅返回F01；旋转、放大和实际装备保存未实现。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| F04-S1 | 查看装扮细节 | 当前原稿为二维图片。；双指放大范围建议1–2倍；没有3D资产时禁用旋转功能；返回时恢复原始比例 | 返回预览 → F04 | 关闭 |
| F04-S2 | 保存暂未成功 | 你的搭配草稿仍在。；网络恢复后可以重试；旧装扮仍然有效 | 重试保存 → F04 | 保留草稿 |

<a id="page-F05"></a>

## F05 我的勋章墙

儿童端 · REQ-F05

### 整合目标

勋章类别真实筛选，已获/未获以文字与图标区分；点击携带badgeId到F06。数量来自解锁事件，不显示无依据排名。

### 服务依赖

API-49

PX-F05-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![F05 原包参考截图](prd_assets/F05.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\F05.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-F05-01 | F05-M01 已获数量 | 进入页面 | 显示已获得的真实数量；目标 F05 | 不展示无数据支撑的超过86%排名 |
| CH-F05-02 | F05-M02 分类标签 | 点击表达/坚持/进步/特别 | 过滤勋章网格；目标 F05 | 保留筛选并避免布局跳动 |
| CH-F05-03 | F05-M03 勋章网格 | 点击已获勋章 | 进入对应勋章详情；目标 F06 | 已获与未获须文字和图标双重区分 |
| CH-F05-04 | F05-M04 未获得勋章（补充） | 点击锁定勋章 | 查看条件与当前进度；目标 F05-S1 | 鼓励参与，不用羞辱或损失文案 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：分类只改变高亮，所有勋章点击都到同一个F06固定详情。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| F05-S1 | 还差一点点，就能点亮它 | 未获得的勋章也可以查看条件。；表达小达人；进度：36 / 50（示例）；连续使用：5 / 7天（示例）；只比较自己的进步 | 去表达一次 → C01 | 返回勋章墙 |
| F05-S2 | 这个分类还没有勋章 | 以后每次进步都会被记录。；可以查看全部勋章；不显示负面排名 | 查看全部 → F05 | 返回 |

<a id="page-F06"></a>

## F06 勋章详情

儿童端 · REQ-F06

### 整合目标

按badgeId展示全部条件、真实进度、获得日期；首次解锁只庆祝一次不重复奖励。50次/7天仅原型示例，实际规则需版本化批准。

### 服务依赖

API-49

PX-F06-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![F06 原包参考截图](prd_assets/F06.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\F06.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-F06-01 | F06-M01 勋章展示 | 首次解锁时进入 | 金色光环一次性播放；目标 F06 | 再次查看不重复发奖励 |
| CH-F06-02 | F06-M02 达成进度 | 任务记录变动 | 按真实计数更新50/50；目标 F06 | 多个条件需全部满足才能解锁 |
| CH-F06-03 | F06-M03 获得状态与时间 | 解锁成功 | 展示账号时区下的获得日期；目标 F06 | 2026-11-20为原图示例 |
| CH-F06-04 | F06-M04 获取条件 | 查看条件 | 逐项查看完成情况与可去完成入口；目标 F06-S1 | 50次与7天均需真实任务记录 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：只展示表达小达人及固定50/50与时间，尚无按badgeId切换数据。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| F06-S1 | 获取条件详情 | 全部条件满足后解锁。；表达任务：50 / 50；连续使用：7 / 7天；多样内容：生活 / 学习 / 社交；以上为原图演示数据 | 查看已获勋章 → F05 | 返回 |
| F06-S2 | 新勋章已点亮 · 示例 | 只有真实解锁事件才出现庆祝。；表达小达人；首次解锁显示一次；不会要求公开分享儿童信息 | 收下勋章 → F05 | 稍后查看 |

<a id="page-G01"></a>

## G01 个人声线建档入口

儿童端 · REQ-G01

### 整合目标

明确个人播报声线与ASR档案差异；声音本人及监护人独立合成同意，拒绝仍用预设。复用B音频逐样本验合成用途，拒复用可另采。

### 服务依赖

API-07、API-08、API-29、API-74、API-95

PX-G01-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![G01 原包参考截图](prd_assets/G01.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\G01.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-G01-01 | G01-M01 个人声线介绍 | 进入页面 | 说明声线和识别档案用途差异；目标 G01 | 个人声线不等同于个人ASR模型 |
| CH-G01-02 | G01-M02 采集分析建模列表 | 点击说明 | 查看采集范围与删除方式；目标 G01-S1 | 声线训练需独立监护人同意 |
| CH-G01-03 | G01-M03 开始录制 | 确认声线授权后点击 | 进入声线采集；目标 G02 | 不得从通用录音授权推定声线授权 |
| CH-G01-04 | G01-M04 与语音档案复用（补充） | 已有B流程采集数据 | 经同意后复用合格样本；目标 G01-S2 | 拒绝复用可重新采集，不重复强制建档 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：独立入口已接入；开始录制打开授权说明状态，不建立真实声线任务。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| G01-S1 | 个人声线授权 | 声线训练和日常语音识别分别授权。；用途：为该儿童生成专属播报声线；未经授权不用于其他人的合成；提供停止使用、撤回与删除入口；保留期限及实现方案上线前确定 | 监护人同意（演示） → G02 | 使用预设声音 |
| G01-S2 | 复用已有合格录音？ | 仅复用在当前授权范围内的样本。；减少重复采集；不适用样本仍需补录；拒绝复用也能重新采集 | 同意复用（演示） → G02 | 重新采集 |

<a id="page-G02"></a>

## G02 个人声线采集

儿童端 · REQ-G02

### 整合目标

声线计划按版本与真实合格进度推进；10条只是示例。示范与采集互斥，未达门槛不得生成；中断立即停录，未确认不上传。

### 服务依赖

API-17、API-29、API-30

PX-G02-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![G02 原包参考截图](prd_assets/G02.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\G02.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-G02-01 | G02-M01 题号与采集进度 | 合格样本保存 | 题号递增，本流程示例10条；目标 G02 | 10条不是声线算法最低要求的保证 |
| CH-G02-02 | G02-M02 词语示范 | 点击扬声器 | 播放词语后允许录音；目标 G02 | 音频示范不能混入采集音轨 |
| CH-G02-03 | G02-M03 按住录音 | 按住再松开 | 录音并检测质量；目标 G02-S1 | 系统中断立即停录并提示 |
| CH-G02-04 | G02-M04 底部词条进度 | 点击词条 | 查看合格/待录并重录；目标 G03 | 未达样本要求不得进入声线生成 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：示例词与进度固定，未采集个人音频；输入样本不能用于真实合成。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| G02-S1 | 正在采集个人声音 | 妈妈 · 第2/10条（示意）；00:03；自然说话，不必模仿其他声线；松开后检查录音质量 | 结束并检查 → G03 | 取消录音 |
| G02-S2 | 录音质量需要改善 | 没有把这条加入合格样本。；环境噪声偏高；请靠近麦克风，自然说话 | 重新录音 → G02 | 稍后再试 |

<a id="page-G03"></a>

## G03 语音评估与预览

儿童端 · REQ-G03

### 整合目标

质量结果和原音预览明确区分生成声线试听；重录保留其他样本。保存产生异步声线任务，未ready显示处理中并可先用预设，不固定86%。

### 服务依赖

API-18、API-30、API-31、API-32、API-33、API-95、API-97

PX-G03-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![G03 原包参考截图](prd_assets/G03.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\G03.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-G03-01 | G03-M01 清晰度与质量 | 质量分析返回 | 展示录音质量及可改进项；目标 G03 | 86%不是疾病风险或诊断指标 |
| CH-G03-02 | G03-M02 个人声音试听 | 点击播放 | 播放本次录音预览，可暂停；目标 G03-S1 | 明确这是原始录音还是生成声线 |
| CH-G03-03 | G03-M03 重新录制 | 点击重新录制 | 返回G02，保留已确认样本；目标 G02 | 替换样本前确认 |
| CH-G03-04 | G03-M04 保存并继续 | 确认保存 | 声线就绪后进入选择；未就绪显示处理中；目标 G04 | 模型未完成不能展示可用专属声线 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：86%清晰度与预览为固定样例，保存并继续只跳转选声页。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| G03-S1 | 试听本次录音 | 当前试听为采集样本，不冒充已生成声线。；00:00 / 00:05（示例）；播放时暂停采集；个人声线需单独训练完成 | 确认并继续 → G04 | 重新录制 |
| G03-S2 | 专属声线仍在准备中 | 尚未完成生成与安全验证。；可先选择预设声音；完成后由监护人启用；不会用动画假装训练完成 | 先用标准播报 → G04 | 稍后查看 |

<a id="page-G04"></a>

## G04 选择使用的声音

儿童端 · REQ-G04

### 整合目标

预设与ready且已授权个人声线单选；行内试听不触发选择；候选取消恢复已用声线。确定保存voiceId/version；外接设备可稍后，不强制G05。

### 服务依赖

API-24、API-36、API-37、API-95

PX-G04-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![G04 原包参考截图](prd_assets/G04.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\G04.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-G04-01 | G04-M01 我的专属声音 | 点击选择 | 选中描边与对勾，单选；目标 G04 | 声线未生成时禁用并说明进度 |
| CH-G04-02 | G04-M02 预设声音列表 | 点击阳光/温柔/活力/标准 | 切换选中声线；目标 G04-S1 | 不因选择预设而删除个人声线 |
| CH-G04-03 | G04-M03 各声线试听 | 点击各行播放 | 试听统一示例文本，互斥播放；目标 G04 | 试听失败不影响其他声线 |
| CH-G04-04 | G04-M04 确定使用 | 点击确定 | 保存默认声线，再选择连接设备或稍后；目标 G05 | 无需设备也能使用手机播放 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：选择声线、确认存储可操作；个人声线没有ready校验且试听点击可能同时选中；取消不独立回滚候选。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| G04-S1 | 试听预设声音 | 同一句示例文本用于公平比较。；示例：你好，我是声伴。；当前：阳光男孩；一次只播放一个声线 | 选择这个声音 → G04 | 停止试听 |
| G04-S2 | 专属声线暂不可用 | 尚未生成或已被监护人停用。；可以继续使用预设声音；不影响文字表达与训练 | 使用标准播报 → G04 | 返回选择 |

<a id="page-G05"></a>

## G05 搜索与连接设备

儿童端 · REQ-G05

### 整合目标

仅统一声伴设备单栏，显示名称、尾号、信号与能力，不按形态分组。同名需物理配对；真实扫描可停止/超时；握手和能力读取成功才到G06。

### 服务依赖

API-75

PX-G05-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![G05 原包参考截图](prd_assets/G05.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\G05.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-G05-01 | G05-M01 统一设备搜索 | 点击开始搜索 | 扫描附近声伴设备，不再按领夹/颈环/吊坠形态分类；目标 G05-S1 | Android附近设备与iOS蓝牙权限分别适配 |
| CH-G05-02 | G05-M02 单栏声伴设备列表 | 点声伴领夹V2等 | 只保留一个声伴设备列表；按名称、标识尾号与信号区分设备，不展示形态分组；目标 G05-S2 | 同名设备仍须标识尾号与物理确认，不能误连 |
| CH-G05-03 | G05-M03 搜索状态按钮 | 扫描中/重新搜索 | 扫描有超时和停止入口；目标 G05 | 未发现设备提示电量、距离与蓝牙 |
| CH-G05-04 | G05-M04 连接成功路由（补充） | 设备握手及能力读取成功 | 进入设备管理；目标 G06 | 原图步骤标题和六屏对应有偏差，以实际界面为准 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：单栏声伴设备已实现；搜索只提示，无真实蓝牙或多设备发现。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| G05-S1 | 未发现附近设备 | 保持设备有电，并靠近手机。；检查系统蓝牙是否打开；Android检查附近设备权限；iOS检查蓝牙访问授权；扫描可停止，不无限加载 | 重新搜索 → G05 | 暂不连接 |
| G05-S2 | 确认要连接的设备 | 请在对应硬件上确认配对。；声伴设备；设备标识尾号：A2F8；收到物理配对确认后才显示已连接 | 模拟配对成功 → G06 | 取消配对 |

<a id="page-G06"></a>

## G06 设备管理

儿童端 · REQ-G06

### 整合目标

真实电量/信号/连接状态；音量节流并等待ACK，开关失败回滚。断连禁控且不自动外放；OTA验证型号、签名、电量、恢复路径；监护人解绑不删除档案。

### 服务依赖

API-25、API-76、API-77、API-78

PX-G06-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![G06 原包参考截图](prd_assets/G06.jpg)

> 原包视觉参考 声伴儿童端PRD_v3_完整包\声伴儿童端PRD_v3_20261129\页面\G06.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面条目与原设计交互

| 唯一需求号 | 原编号及名称 | 触发 | 设计结果 | 边界 |
| --- | --- | --- | --- | --- |
| CH-G06-01 | G06-M01 连接电量信号 | 连接状态更新 | 显示真实设备名、电量和信号；目标 G06-S1 | 信号强弱按硬件值，不写死强 |
| CH-G06-02 | G06-M02 音量滑杆 | 拖动音量 | 跟随手势更新UI，节流同步设备；目标 G06 | 音量提升前保护儿童听力，范围由硬件协议定义 |
| CH-G06-03 | G06-M03 降噪与低延迟开关 | 点击开关 | 等待设备ACK后稳定新状态；目标 G06 | 失败回滚并解释，不能只改变开关颜色 |
| CH-G06-04 | G06-M04 固件更新与设备信息 | 点击入口 | 检查版本、电量并说明升级过程；目标 G06-S2 | 升级中禁止解绑/断电，失败提供恢复指导 |
| CH-G06-05 | G06-M05 解绑设备 | 点击解绑 | 监护人确认后断开并清除绑定；目标 G06-S3 | 解绑不默认删除语音档案 |

### 来源现状与状态参考

来源 S1 需求索引及儿童端PRD对应页面。原型缺口：已连接、电量86%是样例；开关只本地变化，滑杆无设备指令，固件/解绑为通用确认状态。

#### 补充状态设计

下表保留来源状态名称和示例文案供设计对照。凡“模拟、示例、固定数值、仅提示”的内容不得作为生产回执；目标状态转换以第05章与本页整合目标为准。

| 状态号 | 标题 | 文案及字段 | 主操作及目标 | 次操作 |
| --- | --- | --- | --- | --- |
| G06-S1 | 设备已断开 | 已停止向该设备发送语音。；上次连接：声伴设备；保留音量和偏好设置；不自动切到手机外放 | 重新连接 → G05 | 保持断开 |
| G06-S2 | 固件更新准备 | 本次仅为交互方案，不执行真实升级。；当前版本：v1.2.0（原图）；检查电量与升级包签名；升级中保持连接，不允许解绑；失败时提供恢复指导 | 查看升级进度（演示） → G06 | 暂不更新 |
| G06-S3 | 确认解绑设备？ | 此操作不会自动删除儿童语音档案。；停止向当前设备传输；清除本账号与此硬件的绑定；需要重新配对才能再次使用 | 监护人确认解绑（演示） → G05 | 取消 |

<a id="page-H01"></a>

## H01 家长首页

家长端 · REQ-H01

### 整合目标

五底栏直达；当前儿童和周期贯穿指标/任务/反馈。首页数来自overview，同步失败显示更新时间与stale；训练时长跳H08沿用来源但须标“查看表达记录”，不能暗示记录秒数等于训练时长。

### 服务依赖

API-12、API-42

PX-H01-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![H01 原包参考截图](prd_assets/H01.jpg)

> 原包视觉参考 声伴家长端PRD与交互演示_20261129\家长端PRD_20261129\图\H01.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目标及入口

让监护人了解当前孩子的训练情况，并快速进入训练、分析和管理。 入口：进入家长端默认到达；底部“首页”返回。左上标识和头像打开孩子选择弹层。

### 交互结构

问候与当前孩子、训练完成率、发音清晰度、表达能力、训练时长、今日训练任务、专业反馈、孩子管理。

### 操作链路

头像 → 选择孩子 → 更新当前儿童；完成率“查看趋势” → H04；三个指标分别 → H03 / H04 / H08；今日训练 → H05；专业反馈 → H06；管理 → H02。

### 来源现状与状态参考

来源 S2 需求结构.json。原文中的本机保存、示例值、固定动画延迟属于原型现状；冲突字段按INT表处理。

| 来源字段 | 原文 |
| --- | --- |
| rules | 当前儿童 ID 是训练、授权、表达记录的筛选上下文。选择孩子后不新建档案；再次进入保留本机选择。完成率与发音评分必须分别展示，不能当作临床诊断。 |
| states | 默认、选择孩子弹层、已切换提示。完成率环形图进入时播放 650ms 揭示动画；页面进入 280ms。 |
| accept | 点击五个底部图标分别到首页、训练、报告、消息、我的；选择小晴后名字及完成率切换，计划和记录使用对应儿童。 |
| gap | 当前首页 78%、68、128 分钟为固定示例，未随孩子重新计算。生产版必须按 childId 与统计周期查询；空数据展示“暂无数据”，不得用默认示例冒充结果。 |

<a id="page-H02"></a>

## H02 孩子管理

家长端 · REQ-H02

### 整合目标

新建获得空计划、空授权；选中不等于新建。按INT统一字段，归档与删除申请分离；归档当前儿童切剩余或无儿童空态。监护验证前不能访问真实档案。

### 服务依赖

API-03、API-04、API-05、API-06、API-74

PX-H02-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![H02 原包参考截图](prd_assets/H02.jpg)

> 原包视觉参考 声伴家长端PRD与交互演示_20261129\家长端PRD_20261129\图\H02.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目标及入口

维护儿童档案和当前使用对象，避免多个孩子的数据混淆。 入口：H01 孩子管理；HME 孩子管理。

### 交互结构

孩子卡片、当前选中样式、选择、编辑档案、归档关联、添加孩子。

### 操作链路

添加 → 输入昵称/年龄/虚拟头像 → 保存 → 当前对象切换为新孩子；编辑 → 修改 → 保存；归档 → 确认 → 移出本机列表。

### 来源现状与状态参考

来源 S2 需求结构.json。原文中的本机保存、示例值、固定动画延迟属于原型现状；冲突字段按INT表处理。

| 来源字段 | 原文 |
| --- | --- |
| rules | 昵称必填且最多 20 字符；年龄 1–17 岁。已有孩子可从相册上传 PNG/JPEG/WebP，最大 800KB。新建孩子获得空计划和空授权，不继承其他孩子权限。至少保留一个本机档案。 |
| states | 列表选中、添加/编辑弹层、上传格式错误、归档确认、保存中、保存成功。取消不提交表单；选择孩子不需要保存表单。 |
| accept | 新增孩子后计划为空、授权为空；不能归档唯一档案；不支持的图片类型或超限图片不写入。归档当前孩子后切换到剩余孩子。 |
| gap | 归档只解除本机列表关联，原计划/授权记录保留，不等于删除儿童数据。监护关系验证、去空白昵称校验、照片裁剪、删除数据申请及摄像头入口尚未实现，属于生产版补齐项。 |

<a id="page-H03"></a>

## H03 音节分析报告

家长端 · REQ-H03

### 整合目标

音节/错误/示例三个标签有独立真实内容，含zh/ch/sh、z/c/s、n/l、b/p/m及替换/遗漏/添加。图表类型按设计审核，指标附样本n/置信度/版本；原音缺失明确合成试听。

### 服务依赖

API-13

PX-H03-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![H03 原包参考截图](prd_assets/H03.jpg)

> 原包视觉参考 声伴家长端PRD与交互演示_20261129\家长端PRD_20261129\图\H03.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目标及入口

向家长解释易混淆发音与练习方向，不将示例识别率表述为诊断结论。 入口：H01 发音清晰度；原型页面选择器。

### 交互结构

音节分析、错误类型、典型示例三个标签；能力图；易混淆音节列表；去训练计划。

### 操作链路

标签切换 → 对应内容；音节识别率按钮 → 分析说明弹层 → H05；典型示例试听 → 系统合成音 → 停止/结束。图表数据点 → 指标详情弹层。

### 来源现状与状态参考

来源 S2 需求结构.json。原文中的本机保存、示例值、固定动画延迟属于原型现状；冲突字段按INT表处理。

| 来源字段 | 原文 |
| --- | --- |
| rules | 音节组包含 zh/ch/sh、z/c/s、n/l、b/p/m。替换、遗漏、添加分别呈现。试听明确标记为合成音，不冒充原始样本；练习频次由家长结合专业建议设置。 |
| states | 标签高亮切换 280ms；图表线条绘制 750ms；数据点悬停半径 4→7，150ms；详情弹层 280ms。 |
| accept | 各标签内容可区分；点击识别率后可进入训练计划；试听可停止；进入另一页面停止媒体。 |
| gap | 当前能力图为通用折线示意，不是原稿雷达图；错误统计和识别率为固定样例。后续需接入样本量、置信度、算法版本和报告周期，缺少音频时不得标“原音试听”。 |

<a id="page-H04"></a>

## H04 能力成长趋势

家长端 · REQ-H04

### 整合目标

近7天/30天/3个月/自定义使用真实查询；日期错误保留输入。本期和上一等长周期对比；基期0不算增长率。刷新须请求成功更新，不能只播放动画。

### 服务依赖

API-14

PX-H04-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![H04 原包参考截图](prd_assets/H04.jpg)

> 原包视觉参考 声伴家长端PRD与交互演示_20261129\家长端PRD_20261129\图\H04.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目标及入口

查看一段时间内的能力变化并理解指标口径。 入口：H01 查看趋势/表达能力；原型页面选择器。

### 交互结构

近7天、近30天、近3个月、自定义；趋势图；本期与上一等长周期对比；刷新快照。

### 操作链路

切换周期 → 高亮并重绘；自定义 → 起止日期 → 校验 → 显示范围提示；点击数据点 → 分数/样本说明；刷新 → 加载 → 本机快照提示。

### 来源现状与状态参考

来源 S2 需求结构.json。原文中的本机保存、示例值、固定动画延迟属于原型现状；冲突字段按INT表处理。

| 来源字段 | 原文 |
| --- | --- |
| rules | 开始与结束日期必填；结束不可早于开始。刷新仅为本机快照，不发线上请求。生产计算采用同一儿童、同一指标、连续等长周期；无基期时不计算增长率。 |
| states | 默认周期、自定义日期、日期错误、数据点详情、刷新中、刷新完成。刷新按钮 600ms 禁用；加载图标每 700ms 旋转一周。 |
| accept | 非法日期阻止提交；每个数据点可点开；刷新结束恢复按钮。点击趋势不得进入与指标无关的设置页。 |
| gap | 当前周期切换仅改变示例展示，自定义日期未筛选真实序列，横轴仍为示例“周”。上线需按天/周/月返回真实数据，并明确“百分比变化”与“百分点变化”。 |

<a id="page-H05"></a>

## H05 训练计划

家长端 · REQ-H05

### 整合目标

与T08/K03共用计划版本服务；任务1至40字、1至7天、1至60分钟并指定周几。改动均转草稿，空任务不能发布；确认预览后才发布，撤回仅未来实例。AI推荐无服务时不冒充生成。

### 服务依赖

API-38、API-39、API-40、API-41

PX-H05-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![H05 原包参考截图](prd_assets/H05.jpg)

> 原包视觉参考 声伴家长端PRD与交互演示_20261129\家长端PRD_20261129\图\H05.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目标及入口

让家长调整合理训练量，确认后发布指定孩子的计划。 入口：底部训练、H01 今日训练、H03 练习建议。

### 交互结构

AI推荐/自定义标签、儿童与版本状态、任务列表、添加任务、周预计分钟数、发布、撤回。

### 操作链路

任务右侧箭头 → 编辑名称/天数/分钟 → 保存草稿；添加同流程；发布 → 预览对象与内容 → 确认 → 版本+1/本机已发布/新增消息；撤回 → 二次确认 → 已撤回。

### 来源现状与状态参考

来源 S2 需求结构.json。原文中的本机保存、示例值、固定动画延迟属于原型现状；冲突字段按INT表处理。

| 来源字段 | 原文 |
| --- | --- |
| rules | 名称必填、最多 40 字符；每周 1–7 天、每天 1–60 分钟。周总量＝Σ天数×分钟。编辑后状态回到草稿、来源改为自定义；空计划不能发布。展示“词语拓展训练”清晰原生文字。 |
| states | 草稿、本机已发布、已撤回；编辑弹层、发布确认、提交禁用、错误保留输入。保存默认等待 560ms 是交互反馈，不是训练执行时间。 |
| accept | 更改第一项任务后周总量更新，刷新仍在；取消不写入；空任务列表发布被阻止；确认发布才加版本；撤回不删除完成记录。 |
| gap | AI推荐标签不调用推荐服务，也不重新生成任务；发布不发送真实消息至儿童账户。服务器版本冲突、任务删除确认、实际撤回边界和过量训练提醒须在联调实现。 |

<a id="page-H06"></a>

## H06 成长报告

家长端 · REQ-H06

### 整合目标

本周/上周查询各自报告版本；专业结论只读、家庭观察独立。JSON为结构化导出，PDF由签发快照生成，未签发须标草稿。无报告不显示上周标签下的本周示例。

### 服务依赖

API-60、API-63、API-64、API-72、API-73、API-96

PX-H06-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![H06 原包参考截图](prd_assets/H06.jpg)

> 原包视觉参考 声伴家长端PRD与交互演示_20261129\家长端PRD_20261129\图\H06.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目标及入口

整合周期表现、待加强项与家庭观察，支持与康复师沟通。 入口：底部报告；H01 专业反馈；消息中的报告入口。

### 交互结构

本周/上周标签、综合表现、亮点、待加强、专业反馈、家庭记录、导出报告数据。

### 操作链路

选择周期 → 切换标签；新增家庭记录 → 内容/日期 → 保存 → 当前儿童报告内展示；导出 → 下载当前报告 JSON。返回按钮回到来源页面。

### 来源现状与状态参考

来源 S2 需求结构.json。原文中的本机保存、示例值、固定动画延迟属于原型现状；冲突字段按INT表处理。

| 来源字段 | 原文 |
| --- | --- |
| rules | 家庭记录内容去首尾空白后必须非空；记录日期必填并绑定 childId。保留专业建议与家庭记录的身份区别；家长不能把自己的观察写成康复师签发结论。 |
| states | 默认、周期选中、家庭记录空/非空、编辑弹层、校验错误、导出。标题右侧不再显示体验设置齿轮；不提供动效调试入口。 |
| accept | 家庭记录保存后在相同孩子可见、切换孩子不串记录；空内容不能保存；导出文件为可读取 JSON；返回与底部导航可用。 |
| gap | 上周标签当前未切换真实报告，主卡仍显示本周示例；专业报告对象目前为全局样例，不是每孩子独立版本。PDF报告下载、按周期导出、签发身份与报告锁定均未接入。 |

<a id="page-H07"></a>

## H07 语音档案管理

家长端 · REQ-H07

### 整合目标

仅识别适配档案，补采最长60秒、真实权限及试听；用途确认才提交job，查看排队/处理/失败。停用不删样本，样本删除另确认；每儿童独立profile。

### 服务依赖

API-17、API-18、API-19、API-32、API-33、API-34、API-35、API-74、API-97

PX-H07-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![H07 原包参考截图](prd_assets/H07.jpg)

> 原包视觉参考 声伴家长端PRD与交互演示_20261129\家长端PRD_20261129\图\H07.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目标及入口

查看儿童识别适配档案，补充语音并管理使用状态。 入口：HME 语音档案；家长端页面选择器。儿童端的语音档案与声线建档为不同入口，不在本 PRD 混用。

### 交互结构

模型版本/启用状态、采集条数、适配轮次、示例准确率、更新时间、补充采集、更新适配、停用/恢复。

### 操作链路

补充采集 → 权限申请 → 录音 → 手动停止或60秒停止 → 试听/重录；更新适配 → 确认用途 → 保存待处理请求；停用/恢复 → 确认 → 更改本机状态。

### 来源现状与状态参考

来源 S2 需求结构.json。原文中的本机保存、示例值、固定动画延迟属于原型现状；冲突字段按INT表处理。

| 来源字段 | 原文 |
| --- | --- |
| rules | 不授予麦克风权限则不得生成录音；录音在当前会话中，不自动上传或跨刷新保留。停止录音释放音轨；离开页面停止媒体。更新适配仅产生待连接服务请求，不能计时伪造训练完成。 |
| states | 启用/停用、录音待开始/权限失败/录音中/可试听、用途未确认/请求已保存。录音脉冲每1秒；按钮有按压反馈。 |
| accept | 权限拒绝不生成假音频；用途未勾选不提交；停用不删除样本。真实设备录音音质与识别效果需另行联调，不以界面演示通过代替。 |
| gap | 档案指标与版本为共享示例对象；请求已保存主要通过提示反馈，尚无完整请求列表。儿童隔离、服务排队/失败重试、授权凭证、样本删除和上传进度需开发。 |

<a id="page-H08"></a>

## H08 表达记录

家长端 · REQ-H08

### 整合目标

当前儿童按类别分页；修正只改确认文本与分类，原文不可变。导出默认全部类别且预览范围；删除确认、空态和错误明确；无原音不伪装原音试听。

### 服务依赖

API-20、API-23、API-27、API-28、API-72、API-73

PX-H08-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![H08 原包参考截图](prd_assets/H08.jpg)

> 原包视觉参考 声伴家长端PRD与交互演示_20261129\家长端PRD_20261129\图\H08.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目标及入口

查看并修正儿童表达记录，按场景分类整理。 入口：H01 训练时长；HME 表达记录。

### 交互结构

全部/日常表达/训练表达/自定义；记录文本、日期、秒数、试听、详情；导出当前儿童记录。

### 操作链路

分类 → 当前孩子列表过滤；试听 → 合成音 → 停止；更多 → 原识别/确认文本/分类 → 保存；删除 → 二次确认；导出 → 当前孩子全部记录 JSON。

### 来源现状与状态参考

来源 S2 需求结构.json。原文中的本机保存、示例值、固定动画延迟属于原型现状；冲突字段按INT表处理。

| 来源字段 | 原文 |
| --- | --- |
| rules | 保留原识别 raw 与人工确认 text，不覆盖原始字段。确认文本必填。导出作用于当前儿童全部记录，不只当前分类；删除后从本机列表移除，建议先导出。 |
| states | 分类选中、列表无匹配、试听中/停止、编辑、删除确认、保存。原型空列表只显示导出按钮，生产版需提供清晰空态说明。 |
| accept | 改分类后对应筛选结果更新；删除取消不影响列表，确认后移除；切换儿童不见上一儿童记录；原识别保持原值。 |
| gap | 没有原始音频，当前为系统语音合成。服务端分页、搜索、媒体鉴权、时长真实性、空白文本校验、跨设备同步及删除审计需接入。 |

<a id="page-H09"></a>

## H09 家庭与授权

家长端 · REQ-H09

### 整合目标

每对象行内修改范围/用途/到期日，保存不自动启用；空范围拒绝并指引撤销。原音和模型改进默认关闭，邀请有真实身份和有效期；到期和撤回后服务端拒绝。

### 服务依赖

API-07、API-08、API-09、API-10、API-11

PX-H09-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![H09 原包参考截图](prd_assets/H09.jpg)

> 原包视觉参考 声伴家长端PRD与交互演示_20261129\家长端PRD_20261129\图\H09.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目标及入口

由监护人分别管理每个协同对象可访问的数据及有效期。 入口：HME 家庭与授权；页面选择器。

### 交互结构

家庭成员、邀请；康复师/学校教师/机构行；各自行内“授权范围 · 修改”；到期日；独立开关。

### 操作链路

对象行修改 → 选择范围/到期日/可选用途 → 保存；开关 → 确认当前对象、范围和日期 → 启用或撤销；邀请 → 称呼/角色/有效期 → 本机待接受。

### 来源现状与状态参考

来源 S2 需求结构.json。原文中的本机保存、示例值、固定动画延迟属于原型现状；冲突字段按INT表处理。

| 来源字段 | 原文 |
| --- | --- |
| rules | 范围包含评估报告、训练计划、训练进度、原始音频，至少选一项；否则提示返回关闭授权。原始音频、模型改进默认不选；模型改进为独立用途，不是底部统一授权。保存范围不自动启用对象。 |
| states | 未授权、已授权、范围编辑、空范围错误、启用/撤销确认、邀请待接受。开关圆点位移22px、280ms，在确认保存后才变化。 |
| accept | 改康复师范围不能改变教师；每个对象后均有修改按钮；无底部统一模型授权按钮；撤销取消保持原状态，确认才关闭。 |
| gap | 当前授权仅存在浏览器，没有服务端强制访问控制或到期自动失效。家庭邀请未真实发送，选择角色/有效期尚未完整持久化。生产授权以服务端凭证、范围及有效期共同判定。 |

<a id="page-HMSG"></a>

## HMSG 消息

家长端 · REQ-HMSG

### 整合目标

消息独立已读字段，全部已读不删除。路由由eventType+childId+resourceId+version决定；目标已撤回显示历史只读，目标失权则无权限，不按列表序号跳转。

### 服务依赖

API-71、API-96

PX-HMSG-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![HMSG 原包参考截图](prd_assets/HMSG.jpg)

> 原包视觉参考 声伴家长端PRD与交互演示_20261129\家长端PRD_20261129\图\HMSG.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目标及入口

集中展示计划与报告变化，减少遗漏。 入口：底部消息。

### 交互结构

消息文本、已读/未读、查看、全部标为已读。

### 操作链路

查看 → 标已读 → 进入报告或计划；全部已读 → 更新本机消息状态 → 提示。发布计划会插入一条本机消息。

### 来源现状与状态参考

来源 S2 需求结构.json。原文中的本机保存、示例值、固定动画延迟属于原型现状；冲突字段按INT表处理。

| 来源字段 | 原文 |
| --- | --- |
| rules | 已读状态本机保存；消息操作不代表推送送达。导航目标必须在生产版使用明确的事件类型和资源 ID，而不是显示顺序。 |
| states | 未读、已读、全部已读；目标页面进入动画 280ms。无消息需有空态，原型仅保留全部已读按钮。 |
| accept | 已读标记刷新后保留；全部已读不删除消息；正式实现中点击计划消息必须打开对应儿童及版本。 |
| gap | 当前点击第0条固定去 H06、其他条去 H05；新计划消息插入首位时可能误跳报告。这是已识别的待修复项，不计为计划消息准确路由已验收。推送和消息隔离待接入。 |

<a id="page-HME"></a>

## HME 我的

家长端 · REQ-HME

### 整合目标

四入口H02/H07/H08/H09直达，返回真实来源；变更日志来自服务端授权审计投影。账号、隐私、删除申请作为必要业务补齐，不加入体验设置。

### 服务依赖

API-01、API-02、API-74、API-94

PX-HME-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![HME 原包参考截图](prd_assets/HME.jpg)

> 原包视觉参考 声伴家长端PRD与交互演示_20261129\家长端PRD_20261129\图\HME.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目标及入口

集中提供孩子、档案、记录和授权的管理入口。 入口：底部我的。

### 交互结构

当前孩子家庭信息、孩子管理、语音档案、表达记录、家庭与授权、本机变更记录。

### 操作链路

孩子管理 → H02；语音档案 → H07；表达记录 → H08；家庭与授权 → H09；变更记录 → 最近20条日志弹层。

### 来源现状与状态参考

来源 S2 需求结构.json。原文中的本机保存、示例值、固定动画延迟属于原型现状；冲突字段按INT表处理。

| 来源字段 | 原文 |
| --- | --- |
| rules | 本机日志按时间倒序，最多保存100条，弹层显示最近20条。账号登出、监护身份认证不在当前原型中；外层编辑工具不属于 App 内“我的”。 |
| states | 默认、变更日志空/非空；弹层进入280ms，Esc或关闭返回。 |
| accept | 四个管理入口均可直达；日志为空有说明；子页面返回至来源；不出现“体验设置”调试菜单。 |
| gap | 本机变更日志不是不可篡改审计；生产版需独立账号、角色校验、隐私设置和服务端操作日志。家长语音档案入口不等于儿童端声线采集功能。 |

<a id="page-T01"></a>

## T01 工作台

康复师端 · REQ-T01

### 整合目标

四指标分别T02/T03/T07/T06；非已完成且非已取消评估才待办。统计按授权集合和周期，切换儿童重新查；通知是事件而非本地字符串。

### 服务依赖

API-12、API-14、API-71

PX-T01-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![T01 原包参考截图](prd_assets/T01.jpg)

> 原包视觉参考 声伴康复师端PRD_完整交付_20261129\康复师端PRD_20261129\页面\T01.png<br>截图数值与状态可能为演示 不构成生产结果

### 目的与入口

帮助康复师识别当天待办，快速进入儿童档案、评估、标注和训练计划。 入口：康复师端入口或左侧工作台；默认显示当前选中儿童。

### 操作链路

查看待办数量 → 点击指标或事项 → 进入对应业务页 → 返回工作台

### 模块映射

“原型行为”列记录来源，不表示目标已实现；新增服务和修复以本页整合目标为准。

| 需求号 | 原编号及模块 | 原型行为 | 来源状态 |
| --- | --- | --- | --- |
| TH-T01-01 | T01-F01 任务概览 | 授权儿童→T02；评估任务→T03；训练完成率→T07；待复核标注→T06。儿童数和评估数读取本机数据，完成率86%为展示样例。 | 已实现本机导航 |
| TH-T01-02 | T01-F02 能力趋势 | 三条曲线展示发音清晰度、词语表达、句子表达；点位可点击并打开分值、周次和样本数弹层。曲线与样本数为示例。 | 已实现示例交互 |
| TH-T01-03 | T01-F03 待办入口 | 创建或继续评估→T03；标注审核→T06；训练计划→T08；家长事项→K05。K05为跨端协同依赖。 | 已实现 |
| TH-T01-04 | T01-F04 当前儿童与通知 | 顶部孩子按钮切换本机上下文；通知打开本机工作台提示和变更记录，不是在线推送。 | 已实现本机状态 |

### 来源现状与状态参考

来源 S3 需求源数据.json。

| 字段 | 类型 | 来源约束 |
| --- | --- | --- |
| 授权儿童数 | 非负整数 | 当前本机 children 数量，不表示服务端授权核验 |
| 评估任务数 | 非负整数 | 全部 evals 数量；首页待办另以非已完成统计 |
| 完成率 | 百分数 | 当前固定示例86%；正式口径为已完成任务数/计划任务数 |
| 趋势详情 | 指标、周次、分值 | 示例生成值，不作为诊断依据 |

### 来源状态

默认概览 → 指标跳转；图表点位 → 详情弹层 → 取消或完成返回。无数据、加载失败和权限不足需要正式服务提供独立状态。

### 已知缺口

正式版必须把已取消评估排除出待办；聚合指标应按康复师授权、周期和当前儿童取数，不能复用示例曲线。

- 四个指标分别进入正确页面，不打开统一说明页。
- 点位详情对应点击的指标名和周次。
- 切换儿童后顶部姓名同步；正式版所有统计必须按授权儿童重新请求。
- 系统减少动态开启时不影响点位点击。

<a id="page-T02"></a>

## T02 儿童档案管理

康复师端 · REQ-T02

### 整合目标

搜索姓名或编号并按授权过滤；无匹配清空右侧防错看。概览、能力、训练流水、语音档案内容区分；转交仅建K05事项，不改变归属或自动授权。

### 服务依赖

API-03、API-04、API-69

PX-T02-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![T02 原包参考截图](prd_assets/T02.jpg)

> 原包视觉参考 声伴康复师端PRD_完整交付_20261129\康复师端PRD_20261129\页面\T02.png<br>截图数值与状态可能为演示 不构成生产结果

### 目的与入口

检索已授权儿童，查看训练和语音档案，并把协作事项交给相关人员。 入口：T01授权儿童卡片、左侧儿童档案管理或顶部孩子选择。

### 操作链路

搜索姓名或编号 → 选择儿童 → 切换详情标签 → 查看样本或家庭协同

### 模块映射

“原型行为”列记录来源，不表示目标已实现；新增服务和修复以本页整合目标为准。

| 需求号 | 原编号及模块 | 原型行为 | 来源状态 |
| --- | --- | --- | --- |
| TH-T02-01 | T02-F01 儿童检索与选择 | 按姓名和编号做本机包含匹配；点击儿童更新当前 child。搜索无匹配时列表为空，右侧仍保留当前档案。 | 已实现本机筛选 |
| TH-T02-02 | T02-F02 概览和能力画像 | 显示姓名、年龄、编号、示例趋势、训练完成率。最近训练文案改为清晰原生文字。概览与能力画像目前共用同一布局。 | 已实现展示 |
| TH-T02-03 | T02-F03 训练记录 | 当前展示选中儿童的计划任务、天数和分钟数；它不是逐次训练完成流水。 | 已实现计划视图 |
| TH-T02-04 | T02-F04 语音档案和协同 | 语音档案显示个人模型版本，按钮→T05；家庭协同按钮→K05。个人模型目前为全局示例。 | 已实现跳转 |
| TH-T02-05 | T02-F05 转交当前儿童 | 填写负责人和原因后创建本机协同事项；不改变儿童归属、不自动授予访问权。 | 已实现事项创建 |

### 来源现状与状态参考

来源 S3 需求源数据.json。

| 字段 | 类型 | 来源约束 |
| --- | --- | --- |
| 搜索词 | 可空文本 | 匹配姓名或编号；不上传搜索词 |
| 儿童编号 | 只读标识 | 必须与当前上下文一致 |
| 新负责人姓名 | 必填文本 | 正式版改为有权限的人员ID选择器 |
| 转交原因 | 去空白后非空 | 未填在弹层内报错并保留输入 |
| 转交截止日 | 当前固定演示值 | 原型为2026-12-07；正式版必须可选择并校验 |

### 来源状态

列表默认 → 关键词过滤 → 选中态高亮 → 详情替换；转交弹层 → 校验 → 保存中 → 本机事项创建。取消关闭弹层不提交。

### 已知缺口

正式版需要授权服务、独立儿童模型和真实训练流水；无匹配应显示明确空状态而非保留易误读的右侧结果。

- 输入不存在的姓名后不能选择其他未匹配儿童。
- 切换儿童后训练记录使用该儿童的计划。
- “最近训练”文字清晰且无错字。
- 转交原因为空不能提交，取消不新增事项。
- 转交成功仅产生协作记录，不宣称权限已转移。

<a id="page-T03"></a>

## T03 评估任务列表

康复师端 · REQ-T03

### 整合目标

三评估类型必须绑定合法scaleVersion，不用同五题覆盖所有类型。创建原因必填，新任务空答案；取消必填原因且终态只读，完成任务打开确切reportId。

### 服务依赖

API-52、API-54

PX-T03-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![T03 原包参考截图](prd_assets/T03.jpg)

> 原包视觉参考 声伴康复师端PRD_完整交付_20261129\康复师端PRD_20261129\页面\T03.png<br>截图数值与状态可能为演示 不构成生产结果

### 目的与入口

创建并管理儿童评估任务，进入逐题评估或查看已完成报告。 入口：T01评估任务与待办、T02最近训练按钮、左侧评估任务列表。

### 操作链路

新建评估 → 选择类型并填原因 → 创建待开始任务 → 继续评估到T04 → 完成后查看T07

### 模块映射

“原型行为”列记录来源，不表示目标已实现；新增服务和修复以本页整合目标为准。

| 需求号 | 原编号及模块 | 原型行为 | 来源状态 |
| --- | --- | --- | --- |
| TH-T03-01 | T03-F01 任务与记录 | 评估任务展示任务表；评估记录只列已完成任务；记录包含儿童、类型、状态、创建时间和操作。 | 已实现本机列表 |
| TH-T03-02 | T03-F02 评估方案 | 构音能力方案可创建任务；表达与社交方案打开适用性说明，不包含真实标准量表。 | 已实现示例方案 |
| TH-T03-03 | T03-F03 新建评估 | 使用当前儿童，选择类型、填写原因；创建后状态待开始，题号重置为第一题。 | 已实现 |
| TH-T03-04 | T03-F04 继续与取消 | 继续设置进行中并进入T04；已完成打开T07；取消原因必填，保存已取消状态。 | 已实现但终态待加固 |

### 来源现状与状态参考

来源 S3 需求源数据.json。

| 字段 | 类型 | 来源约束 |
| --- | --- | --- |
| 评估类型 | 三选一 | 构音能力评估、表达与社交评估、阶段性复评 |
| 评估原因 | 必填文本 | 去空白后非空 |
| 创建日期 | 只读日期 | 浏览器本机日期；正式版服务端时间 |
| 取消原因 | 必填文本 | 保留原因与原记录，不物理删除 |
| 任务ID | 系统生成 | 正式版全局唯一并关联 childId、量表版本 |

### 来源状态

正式目标：待开始 → 进行中 → 已完成；待开始或进行中 → 已取消。暂停是可恢复的题目进度，不应误判为已完成。

### 已知缺口

当前已取消任务仍可点击继续；多类型共用五道构音示例题。正式开发必须按任务ID保存题号和答题记录，并实现终态约束。

- 原因为空时创建被阻止，儿童和类型不丢失。
- 成功创建只新增一条任务，列表可继续。
- 评估记录不展示未完成任务。
- 取消必须填写原因。
- 正式版已取消任务禁止继续，已完成任务只能查看报告或发起新复评。

<a id="page-T04"></a>

## T04 单项能力评估

康复师端 · REQ-T04

### 整合目标

题目/目标音/进度来自任务量表快照；原音录制最多60秒、可拒绝改文字。观察独立草稿，按任务+题ID评分；下一题需满足必答，暂停可刷新续评。

### 服务依赖

API-17、API-18、API-53、API-54、API-55、API-56

PX-T04-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![T04 原包参考截图](prd_assets/T04.jpg)

> 原包视觉参考 声伴康复师端PRD_完整交付_20261129\康复师端PRD_20261129\页面\T04.png<br>截图数值与状态可能为演示 不构成生产结果

### 目的与入口

展示评估刺激材料，允许示范、录音、人工评分及观察记录，并保存逐题进度。 入口：T03继续评估；正式版禁止无有效任务上下文直接进入。

### 操作链路

查看词语和目标音 → 试听示范或录音 → 选择0至3分 → 填写观察 → 保存下一题 → 完成进入T07

### 模块映射

“原型行为”列记录来源，不表示目标已实现；新增服务和修复以本页整合目标为准。

| 需求号 | 原编号及模块 | 原型行为 | 来源状态 |
| --- | --- | --- | --- |
| TH-T04-01 | T04-F01 刺激材料 | 五道示例题为汽车、苹果、小兔、妈妈、学校；展示拼音、目标音、题号和进度。图片为系统表情示意。 | 已实现示例题集 |
| TH-T04-02 | T04-F02 系统语音示范 | 点击调用浏览器中文语音合成；按钮变为停止，可中断。合成音不作为原始录音证据。 | 已实现浏览器能力 |
| TH-T04-03 | T04-F03 录音与试听 | 点击请求麦克风；录制时可停止，最长60秒自动停止；停止后生成会话内音频，可重录；拒绝权限仍可填写文字。 | 录音代码已实现；本轮测拒绝路径 |
| TH-T04-04 | T04-F04 人工评分 | 0无法发出、1明显偏差、2基本准确、3清晰。选分写本机状态；未评分点击下一题只提示，不前进。 | 已实现 |
| TH-T04-05 | T04-F05 保存和暂停 | 下一题保存观察并停止媒体；末题标记评估完成进入T07。暂停保存已评分题目观察，返回T03。 | 已实现本机会话流程 |

### 来源现状与状态参考

来源 S3 需求源数据.json。

| 字段 | 类型 | 来源约束 |
| --- | --- | --- |
| score | 必选整数0至3 | 人工评分；不得由示例ASR置信度替代 |
| observation | 可空文本 | 未选评分时暂停不会保存观察，正式版须独立草稿 |
| audio | 会话内Blob | 不上传；刷新后不可依赖；正式版需授权、加密和保留期 |
| 题号 | 1至5示例 | 正式版根据量表版本动态生成 |
| 评估上下文 | taskId及childId | 当前仅部分关联；正式版所有提交强校验 |

### 来源状态

待录音 → 请求权限 → 录音中 → 停止或60秒自动停止 → 可试听或重录；拒绝/无设备 → 文本评估。题目：未评分 → 已评分 → 保存下一题。

### 已知缺口

分数键目前为儿童ID加题号，题号为全局值，跨评估会覆盖；刷新会丢失当前任务引用。必须改为任务维度保存并恢复。无真人录音质量或设备联调结论。

- 未选分不能进入下一题。
- 选2分并填观察后，下一题前上一题数据已保存。
- 暂停再继续，本会话恢复到原题号。
- 拒绝麦克风不显示伪造音频、不阻止文字录入。
- 第五题完成后进入报告；报告中的示例分数不得被当作本次计算结果。

<a id="page-T05"></a>

## T05 语音样本分析

康复师端 · REQ-T05

### 整合目标

选择真实sampleId并展示通用与个性模型的原始输出/版本/置信度；真实波形与片段定位，0≤start<end≤duration。原音缺失明确说明，点击纠错携带sampleId。

### 服务依赖

API-19、API-20、API-57

PX-T05-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![T05 原包参考截图](prd_assets/T05.jpg)

> 原包视觉参考 声伴康复师端PRD_完整交付_20261129\康复师端PRD_20261129\页面\T05.png<br>截图数值与状态可能为演示 不构成生产结果

### 目的与入口

辅助康复师对比识别结果和片段提示，决定是否进入人工标注。 入口：左侧语音样本分析、T02语音档案标签。

### 操作链路

查看样本与模型结果 → 查看目标音片段 → 人工判断证据 → 转T06纠错

### 模块映射

“原型行为”列记录来源，不表示目标已实现；新增服务和修复以本页整合目标为准。

| 需求号 | 原编号及模块 | 原型行为 | 来源状态 |
| --- | --- | --- | --- |
| TH-T05-01 | T05-F01 模型对比 | 通用模型示例qiche、置信度0.68、v2.3；个性化示例汽车、0.92、v1.3。不是实时推理。 | 已实现静态示例 |
| TH-T05-02 | T05-F02 试听 | 明确标注合成音示例试听；没有原始录音时不把合成音当原音。波形为装饰形状，不代表时域信号。 | 已实现合成音 |
| TH-T05-03 | T05-F03 发音片段 | /q/需复核、/ch/和/e/良好；打开片段区间说明及进入纠错按钮。区间固定为示例。 | 已实现弹层 |
| TH-T05-04 | T05-F04 转人工标注 | 点击页面按钮或片段弹层按钮均直接进入T06。 | 已实现路由 |

### 来源现状与状态参考

来源 S3 需求源数据.json。

| 字段 | 类型 | 来源约束 |
| --- | --- | --- |
| sampleId | 只读标识 | 当前sample-01示例；正式版需对应真实音频 |
| 模型输出 | 只读文本与版本 | 保留原文，不因人工纠错覆盖 |
| confidence | 0至1 | 概率类指标不可直接当临床评分 |
| segment | 起止毫秒及音素 | 当前0.8至1.6秒示例，正式版须校验位于音频时长内 |

### 来源状态

样本默认 → 合成试听可停止；片段详情弹层 → 关闭返回或进入T06。正式版需增加原音缺失、授权到期、下载失败、分析中状态。

### 已知缺口

没有真实样本切换器、原始音频、片段播放定位或真实模型结果；这些均为正式开发依赖，不在本次本机原型中冒充已实现。

- 页面明确显示原始录音未提供。
- 片段点击显示所选音素，不自动给出诊断。
- 片段弹层进入纠错后关闭弹层并进入T06。
- 正式版必须携带sampleId与版本，不串到其他儿童样本。

<a id="page-T06"></a>

## T06 人工标注与纠错

康复师端 · REQ-T06

### 整合目标

人工文本1至100字，错误类型多选，other需说明。草稿/提交/复核/退回按修订；禁止自审，退回理由必填；approved仅标注库状态，不代表训练授权。

### 服务依赖

API-20、API-57、API-58、API-59

PX-T06-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![T06 原包参考截图](prd_assets/T06.jpg)

> 原包视觉参考 声伴康复师端PRD_完整交付_20261129\康复师端PRD_20261129\页面\T06.png<br>截图数值与状态可能为演示 不构成生产结果

### 目的与入口

保留AI原始识别证据，保存人工确认稿、错误类型与说明，并执行复核闭环。 入口：T05转人工标注、工作台待复核、左侧人工标注与纠错。

### 操作链路

读取只读AI原文 → 编辑人工正确文本 → 选择错误类型 → 保存草稿或提交复核 → 通过入库或退回修订

### 模块映射

“原型行为”列记录来源，不表示目标已实现；新增服务和修复以本页整合目标为准。

| 需求号 | 原编号及模块 | 原型行为 | 来源状态 |
| --- | --- | --- | --- |
| TH-T06-01 | T06-F01 原始证据 | 展示只读AI原文及置信度；无源音频时只提供标明性质的合成试听。 | 已实现示例证据 |
| TH-T06-02 | T06-F02 标注编辑 | 人工正确文本必填；类型替换、遗漏、添加、其他可多选；选择其他必须填写说明。 | 已实现 |
| TH-T06-03 | T06-F03 草稿与提交 | 保存草稿状态草稿；提交状态待复核；每次保存revision递增；渲染后显示最新稿。 | 已实现本机数据 |
| TH-T06-04 | T06-F04 复核处理 | 只有待复核可打开处理；通过→已入标注库；退回→已退回且必须填写理由。 | 已实现本机状态 |

### 来源现状与状态参考

来源 S3 需求源数据.json。

| 字段 | 类型 | 来源约束 |
| --- | --- | --- |
| 人工正确文本 | 必填，输入框maxlength100 | 当前按钮非原生提交，正式版服务端还须强校验100字上限 |
| types | 多选枚举 | 替换、遗漏、添加、其他；现状允许不选 |
| note | 条件必填 | 选其他时必须非空 |
| decision | 通过或退回 | 仅待复核阶段可处理 |
| reviewReason | 退回必填 | 与修订记录关联，不覆盖原始识别文案 |

### 来源状态

草稿 → 待复核 → 已入标注库；待复核 → 已退回 → 修改并重新提交。正式版通过后的新编辑应产生新修订，保留旧审计记录。

### 已知缺口

当前标注是全局单条对象，不按sampleId/childId隔离；未实现康复师端复核权限或禁止自审。入标注库仅为本机状态，未写服务端训练数据集。

- 空人工稿不能保存或提交。
- 选其他但不填说明，状态不变。
- 提交后才允许打开复核。
- 退回无理由不能确认；填写后状态和意见保存。
- 正式版标注人与复核人分离，不能自审。

<a id="page-T07"></a>

## T07 评估报告

康复师端 · REQ-T07

### 整合目标

真实量表分、样本与计算版本，结论非空。提交复核、批准、签发独立状态；签后不可改，改则新版本。导出只选定版本，通知家长只在签发事务后产生。

### 服务依赖

API-14、API-56、API-60、API-61、API-62、API-63、API-96

PX-T07-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![T07 原包参考截图](prd_assets/T07.jpg)

> 原包视觉参考 声伴康复师端PRD_完整交付_20261129\康复师端PRD_20261129\页面\T07.png<br>截图数值与状态可能为演示 不构成生产结果

### 目的与入口

审核专业结论、维护报告版本并导出当前数据；正式报告应可追溯到评估和签发人。 入口：T04完成评估、T03已完成报告、T01完成率卡片、左侧评估报告。

### 操作链路

查看报告和分数 → 编辑专业结论 → 复核当前儿童与版本 → 确认签发 → 后续修改生成新版本

### 模块映射

“原型行为”列记录来源，不表示目标已实现；新增服务和修复以本页整合目标为准。

| 需求号 | 原编号及模块 | 原型行为 | 来源状态 |
| --- | --- | --- | --- |
| TH-T07-01 | T07-F01 指标与趋势 | 综合78、发音72、词语68、语言清晰度82和趋势均为设计示例，不随五题分数自动计算。 | 已实现示例展示 |
| TH-T07-02 | T07-F02 专业结论 | 编辑结论不可为空；保存为草稿。已签发版本再编辑，version递增。 | 已实现本机版本 |
| TH-T07-03 | T07-F03 复核签发 | 确认弹层展示儿童、版本、结论；确认后写已签发和signedAt，不自动发给家长。 | 已实现本机确认 |
| TH-T07-04 | T07-F04 导出当前版本 | 下载JSON，包含儿童名、版本、报告对象、该儿童家庭记录与本机示例标识。不是PDF。 | 已实现下载 |

### 来源现状与状态参考

来源 S3 需求源数据.json。

| 字段 | 类型 | 来源约束 |
| --- | --- | --- |
| conclusion | 必填长文本 | 描述事实观察、人工结论与建议；不得自动诊断 |
| version | 正整数 | 已签发后修改递增；草稿修改不递增 |
| status | 草稿或已签发 | 正式版应增加复核中、退回等业务状态 |
| signedAt | 时间戳 | 本机ISO时间；正式版服务端生成并关联签发人 |
| 指标分数 | 示例常数 | 正式版按获准量表算法计算并保存计算版本 |

### 来源状态

草稿 → 编辑保存草稿 → 确认签发 → 已签发；已签发 → 修改 → 新版本草稿。导出不改变状态。

### 已知缺口

report目前全局共用，没有按儿童/评估隔离，也没有签发版本快照、独立审核人和服务端签名；不得直接当医疗或康复正式文书。

- 空结论不能保存且保留输入。
- 签发后存在签发时间和状态。
- 签发后再修改增加版本并回到草稿。
- 导出文件可解析JSON且标注本机示例。
- 正式版必须对签发内容生成不可变快照，区分报告和家长成长周报。

<a id="page-T08"></a>

## T08 康复训练计划

康复师端 · REQ-T08

### 整合目标

阶段目标与计划版本归属儿童；推荐资源实际关联contentVersion。修改目标、加资源、删任务均转草稿；预计负担不是完成时长；发布与家长端一致，进度用实际流水。

### 服务依赖

API-38、API-39、API-40、API-46

PX-T08-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![T08 原包参考截图](prd_assets/T08.jpg)

> 原包视觉参考 声伴康复师端PRD_完整交付_20261129\康复师端PRD_20261129\页面\T08.png<br>截图数值与状态可能为演示 不构成生产结果

### 目的与入口

设置阶段目标、编排每周任务并预览发布，衔接家庭训练。 入口：工作台制定康复训练计划、左侧康复训练计划。

### 操作链路

编辑阶段目标 → 添加或调整任务 → 预览频次与负担 → 确认发布 → 家长端本机查看计划

### 模块映射

“原型行为”列记录来源，不表示目标已实现；新增服务和修复以本页整合目标为准。

| 需求号 | 原编号及模块 | 原型行为 | 来源状态 |
| --- | --- | --- | --- |
| TH-T08-01 | T08-F01 阶段目标 | 默认4周目标；编辑目标非空。阶段目标与训练安排标签目前显示相同目标和任务双栏。 | 已实现 |
| TH-T08-02 | T08-F02 任务安排 | 修改名称、每周天数、每日分钟；可添加或移除。保存后计划为自定义草稿，不自动发布。 | 已实现 |
| TH-T08-03 | T08-F03 推荐资源 | 发音卡片、情景绘本、动画练习、家庭任务；选择后命名并加入计划，默认3天每次5分钟。不是资源库播放。 | 已实现任务模板 |
| TH-T08-04 | T08-F04 进度追踪 | 展示计划版本、状态及示例趋势。 | 已实现示例 |
| TH-T08-05 | T08-F05 预览与发布 | 空任务禁止发布；弹层确认儿童、下个版本和任务列表；确认后版本加1并新增本机通知。 | 已实现本机联动 |

### 来源现状与状态参考

来源 S3 需求源数据.json。

| 字段 | 类型 | 来源约束 |
| --- | --- | --- |
| goal | 必填文本 | 当前全局字段；正式版归属于儿童计划版本 |
| task.name | 必填且最多40字 | 正式版需拒绝仅空白名称 |
| task.days | 整数1至7 | 每周天数 |
| task.minutes | 整数1至60 | 每日分钟数 |
| estimatedLoad | 计算值 | 每周分钟数=sum(days×minutes)；任务重叠需产品确认 |
| version及status | 计划元数据 | 草稿→本机已发布；后台送达、接收尚未实现 |

### 来源状态

草稿 → 编辑 → 校验 → 保存；非空草稿 → 发布预览 → 保存中 → 本机已发布；修改已有任务回草稿。移除任务当前即时生效，无二次确认。

### 已知缺口

资源加入与阶段目标编辑尚未统一重置发布状态；目标为全局字段；没有版本任务快照或真实家长送达回执。发布文案“旧版本保留”目前仅指操作日志，不等于版本回滚。

- 天数0或8、分钟0或61由表单约束阻止提交。
- 修改首个任务正确生效，索引0不能被忽略。
- 发布只在确认后发生，版本递增且任务不被清空。
- 刷新仍保留该儿童任务修改。
- 正式版已发布计划追加资源或改目标必须转新草稿并保留原版本。

<a id="page-K01"></a>

## K01 数据总览

协同管理端 · REQ-K01

### 整合目标

班组和自定义日期真实筛选汇总；四卡分别K02/K04/K05/K03。指标含分母与统计窗，空数据不显示76%；班组权限不只靠前端选项。

### 服务依赖

API-68

PX-K01-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![K01 原包参考截图](prd_assets/K01.jpg)

> 原包视觉参考 声伴协同与运营管理端PRD_20261129\协同与运营管理端PRD_20261129\图片\K01.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目的

帮助协同人员定位需要跟进的儿童、计划与事项，先看总体情况，再进入具体业务处理。

### 操作链路

进入总览 → 选择班组或周期 → 查看趋势或指标 → 进入对应管理页

### 模块映射

来源模块中的本机行为和示例参数不是生产回执。

| 需求号 | 模块 | 控件 | 原型行为 |
| --- | --- | --- | --- |
| CO-K01-01 | 班组筛选 | 全部班组、一班、二班 | 点击切换高亮并重绘趋势；保存在本次会话 localUI.group。当前不查询真实班组统计。 |
| CO-K01-02 | 统计周期 | 筛选日期 | 弹出开始与结束日期表单；结束早于开始时阻止提交。成功关闭并提示日期范围，示例图表不据此重算。 |
| CO-K01-03 | 指标导航 | 在训学生／完成率／待处理事项／计划 | 分别直达 K02／K04／K05／K03。在训人数和计划数按 children.length，待办数排除已关闭事项；76% 为固定示例值。 |
| CO-K01-04 | 趋势及预警 | 三条趋势线、数据点、待办快捷入口 | 点数据点查看系列、周次、示例分值和样本数；计划确认进入 K03，团队事项进入 K05。 |

### 来源现状与状态参考

来源 S4 页面规格.json。

| 字段 | 名称 | 类型 | 来源约束 |
| --- | --- | --- | --- |
| start | 开始日期 | 日期 | 必填；默认 2026-11-01 |
| end | 结束日期 | 日期 | 必填；默认 2026-11-29；不得早于 start |

#### 来源验收条目

- K01-A1 结束日期早于开始日期时，弹窗保留输入并显示错误，不改变已选周期。
- K01-A2 四张指标卡分别到达 K02、K04、K05、K03，侧栏选中态同步。
- K01-A3 图表数据点可点击或按 Enter 打开详情；必须显示示例标识，不能作为临床结论。

#### 生产缺口

- 上线前接入按机构、班组、授权儿童和统计周期隔离的汇总接口；没有数据时显示空态，而不是沿用固定 76%。
- 当前日期只保存在会话，刷新后重置；需产品确认是否记忆最近筛选，并统一时区和周期边界。

<a id="page-K02"></a>

## K02 用户详情与个体模型

协同管理端 · REQ-K02

### 整合目标

授权儿童清单只来自服务端；模型按儿童，报告和档案以只读投影打开；跨端链接仍验权。新事项显式childId而非姓名，切换儿童取消旧请求。

### 服务依赖

API-03、API-04、API-35、API-60、API-96

PX-K02-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![K02 原包参考截图](prd_assets/K02.jpg)

> 原包视觉参考 声伴协同与运营管理端PRD_20261129\协同与运营管理端PRD_20261129\图片\K02.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目的

在授权儿童清单中找到目标儿童，串联儿童档案、评估报告、训练计划与跟进事项。

### 操作链路

选择儿童 → 核对摘要与范围 → 打开档案 T02 或报告 T07 → 返回或创建跟进事项

### 模块映射

来源模块中的本机行为和示例参数不是生产回执。

| 需求号 | 模块 | 控件 | 原型行为 |
| --- | --- | --- | --- |
| CO-K02-01 | 授权儿童列表 | 姓名、编号、计划状态、模型状态、打开详情 | 列表目前来自本机 children，未按真实服务端授权过滤；打开详情设置当前 child 并跳转康复师 T02。 |
| CO-K02-02 | 切换儿童 | 页头当前儿童按钮 | 打开孩子选择弹窗；选择后保存 child 并刷新本页摘要。取消不改变当前儿童。 |
| CO-K02-03 | 当前儿童摘要 | 头像、姓名、授权范围与模型状态 | 显示固定“训练进度与计划摘要”及共享 profile 版本和启停状态；仅为设计展示，尚非真实逐人模型映射。 |
| CO-K02-04 | 报告计划关联 | 查看报告、查看计划、新建跟进事项 | 报告入口到 T07，计划到 K03；新建事项关联当前儿童姓名并进入统一协同事项逻辑。 |

### 来源现状与状态参考

来源 S4 页面规格.json。

| 字段 | 名称 | 类型 | 来源约束 |
| --- | --- | --- | --- |
| child | 当前儿童 | 字符串 ID | 必须指向儿童清单中存在的记录；原型保存到本机 |
| profile.version／active | 个人模型版本与状态 | 字符串／布尔 | 当前为全局共享状态，生产应按 childId 隔离 |
| grantScope | 授权范围 | 展示文案 | 当前固定文本；生产需按有效授权计算 |

#### 来源验收条目

- K02-A1 选中第二位儿童后，页头姓名、当前计划引用随 child 变化。
- K02-A2 打开详情到 T02，报告到 T07，计划到 K03；返回按钮回到真实来源。
- K02-A3 新建跟进事项填写标题、负责人和截止日期后保存，可在 K05 找到。

#### 生产缺口

- P0 上线阻断项：服务端逐对象校验机构与监护人授权；不得只根据“授权儿童”标题认定有权限。
- T02 和 T07 是跨端页面，正式协同角色需要最小权限只读投影或受控链接，不能默认获得康复师编辑权限。
- 报告 report 和模型 profile 当前为共享对象，需改为 childId 关联；协同事项应保存稳定 childId，而非仅姓名。

<a id="page-K03"></a>

## K03 训练计划管理

协同管理端 · REQ-K03

### 整合目标

任务编辑共用计划草稿；批量预览冻结模板和明确选择对象，逐人版本与权限检查。批次历史、部分失败/重试/回执齐全；撤回真正取消未开始实例而非改一行标签。

### 服务依赖

API-38、API-39、API-41、API-65、API-66、API-67

PX-K03-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![K03 原包参考截图](prd_assets/K03.jpg)

> 原包视觉参考 声伴协同与运营管理端PRD_20261129\协同与运营管理端PRD_20261129\图片\K03.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目的

编辑当前儿童计划作为分发模板，预览后分发给选中儿童，并查看批次结果和撤回范围。

### 操作链路

选择模板儿童 → 添加或编辑任务 → 预览并勾选对象 → 确认分发 → 查看批次结果 → 必要时确认撤回未来安排

### 模块映射

来源模块中的本机行为和示例参数不是生产回执。

| 需求号 | 模块 | 控件 | 原型行为 |
| --- | --- | --- | --- |
| CO-K03-01 | 任务安排 | 添加、编辑、移除训练任务 | 修改名称、周天数、每日分钟；保存后设为草稿和自定义计划，不自动发布。移除即时修改本机计划，现无二次确认。 |
| CO-K03-02 | 预计负担 | 每周预计训练时长 | 按每项 days × minutes 展示，单位分钟／周；不是已完成训练时长。 |
| CO-K03-03 | 批量分发 | 预览并批量分发 | 默认勾选全部儿童；至少选择一位。复制任务快照到选中儿童，逐人版本号 +1，状态设为本机已发布。 |
| CO-K03-04 | 批次结果 | 批次 ID、对象、状态 | 保存一份最新 batch，显示本机成功；没有远程回执、部分失败或批次历史界面。 |
| CO-K03-05 | 撤回未来任务 | 确认弹窗 | 仅将当前 batch.results 状态改为未来安排已撤回；不修改已有 plans 状态或完成记录。没有批次时不会产生有效撤回。 |

### 来源现状与状态参考

来源 S4 页面规格.json。

| 字段 | 名称 | 类型 | 来源约束 |
| --- | --- | --- | --- |
| name | 训练名称 | 字符串 | 必填，最多40字符；保存时 trim，当前空白串校验不足 |
| days | 每周天数 | 数字 | 浏览器限制 1 至 7 |
| minutes | 每日分钟 | 数字 | 浏览器限制 1 至 60 |
| children[] | 发布对象 | 儿童 ID 集合 | 至少一人；提交前深拷贝模板，避免覆盖源模板时串改 |
| version | 计划版本 | 整数 | 批量分发成功后每位选中儿童递增1 |

#### 来源验收条目

- K03-A1 修改任务后状态为草稿，不增加版本；取消表单不保存。
- K03-A2 不勾选任何儿童时显示“至少选择一位儿童”，不创建批次。
- K03-A3 确认分发后只更新所选儿童，任务数组互不引用；各自版本加1。
- K03-A4 撤回后仅批次结果变化；文档与界面不得宣称已撤销服务器端排程。

#### 生产缺口

- P0 上线需逐对象授权、模板版本锁定、幂等键、批次历史、逐人成功或失败回执和失败重试；当前批次全部成功仅代表本机赋值完成。
- 正式撤回只作用于尚未执行的排程，保留已完成任务与旧版本；服务回执成功前标记撤回中，不可提前显示已撤回。
- 新增空白标题校验、任务移除确认或撤销能力；上述增强属于待实现规格，不属于当前原型。

<a id="page-K04"></a>

## K04 趋势分析

协同管理端 · REQ-K04

### 整合目标

近4周/3个月/等长对照真实时间序列；总览与趋势相同分母。导出仅当前授权群组和周期，包含样本与口径；分母0为空，不用32/58示例。

### 服务依赖

API-68、API-72、API-73

PX-K04-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![K04 原包参考截图](prd_assets/K04.jpg)

> 原包视觉参考 声伴协同与运营管理端PRD_20261129\协同与运营管理端PRD_20261129\图片\K04.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目的

用一致的任务分母分析群体训练覆盖和能力变化，导出当前查看口径的汇总数据。

### 操作链路

选择周期 → 查看同口径趋势 → 打开数据点 → 导出当前汇总

### 模块映射

来源模块中的本机行为和示例参数不是生产回执。

| 需求号 | 模块 | 控件 | 原型行为 |
| --- | --- | --- | --- |
| CO-K04-01 | 周期切换 | 近4周、近3个月、同长周期对比 | 切换 tab 并重绘示例图；当前曲线仍展示第1至第6周，没有真实时间序列查询。 |
| CO-K04-02 | 能力趋势 | 发音清晰度、词语表达、句子表达 | 点击数据点弹出示例分值；能力评分不等于训练完成率，不作为诊断或疗效保证。 |
| CO-K04-03 | 覆盖指标 | 计划任务58、完成任务32、完成率55.2% | 完成率=32÷58，四舍五入到1位小数；这些是当前固定设计示例，不与 K01 的76%互相替代。 |
| CO-K04-04 | 导出当前汇总 | JSON 文件下载 | 下载声伴群组汇总.json，包含 group、period、completed=32、total=58、completion=32/58 与 source=本机示例。 |

### 来源现状与状态参考

来源 S4 页面规格.json。

| 字段 | 名称 | 类型 | 来源约束 |
| --- | --- | --- | --- |
| group | 班组筛选 | 字符串 | 继承会话中的总览班组；无选择时“全部” |
| period | 周期标签 | 字符串 | 会话选中值；默认近4周 |
| completion | 完成率 | 0至1小数 | 导出为32/58，显示为55.2%；不得当作评分 |

#### 来源验收条目

- K04-A1 32÷58 的显示值为55.2%，导出保留分子与分母。
- K04-A2 导出文件带“本机示例”来源，不宣称是实时机构报表。
- K04-A3 周期切换有高亮及绘线反馈；无数据或错误状态的上线实现必须与原型示例区分。

#### 生产缺口

- 统一 K01 与 K04 统计口径、实际班组人数、去重主键和时间窗；分母为0时显示“暂无可计算数据”，不能显示0%误导。
- 当前指标卡复用通用“指标口径”弹层，包含当前儿童文案而非群组专属解释；生产需替换为群组口径说明。
- 同长周期对比上线需明确当前周期、对照周期、缺失样本与分群规则，不只是更换曲线。

<a id="page-K05"></a>

## K05 团队协同

协同管理端 · REQ-K05

### 整合目标

标题≤80字、ownerId从有效可分配成员选择、截止日必填；搜索与状态组合过滤。关闭结果必填、重开理由必填；历史可查且含前后值，转派不授新权限。

### 服务依赖

API-69、API-70、API-94

PX-K05-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![K05 原包参考截图](prd_assets/K05.jpg)

> 原包视觉参考 声伴协同与运营管理端PRD_20261129\协同与运营管理端PRD_20261129\图片\K05.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目的

创建与儿童相关的跟进事项，明确负责人及截止时间，以可追溯的结果关闭事项。

### 操作链路

新增待处理事项 → 分配负责人和日期 → 更新为处理中 → 填写处理结果 → 关闭事项 → 必要时重新打开并记录变化

### 模块映射

来源模块中的本机行为和示例参数不是生产回执。

| 需求号 | 模块 | 控件 | 原型行为 |
| --- | --- | --- | --- |
| CO-K05-01 | 搜索与筛选 | 事项标题或负责人；全部、待处理、处理中、已关闭 | 输入即过滤，搜索与状态组合生效；无结果展示空态。搜索词不会自动保存到本机业务数据。 |
| CO-K05-02 | 新增协同事项 | 新增弹窗 | 标题、负责人、截止日期必填；说明可选；以当前儿童姓名关联，新建为待处理。 |
| CO-K05-03 | 处理事项 | 负责人、日期、状态、处理结果 | 可在三个状态之间选择；选择已关闭时处理结果 trim 后非空才能保存，错误保留输入。 |
| CO-K05-04 | 变更记录 | 保存前记录旧值 | 每次更新将原负责人、截止日期、状态和时间写入 history；当前事项列表没有独立 history 查看器，完整记录可在本机导出数据中查看。 |

### 来源现状与状态参考

来源 S4 页面规格.json。

| 字段 | 名称 | 类型 | 来源约束 |
| --- | --- | --- | --- |
| title | 事项标题 | 字符串 | 新增必填，最多80字符 |
| owner | 负责人 | 字符串 | 新增必填，最多30字符；当前自由文本并非真实账号 |
| deadline | 截止日期 | 日期 | 必填；原型默认2026-12-07；未阻止过去日期 |
| note | 事项说明 | 多行文本 | 可选 |
| status | 处理状态 | 枚举 | 待处理／处理中／已关闭；原型允许重新打开 |
| result | 处理结果或变更原因 | 多行文本 | 关闭时必填；其他状态可空 |

#### 来源验收条目

- K05-A1 搜索不存在的名称时为空态；清空后恢复列表。
- K05-A2 未填写处理结果不能关闭，原状态不变，表单仍可继续填写。
- K05-A3 保存后列表刷新，history新增一条；刷新页面后业务状态仍保留。

#### 生产缺口

- 上线负责人必须来自可分配成员清单，服务端校验权限及儿童归属；截止日期与超期提醒规则待确认。
- 需要记录操作者ID、变更前后值、原因与版本，并提供授权内可读历史；本机audit仅100条，不是合规审计库。
- 新增事项的当前儿童关联在表单中尚未显式展示；正式版应显示并允许受限选择，避免跨儿童误派。

<a id="page-M01"></a>

## M01 模型总览

运营管理端 · REQ-M01

### 整合目标

在线模型、任务、样本、调用量及资源使用来自同环境真实监控；卡片到M02/M03/M04/M07。区分部署实例与模型版本数；不混合86%与86.7%时间窗。

### 服务依赖

API-82、API-89

PX-M01-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![M01 原包参考截图](prd_assets/M01.jpg)

> 原包视觉参考 声伴协同与运营管理端PRD_20261129\协同与运营管理端PRD_20261129\图片\M01.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目的

集中查看模型、训练、数据集和服务运行概况，将异常与后续治理操作关联起来。

### 操作链路

查看总览 → 选择模型或任务指标 → 进入对应列表 → 必要时进入质量监控

### 模块映射

来源模块中的本机行为和示例参数不是生产回执。

| 需求号 | 模块 | 控件 | 原型行为 |
| --- | --- | --- | --- |
| OP-M01-01 | 侧栏与标题 | 模型总览 | 使用清晰原生文字“模型总览”，替换原图错字；侧栏选中态随路由变化。 |
| OP-M01-02 | 四张指标卡 | 在线模型4、训练任务、累计样本126.8万、日调用量32.4万 | 分别进入 M02、M03、M04、M07；仅任务数随本机 runs.length 变化，其余是固定示例。 |
| OP-M01-03 | 识别质量 | 86%平均识别率、+3.2%示例评测 | 趋势图与圆环直接播放绘制动效；点击质量监控进入 M05，数据点显示示例值。 |
| OP-M01-04 | 运行状态与资源 | 模型列表、GPU62%、CPU48%、存储57% | 状态和资源为静态示例；查看任务到 M03，不代表当前设备或真实线上监控。 |

### 来源现状与状态参考

来源 S4 页面规格.json。

| 字段 | 名称 | 类型 | 来源约束 |
| --- | --- | --- | --- |
| onlineModelCount | 在线模型数 | 整数 | 示例4；当前运行表展示3类，非同一完整清单 |
| runCount | 训练任务数 | 整数 | 本机 runs.length，含各种状态 |
| quality | 识别率 | 百分比 | 86%，仅设计示例，生产需提供评测集与口径 |

#### 来源验收条目

- M01-A1 页面标题与侧栏为“模型总览”，没有 Voxa 或体验设置入口。
- M01-A2 四张指标分别到 M02、M03、M04、M07。
- M01-A3 资源与识别率展示明确属于示例，不通过动画制造实时观测假象。

#### 生产缺口

- 上线统一在线模型数、模型清单与服务实例口径；当前“4个”与运行状态表3行不能作真实统计。
- 总览86%与监控86.7%需标明时间窗、数据集和加权方式；没有一致口径前不得直接解释增减。

<a id="page-M02"></a>

## M02 模型版本管理

运营管理端 · REQ-M02

### 整合目标

按family独立筛选modelId/versionId；恰好两个版本才比较，评测口径不同明确不可比。提交审核绑定产物hash、数据集、授权快照、评测报告和可用回滚基线。

### 服务依赖

API-84、API-85

PX-M02-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![M02 原包参考截图](prd_assets/M02.jpg)

> 原包视觉参考 声伴协同与运营管理端PRD_20261129\协同与运营管理端PRD_20261129\图片\M02.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目的

比较候选版本的质量与延迟，审阅评估证据后向独立审核流程提交发布申请。

### 操作链路

选择模型家族 → 查看版本或比较两个版本 → 填写证据与基线 → 提交待审核 → 前往M06

### 模块映射

来源模块中的本机行为和示例参数不是生产回执。

| 需求号 | 模块 | 控件 | 原型行为 |
| --- | --- | --- | --- |
| OP-M02-01 | 模型家族切换 | 通用ASR、个性化ASR、发音分析、语音合成 | 当前切换高亮和详情文案，所有tab复用同一 models 数组；没有按家族真实筛选。 |
| OP-M02-02 | 版本列表与详情 | 版本、识别率、延迟、状态 | 详情弹窗展示当前家族与示例冻结集v1；不同家族的指标定义生产需分别设计。 |
| OP-M02-03 | 双版本对比 | 勾选且仅勾选两个版本 | 非2个时toast提示；满足后并列展示识别率与延迟，说明需同一评估口径。 |
| OP-M02-04 | 提交审核 | 模型名称、回滚基线、评估证据 | 保存进入 releases 待审核、流量0；提交人取当前原型身份。不得自动上线。进入发布审核跳到M06。 |

### 来源现状与状态参考

来源 S4 页面规格.json。

| 字段 | 名称 | 类型 | 来源约束 |
| --- | --- | --- | --- |
| compareVersion[] | 待对比版本 | 字符串集合 | 恰好2个；当前版本号作为查找键 |
| name | 模型名称 | 字符串 | 必填，默认当前家族和版本 |
| baseline | 回滚基线 | 字符串 | 必填，默认v2.2.1；原型不验证基线实际可用 |
| evidence | 评估证据及变更说明 | 多行文本 | trim后非空 |

#### 来源验收条目

- M02-A1 勾选0、1或3个版本均不能打开有效对比；2个显示两列对应数值。
- M02-A2 空白评估证据阻止提交并保留表单。
- M02-A3 提交后新增待审核申请且ratio=0，不改变线上版本。

#### 生产缺口

- 上线以 modelId、family、versionId 唯一定位；版本号不能跨家族混用；使用独立评估集、分群和置信区间。
- 发布证据需结构化绑定模型产物哈希、数据集版本、授权快照、评估报告与基线；自由文本仅为原型入口。

<a id="page-M03"></a>

## M03 训练任务

运营管理端 · REQ-M03

### 整合目标

新建name≤60字、seed为0至2147483647整数，训练输入仅frozen有效train。真实调度、失败、取消中可筛选；重试新runId，保留parent且重新验用途，禁止验证集训练。

### 服务依赖

API-81、API-82、API-83

PX-M03-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![M03 原包参考截图](prd_assets/M03.jpg)

> 原包视觉参考 声伴协同与运营管理端PRD_20261129\协同与运营管理端PRD_20261129\图片\M03.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目的

登记受控训练请求，查看任务状态和日志，支持取消及保留父任务关系的重试。

### 操作链路

M04审核冻结数据 → M03填写训练请求 → 待连接调度器 0% → 查看日志或取消 → 重试生成新的子请求

### 模块映射

来源模块中的本机行为和示例参数不是生产回执。

| 需求号 | 模块 | 控件 | 原型行为 |
| --- | --- | --- | --- |
| OP-M03-01 | 搜索与状态 | 任务名称或runId；全部、排队中、运行中、已完成、已取消 | 组合过滤；新请求“待连接调度器”仅在全部可见，当前没有专用筛选tab。 |
| OP-M03-02 | 新建训练请求 | 名称、冻结数据集、随机种子 | 可选数据集要求已冻结、consent=true且不是测试集；无可用数据集时阻止提交。原型允许已冻结的验证集进入选项。 |
| OP-M03-03 | 任务状态与日志 | 进度条、详情弹窗 | 初始任务进度为示例；新增固定为待连接调度器、0%，没有计时器伪造训练完成。详情解释未连接训练服务。 |
| OP-M03-04 | 取消及重试 | 二次确认 | 排队、运行、待连接任务可取消，改为已取消；其他状态展示重试。重试创建新runId、parentRunId、0%进度，不覆盖原记录。 |

### 来源现状与状态参考

来源 S4 页面规格.json。

| 字段 | 名称 | 类型 | 来源约束 |
| --- | --- | --- | --- |
| name | 任务名称 | 字符串 | 必填，最多60字符 |
| dataset | 冻结数据集 | 当前存储为名称 | 过滤授权有效、已冻结且非测试集；正式版须改为稳定datasetVersionId |
| seed | 随机种子 | 数字 | 必填且不小于0；原型无安全上限约束 |
| parentRunId | 重试父任务 | 字符串 | 仅重试生成；旧任务保留 |

#### 来源验收条目

- M03-A1 无可用数据时不能新增，原任务总数不变。
- M03-A2 有效请求保存后为待连接调度器且进度0，等待多久都不会自动完成。
- M03-A3 取消保留旧ID；重试增加新ID并记录parentRunId。

#### 生产缺口

- P0 正式训练只能使用训练集；验证集用于评估或独立配置，测试集禁止训练。当前“非测试集”条件过宽，须在服务端收紧。
- 上线前增加待调度、失败、取消中、已取消等完整状态与回执，取消不是单纯前端改标签；任务状态由调度器权威更新。
- 重试当前复制旧参数且未重新校验授权、冻结状态；正式每次重试都必须再校验用途授权和数据版本。

<a id="page-M04"></a>

## M04 数据集管理

运营管理端 · REQ-M04

### 整合目标

数据清单样本数从manifest统计，不从手填数认定。审核与冻结分别门禁，冻结版本不可变；说话人隔离与授权证据持久化。撤回标blocked并追踪衍生任务模型。

### 服务依赖

API-59、API-79、API-80

PX-M04-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![M04 原包参考截图](prd_assets/M04.jpg)

> 原包视觉参考 声伴协同与运营管理端PRD_20261129\协同与运营管理端PRD_20261129\图片\M04.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目的

登记数据来源及用途，通过审核、隔离和冻结约束数据使用，并能撤回未来训练用途授权。

### 操作链路

登记元数据并确认授权 → 审核划分与隔离 → 冻结可用版本 → 供M03选择 → 撤回时阻止后续使用

### 模块映射

来源模块中的本机行为和示例参数不是生产回执。

| 需求号 | 模块 | 控件 | 原型行为 |
| --- | --- | --- | --- |
| OP-M04-01 | 数据清单 | 搜索名称；全部、训练集、验证集、测试集 | 显示名称、登记样本量、划分、审核状态、授权有效性；筛选组合生效。 |
| OP-M04-02 | 新建数据集 | 元数据登记 | 必填名称、非负样本数、用途划分和授权确认；不上传音频、不去重、不验证实际文件数。保存为待审核。 |
| OP-M04-03 | 数据集治理 | 修改划分和审核状态 | 可选待审核、已审核、已冻结；冻结必须授权有效并勾选说话人隔离。已冻结时不允许直接改变划分。 |
| OP-M04-04 | 撤回用途授权 | 二次确认 | 将consent=false、状态改为授权已撤回；阻止被新建训练选中。历史任务与已训练模型不自动删除。 |

### 来源现状与状态参考

来源 S4 页面规格.json。

| 字段 | 名称 | 类型 | 来源约束 |
| --- | --- | --- | --- |
| name | 数据集名称 | 字符串 | 必填；当前无唯一性校验 |
| samples | 登记样本数 | 非负数字 | 默认0；当前不与文件清单核对 |
| split | 用途划分 | 枚举 | 训练集／验证集／测试集 |
| consent | 用途授权 | 布尔 | 新建必须勾选；撤回后为false |
| status | 审核状态 | 枚举 | 待审核／已审核／已冻结；原型可直接选择已冻结 |
| isolation | 说话人分组隔离确认 | 临时复选框 | 冻结必选；原型未保存该证据记录 |

#### 来源验收条目

- M04-A1 未确认用途授权不能登记；登记后为待审核。
- M04-A2 无授权或未勾隔离不能冻结；冻结态不能直接变更split。
- M04-A3 撤回授权后，新建训练的候选数据集不包含该数据集。

#### 生产缺口

- P0 正式用途授权必须关联监护人授权范围、对象、目的、期限和撤回记录；单个consent布尔不足以证明合法处理。
- 不可变数据集版本与冻结快照待实现；当前可先降为已审核再修改划分，不能视为真正不可变冻结。
- 原型文案含“先解除冻结”与报错“新建数据集”两种说法；生产规格统一为保留已冻结版本，新建版本后重新审核。
- 音频导入、完整性、去重、说话人隔离、防泄漏检验、恶意文件检测、撤回后的衍生模型处理均需后端实现。

<a id="page-M05"></a>

## M05 服务与识别监控

运营管理端 · REQ-M05

### 整合目标

自定义周期真实日期控件，指标专属解释含窗口/样本/版本。告警有ID、级别、开始/确认/恢复时间和负责人；接单/转派不等于故障解决。阈值未批准不当生产SLO。

### 服务依赖

API-89、API-90

PX-M05-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![M05 原包参考截图](prd_assets/M05.jpg)

> 原包视觉参考 声伴协同与运营管理端PRD_20261129\协同与运营管理端PRD_20261129\图片\M05.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目的

查看服务质量、延迟和成功率，确认告警的责任人，并转入受控发布或回滚处理。

### 操作链路

查看监控与告警 → 填写负责人接单 → 排查并进入M06受控处置 → 等待真实监控回执确认恢复

### 模块映射

来源模块中的本机行为和示例参数不是生产回执。

| 需求号 | 模块 | 控件 | 原型行为 |
| --- | --- | --- | --- |
| OP-M05-01 | 监控周期 | 近7天、近30天、自定义 | 当前均为tab切换并重绘示例，监控自定义尚未提供日期选择弹窗。 |
| OP-M05-02 | 服务指标 | 86.7%识别率、312ms p95、99.4%成功率、12480有标签样本 | 固定示例值；卡片复用通用口径弹窗，尚不是各指标专属下钻。 |
| OP-M05-03 | 告警规则 | ASR p95>300ms持续5分钟 | 界面示例阈值，不是本次观测到的线上故障，也不是已确认生产SLO。 |
| OP-M05-04 | 接单与转派 | 负责人必填 | 保存alertOwner和alertAcknowledged；显示已接单，但不显示恢复。受控发布与回滚进入M06。 |

### 来源现状与状态参考

来源 S4 页面规格.json。

| 字段 | 名称 | 类型 | 来源约束 |
| --- | --- | --- | --- |
| owner | 处理人 | 字符串 | 必填，保存后用于本机告警负责人 |
| alertAcknowledged | 接单状态 | 布尔 | true仅代表已接单，不代表故障解决 |
| monitorPeriod | 时间标签 | 枚举 | 会话状态；自定义目前只是一项标签 |

#### 来源验收条目

- M05-A1 空负责人不能提交；填写后状态变为已接单。
- M05-A2 接单后仍保留“告警尚未解除”语义，不自动呈现已恢复。
- M05-A3 点击受控发布或回滚到M06；不能从告警页直接绕过审核上线。

#### 生产缺口

- 正式接入指标定义、采样窗、分位计算方式、维度过滤、迟到数据、阈值配置和告警去重。
- 补充告警ID、严重级别、开始时间、确认时间、恢复回执和处理历史；目前只是一个全局示例告警。
- 监控自定义周期和专属指标详情待实现；不得将当前通用儿童训练口径弹层用于生产服务指标。

<a id="page-M06"></a>

## M06 模型发布与审核

运营管理端 · REQ-M06

### 整合目标

真实身份独立审核及发布权限，驳回/回滚原因必填；每次放量有健康和观察证据。首次不100，服务执行中显式deploying/rolling_back；回执决定结果，失败保留真实流量。

### 服务依赖

API-85、API-86、API-87、API-88

PX-M06-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![M06 原包参考截图](prd_assets/M06.jpg)

> 原包视觉参考 声伴协同与运营管理端PRD_20261129\协同与运营管理端PRD_20261129\图片\M06.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目的

以独立审核、先灰度后全量及可追溯回滚约束模型发布风险。所有当前动作只改变本机沙盘。

### 操作链路

M02提交 待审核 0% → 独立审核 已批准 0% → 灰度中 1至99% → 健康门禁后 全量100% → 灰度或全量可回滚 至0%

### 模块映射

来源模块中的本机行为和示例参数不是生产回执。

| 需求号 | 模块 | 控件 | 原型行为 |
| --- | --- | --- | --- |
| OP-M06-01 | 申请清单 | 按待审核、已批准、灰度中、已全量、已驳回、已回滚筛选 | 显示申请、提交人、状态、流量比例。证据随时可看；不同状态只呈现可用下一步按钮。 |
| OP-M06-02 | 独立审核 | 通过或驳回、审核意见、发布门禁 | 提交人不得自审；仅审核员或管理员通过该处理器校验。驳回必填理由，通过必勾质量、安全、授权及回滚基线门禁。 |
| OP-M06-03 | 灰度和放量 | 目标比例1至100 | 必须大于当前比例；从0不能直接到100。进入100前必须勾健康门禁，保存后更新比例和状态。 |
| OP-M06-04 | 回滚 | 回滚基线与必填原因 | 灰度中或已全量可回滚；保存已回滚、比例0、原因。不是将真实流量切回基线服务。 |
| OP-M06-05 | 身份与环境 | 只读展示 | 已按批注移除体验设置与身份切换入口；原型初始审核身份为审核员。不允许靠隐藏按钮替代生产权限认证。 |

### 来源现状与状态参考

来源 S4 页面规格.json。

| 字段 | 名称 | 类型 | 来源约束 |
| --- | --- | --- | --- |
| decision | 审核结果 | 枚举 | 通过／驳回 |
| reason | 审核意见或回滚原因 | 多行文本 | 驳回与回滚必填；通过可空 |
| gates | 发布门禁 | 复选框 | 通过必选 |
| ratio | 目标流量百分比 | 数字 | 1至100，大于现比例；首次不可100 |
| healthy | 健康门禁 | 复选框 | 达到100时必选；原型小比例可不选 |
| baseline | 回滚基线 | 字符串 | 来自申请；原型不检验服务可达性 |

#### 来源验收条目

- M06-A1 提交人与当前审核人相同时拒绝；驳回无原因或通过未勾门禁时保留表单。
- M06-A2 审核通过后状态为已批准且流量0，不自动上线。
- M06-A3 首次100、比例不递增、全量未勾健康检查均阻止保存。
- M06-A4 回滚必填原因，保存后已回滚、0%，保留申请证据和回滚原因。

#### 生产缺口

- P0 正式鉴权需服务端角色与对象权限；原型仅审核动作做身份字符串校验，放量与回滚处理器无完整服务端门禁。
- 提交人与审核人使用真实用户ID隔离，不能用“算法研发／审核员”角色名代表个人身份。
- 上线增加每次灰度的观察窗、流量上限、健康评测证据、回滚预演与调度幂等；当前只校验数值和复选框。
- 放量中、回滚中、回滚失败、审批过期与并发版本冲突待实现；真实完成须根据发布服务回执。

<a id="page-M07"></a>

## M07 运行日志

运营管理端 · REQ-M07

### 整合目标

按requestId/服务/状态/时间分页查服务端脱敏日志；链路详情不含儿童全文原音。导出用途必填、限量/限频/过期/审计；错误率与分母统一，不拿5条样例计算。

### 服务依赖

API-72、API-73、API-91

PX-M07-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![M07 原包参考截图](prd_assets/M07.jpg)

> 原包视觉参考 声伴协同与运营管理端PRD_20261129\协同与运营管理端PRD_20261129\图片\M07.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目的

在最小必要信息范围内定位失败请求，并以用途登记约束日志导出。

### 操作链路

筛选请求 → 打开脱敏链路详情 → 必要时进入M05 → 填写用途并导出当前结果

### 模块映射

来源模块中的本机行为和示例参数不是生产回执。

| 需求号 | 模块 | 控件 | 原型行为 |
| --- | --- | --- | --- |
| OP-M07-01 | 日志检索 | requestId或服务关键词；全部、成功、失败 | 对固定示例日志组合过滤；没有后端分页、实时订阅或全文日志查询。 |
| OP-M07-02 | 链路详情 | 接收请求、服务版本、结果和耗时 | 弹窗展示示例环境、服务及错误码；失败样本为ERR_TIMEOUT；不展示完整儿童表达文本和原音频。 |
| OP-M07-03 | 受控导出 | 用途必填 | 导出当前过滤结果的请求ID、服务、耗时、状态，文件名声伴日志.json；用途写入本机审计。 |
| OP-M07-04 | 异常汇总 | 0.6%示例异常率及分类 | 超时42%、模型响应异常24%、输入无效18%；未列部分不推定为0。查看监控告警到M05。 |

### 来源现状与状态参考

来源 S4 页面规格.json。

| 字段 | 名称 | 类型 | 来源约束 |
| --- | --- | --- | --- |
| logQuery | 搜索词 | 字符串 | 会话状态，子串匹配 |
| logStatus | 结果 | 枚举 | 全部／成功／失败 |
| purpose | 导出用途 | 字符串 | 浏览器必填；当前无trim后校验或用途枚举 |
| requestId | 请求ID | 字符串 | 日志定位键，不包含儿童明文身份 |

#### 来源验收条目

- M07-A1 输入req_8f1a66仅显示一条失败记录；清空关键词恢复列表。
- M07-A2 导出仅包括当前筛选结果及4类必要字段，不携带完整表达文本、原音频。
- M07-A3 未填用途不能导出；成功导出用途进入本机audit。

#### 生产缺口

- 上线使用服务端脱敏及敏感字段白名单，禁止前端拿到全量敏感日志后再隐藏；限制导出行数、频率、有效期并审计。
- 目前0.6%异常率不是5条示例请求的失败比例；生产要绑定统一统计窗口与请求分母。
- 定义日志保留期、授权导出角色、可追踪工单和安全删除策略；具体期限需业务与合规确认，不擅自承诺。

<a id="page-M08"></a>

## M08 权限与成员

运营管理端 · REQ-M08

### 整合目标

成员邀请关联真实账号、角色、资源ID及动作与期限；invited/active/suspended/expired区分。停用撤令牌，恢复不绕接受；保护最后管理员、禁止自提权，权限差异可审计。

### 服务依赖

API-01、API-02、API-11、API-92、API-93、API-94

PX-M08-01至06：验证入口/返回、主要动作与数据后果、字段边界/取消、空错失权、上下文隔离、无障碍及媒体中断。实际结果待产品联调执行。

![M08 原包参考截图](prd_assets/M08.jpg)

> 原包视觉参考 声伴协同与运营管理端PRD_20261129\协同与运营管理端PRD_20261129\图片\M08.png<br>截图数值与状态可能为演示 不构成生产结果

### 页面目的

登记团队成员、配置其资源范围与有效期，能够停用访问并追踪权限变更。

### 操作链路

登记邀请 未启用 → 正式版验证接受后激活 → 按人修改范围和期限 → 停用并撤销访问 → 受控恢复并重新校验

### 模块映射

来源模块中的本机行为和示例参数不是生产回执。

| 需求号 | 模块 | 控件 | 原型行为 |
| --- | --- | --- | --- |
| OP-M08-01 | 搜索和指标 | 姓名或角色；有效成员和三类角色数 | 指标按本机active过滤，角色统计不包括所有角色；搜索与列表即时联动。 |
| OP-M08-02 | 邀请成员 | 姓名、角色、资源范围、到期日期 | 保存新成员active=false，提示等待接受验证；没有发送实际邀请邮件或短信。 |
| OP-M08-03 | 修改权限 | 角色、范围及有效期 | 编辑成员并写入本机审计；role可选算法研发、数据标注、运营支持、审核员。 |
| OP-M08-04 | 停用与恢复 | 二次确认 | 切换active；当前没有接受邀请、验证有效期、撤销会话或禁止自身停用的真实约束。 |
| OP-M08-05 | 查看权限变更日志 | 审计弹窗 | 复用本机全局audit，最多100条；展示操作文本和时间，不是独立的完整权限差异日志。 |

### 来源现状与状态参考

来源 S4 页面规格.json。

| 字段 | 名称 | 类型 | 来源约束 |
| --- | --- | --- | --- |
| name | 姓名 | 字符串 | 必填；当前没有邮箱或唯一账号 |
| role | 角色 | 枚举 | 算法研发／数据标注／运营支持／审核员 |
| scope | 资源范围 | 字符串 | 必填，自由文本；未变成可执行的资源规则 |
| expiry | 到期日期 | 日期 | 必填；默认2027-01-31；当前未实现到期自动失效 |
| active | 启用状态 | 布尔 | 新增false；当前可由恢复按钮直接改true |

#### 来源验收条目

- M08-A1 新邀请仅添加未启用记录，界面不宣称邀请已真实发送。
- M08-A2 修改角色、范围与日期后刷新仍保留。
- M08-A3 停用需确认；列表与有效成员数同步更新；取消不改变状态。

#### 生产缺口

- P0 生产必须区分待接受、有效、停用、过期，不能用一个active布尔覆盖邀请生命周期；恢复不得绕过接受验证。
- 资源范围应是可审计的资源ID集合与动作集合，不是自由文本；后端逐请求执行鉴权与到期限制。
- 停用时撤销会话、令牌和共享链接；保护最后一位管理员、禁止非法自授权，记录前后值和操作者ID。

<a id="trace"></a>

## 15 来源追溯与需求覆盖

主页面逐一映射，不合并掉角色差异；跨端共享概念统一到同一逻辑实体和接口。原包未被修改；SHA256用于核对本次输入版本。所有“已验证”“已实现”原文均放在来源区，它们只描述源包，不代表本次执行过真实系统验收。

| 来源 | 压缩包 | SHA256 |
| --- | --- | --- |
| S1 | 声伴儿童端PRD_v3_完整包.zip | f00dc458b49e1c9ff0bef40852bbb477d0451da4138c59a3500808244177ec68 |
| S4 | 声伴协同与运营管理端PRD_20261129.zip | 6e3c19889b89c61dfde5d5fbb812e1cdd2a248e68425e07deb3e45856aae2d64 |
| S2 | 声伴家长端PRD与交互演示_20261129.zip | 3fb8e8d9a3c511f136b8148add4eef389660e4bcbe339fff55756908873f1286 |
| S3 | 声伴康复师端PRD_完整交付_20261129.zip | e8a64646051fb4a6656d2096fc19679266826df554d21435d7747741b22cc3ae |

| 页号 | 名称 | 角色端 | 来源 | 整合需求号 | 接口组 |
| --- | --- | --- | --- | --- | --- |
| A01 | 欢迎引导 | 儿童端 | S1 | REQ-A01 | 复用身份、内容及来源路由服务；本页不新增写接口 |
| A02 | 选择角色 | 儿童端 | S1 | REQ-A02 | API-01 |
| A03 | 创建儿童档案 | 儿童端 | S1 | REQ-A03 | API-03、API-04、API-06 |
| A04 | 监护人授权 | 儿童端 | S1 | REQ-A04 | API-07、API-08 |
| A05 | 初始化完成 | 儿童端 | S1 | REQ-A05 | API-03 |
| B01 | 语音档案入口 | 儿童端 | S1 | REQ-B01 | API-29 |
| B02 | 语音采集计划 | 儿童端 | S1 | REQ-B02 | API-29 |
| B03 | 跟读采集 | 儿童端 | S1 | REQ-B03 | API-17、API-30 |
| B04 | 录音质量检查 | 儿童端 | S1 | REQ-B04 | API-18、API-30、API-31 |
| B05 | 样本确认 | 儿童端 | S1 | REQ-B05 | API-19、API-20、API-31、API-32、API-97 |
| B06 | 模型适配中 | 儿童端 | S1 | REQ-B06 | API-32、API-33、API-34、API-35 |
| C01 | 表达首页·待录音 | 儿童端 | S1 | REQ-C01 | API-15、API-16、API-21 |
| C02 | 正在录音 | 儿童端 | S1 | REQ-C02 | API-17、API-26 |
| C03 | AI识别处理中 | 儿童端 | S1 | REQ-C03 | API-18、API-21、API-22、API-26 |
| C04 | 表达识别确认 | 儿童端 | S1 | REQ-C04 | API-23 |
| C05 | 修改表达内容 | 儿童端 | S1 | REQ-C05 | API-23 |
| C06 | 清晰播报 | 儿童端 | S1 | REQ-C06 | API-24、API-25 |
| D01 | 训练中心 | 儿童端 | S1 | REQ-D01 | API-42、API-43、API-46 |
| D02 | 声母练习 | 儿童端 | S1 | REQ-D02 | API-43、API-44、API-47 |
| D03 | 韵母练习 | 儿童端 | S1 | REQ-D03 | API-44、API-47 |
| D04 | 音节练习 | 儿童端 | S1 | REQ-D04 | API-44、API-47 |
| D05 | 词语练习 | 儿童端 | S1 | REQ-D05 | API-44、API-47 |
| D06 | 发音反馈 | 儿童端 | S1 | REQ-D06 | API-44、API-47 |
| D07 | 训练完成 | 儿童端 | S1 | REQ-D07 | API-45、API-47 |
| D08 | 句子拼一拼 | 儿童端 | S1 | REQ-D08 | API-43、API-44、API-47 |
| E01 | 绘本书架 | 儿童端 | S1 | REQ-E01 | API-46、API-48 |
| E02 | 绘本阅读 | 儿童端 | S1 | REQ-E02 | API-44、API-47、API-48 |
| E03 | 情景对话选择 | 儿童端 | S1 | REQ-E03 | API-46 |
| E04 | 学校情景·表达需求 | 儿童端 | S1 | REQ-E04 | API-43、API-44、API-45、API-47 |
| F01 | 我的伙伴 | 儿童端 | S1 | REQ-F01 | API-42、API-45、API-49 |
| F02 | 伙伴装扮 | 儿童端 | S1 | REQ-F02 | API-49、API-51 |
| F03 | 服饰商店 | 儿童端 | S1 | REQ-F03 | API-49、API-50 |
| F04 | 装扮预览 | 儿童端 | S1 | REQ-F04 | API-49、API-51 |
| F05 | 我的勋章墙 | 儿童端 | S1 | REQ-F05 | API-49 |
| F06 | 勋章详情 | 儿童端 | S1 | REQ-F06 | API-49 |
| G01 | 个人声线建档入口 | 儿童端 | S1 | REQ-G01 | API-07、API-08、API-29、API-74、API-95 |
| G02 | 个人声线采集 | 儿童端 | S1 | REQ-G02 | API-17、API-29、API-30 |
| G03 | 语音评估与预览 | 儿童端 | S1 | REQ-G03 | API-18、API-30、API-31、API-32、API-33、API-95、API-97 |
| G04 | 选择使用的声音 | 儿童端 | S1 | REQ-G04 | API-24、API-36、API-37、API-95 |
| G05 | 搜索与连接设备 | 儿童端 | S1 | REQ-G05 | API-75 |
| G06 | 设备管理 | 儿童端 | S1 | REQ-G06 | API-25、API-76、API-77、API-78 |
| H01 | 家长首页 | 家长端 | S2 | REQ-H01 | API-12、API-42 |
| H02 | 孩子管理 | 家长端 | S2 | REQ-H02 | API-03、API-04、API-05、API-06、API-74 |
| H03 | 音节分析报告 | 家长端 | S2 | REQ-H03 | API-13 |
| H04 | 能力成长趋势 | 家长端 | S2 | REQ-H04 | API-14 |
| H05 | 训练计划 | 家长端 | S2 | REQ-H05 | API-38、API-39、API-40、API-41 |
| H06 | 成长报告 | 家长端 | S2 | REQ-H06 | API-60、API-63、API-64、API-72、API-73、API-96 |
| H07 | 语音档案管理 | 家长端 | S2 | REQ-H07 | API-17、API-18、API-19、API-32、API-33、API-34、API-35、API-74、API-97 |
| H08 | 表达记录 | 家长端 | S2 | REQ-H08 | API-20、API-23、API-27、API-28、API-72、API-73 |
| H09 | 家庭与授权 | 家长端 | S2 | REQ-H09 | API-07、API-08、API-09、API-10、API-11 |
| HMSG | 消息 | 家长端 | S2 | REQ-HMSG | API-71、API-96 |
| HME | 我的 | 家长端 | S2 | REQ-HME | API-01、API-02、API-74、API-94 |
| T01 | 工作台 | 康复师端 | S3 | REQ-T01 | API-12、API-14、API-71 |
| T02 | 儿童档案管理 | 康复师端 | S3 | REQ-T02 | API-03、API-04、API-69 |
| T03 | 评估任务列表 | 康复师端 | S3 | REQ-T03 | API-52、API-54 |
| T04 | 单项能力评估 | 康复师端 | S3 | REQ-T04 | API-17、API-18、API-53、API-54、API-55、API-56 |
| T05 | 语音样本分析 | 康复师端 | S3 | REQ-T05 | API-19、API-20、API-57 |
| T06 | 人工标注与纠错 | 康复师端 | S3 | REQ-T06 | API-20、API-57、API-58、API-59 |
| T07 | 评估报告 | 康复师端 | S3 | REQ-T07 | API-14、API-56、API-60、API-61、API-62、API-63、API-96 |
| T08 | 康复训练计划 | 康复师端 | S3 | REQ-T08 | API-38、API-39、API-40、API-46 |
| K01 | 数据总览 | 协同管理端 | S4 | REQ-K01 | API-68 |
| K02 | 用户详情与个体模型 | 协同管理端 | S4 | REQ-K02 | API-03、API-04、API-35、API-60、API-96 |
| K03 | 训练计划管理 | 协同管理端 | S4 | REQ-K03 | API-38、API-39、API-41、API-65、API-66、API-67 |
| K04 | 趋势分析 | 协同管理端 | S4 | REQ-K04 | API-68、API-72、API-73 |
| K05 | 团队协同 | 协同管理端 | S4 | REQ-K05 | API-69、API-70、API-94 |
| M01 | 模型总览 | 运营管理端 | S4 | REQ-M01 | API-82、API-89 |
| M02 | 模型版本管理 | 运营管理端 | S4 | REQ-M02 | API-84、API-85 |
| M03 | 训练任务 | 运营管理端 | S4 | REQ-M03 | API-81、API-82、API-83 |
| M04 | 数据集管理 | 运营管理端 | S4 | REQ-M04 | API-59、API-79、API-80 |
| M05 | 服务与识别监控 | 运营管理端 | S4 | REQ-M05 | API-89、API-90 |
| M06 | 模型发布与审核 | 运营管理端 | S4 | REQ-M06 | API-85、API-86、API-87、API-88 |
| M07 | 运行日志 | 运营管理端 | S4 | REQ-M07 | API-72、API-73、API-91 |
| M08 | 权限与成员 | 运营管理端 | S4 | REQ-M08 | API-01、API-02、API-11、API-92、API-93、API-94 |

### 不重新引入的内容

删除的A01-S1功能预览、A01-S2手机号监护登录补充方案、C01-S2独立添加短语页、D01-S1选择训练模块页、E02-S1翻页规格页、E02-S2阅读小任务页不纳入有效页面。主要表达情况字段不恢复；欢迎介绍静态；全端无体验设置/身份模拟切换；设备单栏统一声伴品牌。第06章允许的D01训练时长与休息设置属于业务设置，不是动效调试菜单。

### 文件使用与恢复

这是独立生成的整合文档，不覆盖四份原始PRD或项目代码。使用支持表格的 Markdown 阅读器或编辑器查看正文与目录，并使用编辑器搜索、图片查看和打印功能；本文不包含网络、麦克风或设备调用脚本。修改后以新的整合版本另存，并保留本次来源哈希；恢复原要求直接查源包，无需回滚应用。

声伴全端整合开发 PRD V1.0 · 2026年11月29日原始材料保留 本文不代表产品功能已完成
