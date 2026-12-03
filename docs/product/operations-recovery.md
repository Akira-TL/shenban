# 部署、加密备份与删除重放

本入口面向获准的 Linux 单实例合成资料环境。当前删除重放机制覆盖本机 SQLite 资料库、登记的原音与头像、内容媒体、本机个人适配产物及应用内保存的附件。正式儿童资料和依赖外部设备、声线、数据集、训练或模型部署的恢复需要对应处置服务和验收。当前入口会拒绝备份已发现的上述未覆盖依赖。

## 配置与服务

由专用非管理员账号准备权限为 `0600` 的 JSON 配置，所有目录和文件使用实际绝对路径。配置字段名以 `Configuration`、`Service`、`Locations`、`Capacity` 和 `BackupPolicy` 为准。审批包含可核对的引用、批准时间和到期时间。运行账号、地区、发布批次、依赖锁、盘上加密存储、留存政策和允许的业务页面均须明确配置。容量方案须明确目标用户、并发、行数、持续时间、预算、分位延迟、失败率、可用性、恢复点目标（Recovery Point Objective, RPO）及恢复时间目标（Recovery Time Objective, RTO）。`profile` 输出批准目标，供后续记录同一套配置下的实测数值。[配置模型](../../src/shenban/product/operations_recovery/config.py)

在批准的发布目录预置与 `uv.lock` 对应的 `.venv` 和接口、模型依赖，准备已构建的前端、批准的离线模型缓存、TLS 证书和私有密钥。维护脚本使用 `uv` 离线启动，依赖安装、模型下载和构建由发布环节完成。产品资料目录、独立删除清单目录、运行记录、`logs/`、加密临时目录、加密备份目录、恢复目录和 GnuPG 目录分别由运行账号掌管。私有目录使用 `0700`，私有文件使用 `0600`。资料库和删除清单在部署前由现有产品初始化流程绑定。[既有删除清单机制](deletion-requests.md#独立删除清单)

```bash
bash scripts/product/operations/service.sh profile --config /absolute/ops.json
bash scripts/product/operations/service.sh start --config /absolute/ops.json
bash scripts/product/operations/service.sh status --config /absolute/ops.json
bash scripts/product/operations/service.sh stop --config /absolute/ops.json
```

服务子进程核对现有资料库与独立清单，在资料目录离线时调用既有应用工厂完成本次发布的初始化，再监听已批准端口的回环 HTTPS。进程只开放 `/api/v1/`、`/health`、`/assets/` 和配置中列出的产品页面。`listening` 来自应用启动完成及实际监听回执。性能、模型可用性和外部服务状态仍由各自证据判断。服务启停记录核对进程编号、启动时刻和本次启动标识，使用 Linux 进程文件描述符发送正常终止信号。超过关闭窗口时返回 `stopping`，继续核对退出后再启动备份。[服务入口](../../scripts/product/operations/service.sh) · [后台控制](../../src/shenban/product/operations_recovery/supervisor.py)

受控部署显式以产品模式挂载接口。缺少产品表达构建时，产品表达入口返回不可用。研究上传、成人研究示例和研究页面由本机研究模式单独提供。

同一权威删除清单只运行一个获准的维护入口服务实例。进程、备份和恢复共享清单文件上的排他锁，资料库同时沿用现有存储租约。切换到本入口前停止旧的调试入口及直接使用该资料库的工作进程。运维过程需要支持这些本地文件锁的获准存储。跨主机多实例的协调与切换需要部署平台另行确认。

## 加密备份

将批准的 GnuPG 可执行文件、私有密钥环、接收密钥指纹与签名密钥指纹写入配置。传入完整的实际操作密钥指纹，如使用子密钥则配置确切子密钥指纹。由密钥托管流程提供可用的 GnuPG 密钥代理。命令只使用配置密钥环，按确切接收密钥加密，并核对加密和签名回执。归档采用高级加密标准（Advanced Encryption Standard, AES）的 256 位配置和完整性保护，签名使用 SHA-256 摘要。恢复阶段同时验证解密密钥、完整性与签名。归档清单与业务资料共同加密签名。明文中间文件只位于批准的加密暂存卷的私有临时空间。加密完成并再次核对删除清单后，才发布单个 `.gpg` 文件。[加密与验签入口](../../src/shenban/product/operations_recovery/crypto.py)

```bash
bash scripts/product/operations/backup.sh --config /absolute/ops.json
```

停止服务及相关写入进程后创建备份。本入口使用既有 SQLite 快照和媒体复制逻辑，将资料库和登记媒体放在同一备份内，保存独立删除清单的沿革、已应用序号和最后一条申请编号。独立删除清单持续维护在原受控位置。备份回执记录实际加密文件名、大小、创建时间、留存截止和删除清单位置。备份保留期届满后禁止还原，存量加密归档的清理按已批准留存政策由运维执行。[备份入口](../../scripts/product/operations/backup.sh)

## 隔离恢复

恢复前从独立受控的清单管理渠道取得本次有效批准和最新检查点，并保存为运行账号拥有的 `0600` JSON 文件。检查点包含 `approval` 及 `position`。`position` 指定 `lineage`、`sequence` 和 `lastEventId`，序号为零时最后一项为 `null`。必须使用持续维护的权威清单与其单独批准的检查点。备份里的旧位置只描述当时的数据库状态。

```bash
bash scripts/product/operations/restore.sh --config /absolute/ops.json \
  --checkpoint /absolute/erasure-checkpoint.json --backup-id "$backup_id" --target "$restore_name"
```

恢复在独立目录内先核对权威清单，再验证密文与签名、限制归档大小和成员数并安全解包。录音按登记核对后绑定新文件标识，随后调用既有删除清单重放。全部旧会话和未用的一次性登录凭证失效。恢复库通过清单位置、数据库完整性和外键核验后，才发布到新目录。恢复回执保留备份标识、恢复前后清单位置以及实际重放项数。原服务资料库与原密文保留。失败时可修复权限、密钥、容量或删除清单条件，再从同一密文尝试。正式切换需要单独批准的配置，指向发布后的新资料库和同一权威删除清单，更换后续恢复输出目录，并重验业务及授权。[恢复入口](../../scripts/product/operations/restore.sh) · [备份与恢复服务](../../src/shenban/product/operations_recovery/backup.py)

## 还需取得的证据

第 64、66、75 号继续确认正式部署平台和地区、预算与容量、正式资料的留存和外部副本责任、签名及解密密钥托管、外部资源的删除重放，以及独立实测。以后在获准环境记录发布版本、有效采购与审批引用、实际账号和环境、数据量、并发及时长、原始延迟分布和错误记录，同时记录从故障到业务恢复的完整时间与最新可恢复数据位置。容量结果、服务目标达标和灾备验收由这些实际记录判定。[64 号议题](../../.scratch/all-end-integration/issues/64-operations-recovery.md) · [75 号议题](../../.scratch/all-end-integration/issues/75-capacity-evidence.md)
