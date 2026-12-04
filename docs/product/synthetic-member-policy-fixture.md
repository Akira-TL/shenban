# 显式合成机构角色政策测试准备

## 用途和默认边界

本能力为05号后续真实数据动作提供本机测试准备，对应整合需求第03章的角色门禁。它只为指定的合成机构设置可分配动作上限，不是正式政策批准，也不是新的网页特权接口。

未显式安装时，既有政策保持原值：`admin`仅有`members.read`、`members.invite`、`members.update`、`audit.read`；其余八个可分配角色动作仍为空。安装不修改任何已有成员的动作、资源、角色、状态或有效期，不创建或启用儿童对象授权。

| 角色 | 本准备入口允许显式配置的动作 |
| --- | --- |
| `therapist` | `report.read`、`plan.read`、`plan.write`、`progress.read`、`audio.read`、`assessment.write`、`collaboration.read`、`collaboration.write` 的明确子集 |
| `teacher`、`collaborator` | `report.read`、`plan.read`、`progress.read`、`collaboration.read`、`collaboration.write` 的明确子集 |
| `admin` | 始终只有原四个成员和审计动作，不能添加数据动作 |
| `algorithm`、`annotator`、`support`、`reviewer`、`release_executor` | 本次始终为空 |

安装之后，动作为空的既有成员仍为空。资料准备者须通过实际邀请及接受，或API-93明确分配成员动作；读取儿童资料还须通过父智能体继续实现的对象授权、用途、期限和资源交集。机构根ID不是所有儿童的通配资源。

协同事项的两个动作由安装者逐项配置。申请读取事项须有 `collaboration.read`，建单和变更还须有 `collaboration.write`。对每名儿童和可分配负责人，事项服务继续核对现有的儿童资料访问授权。

## 受控安装者

入口只允许`allow_synthetic_data=True`，且请求`enabled=True`。每次安装、幂等恢复和公开历史读取都重新核对指定操作者：身份有效，提供方为`local_research`；指定机构的当前有效`admin`资格；机构根资源；`members.update`；真实来源为`synthetic`；已通过邀请接受并拥有可核验的启用证据。

实现复用已持有的`IdentityStore`、`read_member`及`require_activation`。初始管理员初始化记录不能单独满足此安装入口的“已接受”要求；可先通过既有四动作邀请并接受另一名管理员，再指定该账号安装。仅有全局管理员标签、待接受记录、已失权或到期成员、其他机构、正式来源及关闭合成模式均不能安装。

不接受客户端提供的`approvalRef`或`approvedAt`；结果始终`provisional=True`、`dataOrigin="synthetic"`，正式批准引用和批准时间均为空。

## 强类型函数

请求与返回类型位于`shenban.product.organizations.fixtures.models`，公开函数位于`shenban.product.organizations.fixtures.service`。

```python
from uuid import UUID

from shenban.product.organizations.fixtures.models import SyntheticMemberPolicyRequest
from shenban.product.organizations.fixtures.service import install_synthetic_member_policy

request = SyntheticMemberPolicyRequest(
    actor_id=UUID(actor_id),
    org_id=UUID(org_id),
    operation_id=UUID(operation_id),
    expected_revision=0,
    enabled=True,
    therapist_actions=("report.read", "plan.read", "plan.write", "progress.read", "audio.read"),
    teacher_actions=("report.read", "plan.read", "progress.read"),
    collaborator_actions=("report.read", "plan.read", "progress.read"),
)
snapshot = install_synthetic_member_policy(settings, request, clock=clock)
```

这是可信本机资料准备入口，指定账号标识不构成网页认证方式，不接受会话凭证。测试调用须在外层数据库事务之外进行，使身份存储及准备表的初始化先于写事务。可在真实`TestClient`用例中用它准备政策，然后继续通过公开邀请、接受及成员变更接口建立实际成员动作。

`read_synthetic_member_policy(settings, actor_id, org_id, revision=None, clock=...)`读取当前快照；指定正整数`revision`读取历史事实。首次未安装返回`None`，对应比较版本0；第一次安装必须`expected_revision=0`，结果版本1。

返回`SyntheticPolicySnapshot`包含`installation`、规范化的强类型请求及完整临时`MemberPolicy`。`installation`只有操作者、机构、操作、政策版本、修订、安装时间、来源和临时标志，不含姓名或秘密。

## 幂等、版本及持久化

`operationId`必须是UUID，并自动生成`policyVersion="synthetic-member-fixture-{operationId}"`，不能复用版本重写内容。请求中的动作排序并去重后参与幂等判断。同一操作同一内容返回原快照；同标识异内容返回409及`IDEMPOTENCY_MISMATCH`。

新操作必须通过`expectedRevision`比较并交换，冲突返回409及`REVISION_CONFLICT`和当前修订。写事务串行核对当前资格、插入历史、更新当前指针并追加最小审计。重复请求不增加修订或审计；旧操作重试返回旧事实，不回退当前政策。

`product_synthetic_member_policy_history`保存每版请求、政策及操作者与操作绑定，更新和删除均由数据库触发器拒绝，修订只能连续追加。`product_synthetic_member_policy_current`只允许首次版本1及逐次递增，不允许删除或回退；指针通过外键引用历史。读取还核对载荷、机构来源、操作和修订绑定，损坏返回503，不静默恢复成默认政策。

审计动作是`synthetic_member_policy.installed`，资源类型为`member_policy`，资源ID为指定机构；只记录`policyVersion`、`rules`字段名及修订、操作者、操作请求标识和时间，不写完整政策或自由正文。

`MemberInvitationAuthority`在构造时初始化准备表；`context`和分配上限检查只读当前政策，不重新构造身份存储或执行模式初始化，因此能在既有`BEGIN IMMEDIATE`事务中使用。政策变化后，旧上下文不能继续分配已移除的动作。旧邀请和已提交成员变更的政策事实均保留；旧的待接受邀请可能依既有版本核验规则要求重新邀请。

## 本机命令

参数只含数据库路径、操作者、机构、操作标识、比较版本和明确动作，无凭证参数。必须显式提供`--allow-synthetic-data`。

```sh
uv run --no-cache --offline --frozen --no-sync -m shenban.product.organizations.fixtures \
  --database outputs/product/state.sqlite3 \
  --allow-synthetic-data \
  --actor-id "$accepted_admin_id" \
  --org-id "$synthetic_org_id" \
  --operation-id "$policy_operation_id" \
  --expected-revision 0 \
  --therapist-action report.read \
  --therapist-action plan.read \
  --therapist-action plan.write \
  --therapist-action progress.read \
  --therapist-action audio.read \
  --teacher-action report.read \
  --teacher-action plan.read \
  --teacher-action progress.read \
  --collaborator-action report.read
```

成功时标准输出只有`SyntheticPolicyInstallation`的安全JSON元数据。失败返回非零状态，标准错误为安全错误信息；不输出凭证或身份匹配证据。未添加Web安装接口。

2026-12-04，实际命令为合成康复师和协同成员分别配置事项读取与写入，为教师仅配置读取。两次执行返回同一安装修订，随后从成员邀请上下文读到了各自的确切动作。[命令回归](../../logs/collaboration-task-policy-api.log)

## 文件与实现者自测

写入范围仅为邀请`policy.py`、`organizations/fixtures/`内6个源文件、`tests/product/organizations/test_synthetic_policy.py`及本文。没有修改对象授权、审计、应用装配、前端或其他既有测试。

红灯：`logs/synthetic-member-policy-red.log`先记录准备入口不存在；再通过实际安装及替换政策复现旧上下文错误地允许原音动作。绿灯记录位于`logs/synthetic-member-policy-green.log`。

新增11项用例使用真实临时SQLite、会话Cookie、邀请、身份匹配证据、接受与API-93，覆盖默认不变、显式持久安装、旧成员动作不自动变化、真实分配、教师原音和其他角色越权拒绝、幂等和版本冲突、历史及最小审计、并发、真实CLI、资格与来源拒绝、当前及历史不可变保护。正式来源和错误启用引用只作为单列受控失败注入，没有用数据库改写制造业务成功。

既有成员变更仅回归默认政策相关三项：其他角色零默认动作、自身扩权拒绝、最后管理员保护。未重复全项目测试。

本轮11项新增用例及3项相关回归共14项通过；随后补强的两项检查再次通过，确认失权或到期后不能使用原已安装操作的幂等恢复。Ruff、严格mypy、格式及代码约束检查通过，最大文件438行，最长120列。

定向执行命令：

```sh
uv run --no-cache --offline --frozen --no-sync -m unittest \
  tests.product.organizations.test_synthetic_policy \
  tests.product.organizations.test_member_mutations.MemberMutationTests.test_approved_role_change_uses_shared_policy_and_zero_default_actions_for_other_roles \
  tests.product.organizations.test_member_mutations.MemberMutationTests.test_self_expansion_and_mixed_suspension_cannot_use_the_reduction_path \
  tests.product.organizations.test_member_mutations.MemberMutationTests.test_last_administrator_is_protected_after_other_member_loses_management_actions_or_resources -v
```

另对本次8个源文件执行Ruff、严格mypy、格式、单文件少于450行及120列检查。此为普通实现者自测，未启动独立验收智能体，未操作Git、服务或浏览器。

正式身份、机构政策和真实儿童对象授权仍需分别完成对应接入与验收；本机临时政策不代替这些条件，也不关闭05、57、61号或全量目标。
