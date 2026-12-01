# 本机虚构收件人的机构邀请核验

本入口仅为已有本机虚构收件账号与指定机构邀请签发临时身份核验证据，供本机邀请接受流程使用。它不能替代正式身份核验或邮件、短信等正式渠道，不创建账号、不投递邀请，也不直接启用成员。邀请创建与正式渠道边界见[机构邀请说明](member-invitations.md)。

## 调用条件与入口

先准备同一数据库中的有效本机测试账号及发给该账号的待接受虚构机构邀请。虚构联系方式沿用 `local_research:<账号UUID>`。本机签发函数负责全部业务验证；后端会拒绝真实来源、非本机账号、错误收件人、儿童受限角色，以及失效或过期的邀请。

环境必须已经明确启用 `SHENBAN_ALLOW_SYNTHETIC_DATA=1`，并同时传入 `--synthetic-only`。命令读取原有 `ProductSettings`，保留 `SHENBAN_PRODUCT_DATABASE` 等环境配置，不自行打开虚构资料模式或修改正式配置。没有显式开启时直接拒绝签发。

在已启用虚构资料的本机环境中，将下例两个标识替换为已有账号与邀请的 UUID。输出目录必须已存在，输出文件必须尚不存在：

```sh
bash scripts/product/invitation-proof.sh \
  --synthetic-only \
  --user-id '替换为已有本机收件账号UUID' \
  --invitation-id '替换为已有机构邀请UUID' \
  --output outputs/product/private-invitation-proof.json
```

也可通过项目环境执行 `python -m shenban.product.organizations.invitations`，四个参数全部必填。脚本定位项目根目录，以 `uv run --no-cache --offline --frozen --no-sync python -m` 执行，不启停服务，不安装依赖或运行外部投递。从其他目录调用脚本时使用脚本绝对路径；相对数据库与输出路径均按项目根目录解释。

## 私有文件与消费

命令先以 `O_EXCL` 排他创建输出文件并固定为 `0600`，随后调用现有签发函数。已有文件和输出位置的符号链接均拒绝覆盖，不自动创建目录。

成功返回码为 `0`。完整 JSON 只写入私有文件，使用模型原有字段别名，包含 `invitationId`、`userId`、敏感的 `identityProofRef`、`validUntil` 及固定为 `synthetic` 的 `dataOrigin`。终端只显示账号、邀请标识、文件位置与实际到期时间，不打印证据引用、邀请令牌或完整 JSON，也不自行指定或延长有效期。

私有文件仅交给同一测试账号的本机接受流程。该流程仍须通过实际接受接口，证据签发成功不代表邀请已接受或成员已生效。证据文件和邀请令牌不进入 Git、通用日志、截图或命令行参数；完成消费后清理本次私有文件。删除临时文件不撤销或抹除业务记录。

## 失败与结果核对

参数、环境、文件或签发失败时返回 `2`，中断时返回 `130`。错误使用安全中文，不回显输入值、密钥或异常堆栈。

预留失败时不调用签发函数。签发或写入失败时，只清理仍属于本次预留的文件；输出路径若已被替换，不删除现有文件。无法清理时会提示核对受控目录中的本次残留文件。

数据库签发与私有文件写入不是同一事务。中断、存储错误或其他未知结果都须沿原邀请核对状态及本次输出文件，不能据失败退出断定数据库没有签发，更不能据此宣称接受已回滚。正式渠道、实际接受事务与页面验收仍分别验证。

## 静态检查

```sh
uv run --no-cache --offline --frozen --no-sync ruff check \
  src/shenban/product/organizations/invitations/__main__.py
uv run --no-cache --offline --frozen --no-sync ruff format --check \
  src/shenban/product/organizations/invitations/__main__.py
bash -n scripts/product/invitation-proof.sh
```

2026-12-01：完整严格类型、Ruff及Shell语法检查通过。`logs/invitation-proof-cli-verification.log`记录实际命令签发、0600权限、终端不输出证据、拒绝覆盖、错收件人拒绝和失败文件清理；原私有文件随后被实际接受接口使用，接收人真实成员数量为1，文件消费后清理。

这些验证使用临时虚构资料和真实本机命令及应用接口，不构造签发成功结果；不证明正式身份、真实消息投递或M08浏览器流程已完成。
