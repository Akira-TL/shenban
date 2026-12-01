# 家庭监护关系只读分页

本接口是06号及H09家庭列表的读取基础，依据完整执行规格、06号议题和现有`guardian_children`记录。只读取已存在的关系，不邀请、不发送消息、不接受邀请、不撤销关系，也不改变儿童归属或账号角色。正式共同监护政策与身份渠道尚未完成，不因本接口通过而宣称06号整体完成。

## 对外契约

`GET /api/v1/children/{child_id}/family-members`

| 参数             | 规则                                                          |
| ---------------- | ------------------------------------------------------------- |
| `child_id`       | 路径UUID，选择本次要管理的儿童                                |
| `includeHistory` | 默认`false`；只有显式`true`才包含非当前关系                   |
| `limit`          | 默认20，最小1、最大100                                        |
| `cursor`         | 使用上次返回的`meta.nextCursor`；不跨账号、儿童或历史选项复用 |

成功返回`ApiReply[tuple[FamilyMember, ...]]`，包含`meta.requestId`、读取完成后的`meta.serverTime`、`meta.nextCursor`及`meta.hasMore`，并设置`Cache-Control: no-store`。`includeHistory`、`limit`或`cursor`重复出现会返回422，避免不明确的读取选项。

关系对象的14个字段已经固定：

| JSON字段             | 类型及来源                                        |
| -------------------- | ------------------------------------------------- |
| `relationshipId`     | 现有关系标识                                      |
| `childId`            | 该关系所属儿童标识                                |
| `guardianId`         | 关系中的账号标识                                  |
| `displayName`        | 账号当前真实显示名                                |
| `accountStatus`      | 账号当前状态：`active`或`suspended`               |
| `role`               | 关系角色：`primary`或`co_guardian`                |
| `relationshipStatus` | 关系持久状态：`pending`、`verified`或`revoked`    |
| `verifiedAt`         | 真实验证记录时刻，可为空                          |
| `archivedAt`         | 真实归档时刻，可为空                              |
| `revision`           | 现有关系修订，至少1                               |
| `createdAt`          | 现有关系创建时刻                                  |
| `updatedAt`          | 现有关系更新时间                                  |
| `createdBy`          | 现有关系创建者，不据此授予管理权                  |
| `dataOrigin`         | 从当前儿童读取的实际资料来源：`synthetic`或`real` |

不返回`verificationRef`、联系人、凭证、用途证明、原音或其他秘密。账号显示名与状态是本次读取的当前账号事实，不是验证当时的姓名快照。

## 当前与历史

默认只列`status='verified'`、`archived_at IS NULL`、`verified_at`非空且不晚于本次服务端时刻的关系。停用账号的关系若仍满足这些条件，会如实返回`accountStatus='suspended'`，不把账号状态伪装成关系状态。

`includeHistory=true`列出该儿童已有关系行，包含待验证、已撤销、已归档、验证时刻在未来或缺少验证时刻的记录。它表示这些行的当前持久事实，不是完整的逐修订审计历史，也不表示其中每项都有当前有效权限。

顺序为`created_at DESC, relationship_id DESC`。游标保留真实数据库时间值及关系标识作为位置，并绑定当前操作者、儿童和历史选项；每次读取默认只取20条，后续位置只由实际多出的一条记录判断，不回填示例家人或总数。游标不是授权凭证。

## 实时主监护授权

每一页在同一事务内重验真实会话和当前主监护管理事实，再读取本页。复用`grants.ownership.require_owner`：当前身份有效，家庭的`primary_guardian_id`必须指向操作者；对应关系必须为`primary`、`verified`、未归档，且验证时刻已到。儿童本身必须有效，合成资料还需显式启用合成模式。

创建者、全局管理员标签或一项已验证的辅助关系都不能代替主监护资格。关系失效后，即使旧Cookie的账号会话仍有效，也不能继续翻页或借`includeHistory`读取。必要服务用途同意撤回不影响仍有效的主监护人读取并管理家庭关系事实。

无会话或旧会话已撤销返回401；无主监护管理身份按既有规则返回403或404；不存在或不可访问的儿童返回404。游标、分页及参数错误返回422；存储或强类型关系记录暂不可读取时返回503。错误通过既有应用错误处理器禁止缓存，不回显秘密。

## 实现与挂载

独立模块为`src/shenban/product/families/members/`：`models.py`、`paging.py`、`service.py`、`routes.py`及`__init__.py`。服务不初始化或改写家庭关系表，只复用已存在的关系模式及身份存储。

导出入口：

```python
from shenban.product.families.members import mount_family_members

mount_family_members(router, access)
```

签名为`mount_family_members(router: APIRouter, access: ProductAccess) -> None`。主应用在`mount_children`之后挂载，保证既有关系模式已经初始化。首次增加的导入和挂载两行已交父智能体接管；接管后本实现者没有再次修改或还原`app.py`。

## 实现者定向自测

用例位于`tests/product/families/test_members.py`，通过实际`create_app`及其原有主应用挂载调用接口，没有在测试中追加重复路由。身份Cookie、建档及必要服务撤回均使用真实应用接口和临时SQLite，不模拟业务成功。

辅助关系仅由测试中的`synthetic_relation`显式夹具建立，账号名标记为合成，验证引用标记`synthetic-list-fixture-only`。这些记录只验证读取条件与隔离，不代表邀请、接受链路、真实身份或真实共同监护验证已经完成。主监护失权及账号状态变化属于临时数据库中的受控边界资料，不是新实现的关系写接口。

8项应用接口用例已通过：

- 真实主监护关系、14字段最小契约、已保存时间与创建者、禁止缓存及敏感字段排除。
- 当前／历史过滤，区分待验证、已撤销、归档、未来验证、缺验证时刻及停用账号。
- 25条合成辅助关系加真实主监护的20／6分页，同创建时刻下关系标识稳定排序及100条上限。
- 同账号跨儿童、跨账号、历史选项错配、无效及重复参数拒绝。
- 辅助关系创建者、已验证辅助账号及全局管理员均不能冒充主监护人。
- 主监护关系失效后旧有效会话不能继续翻页或读取历史。
- 已退出的旧Cookie及关闭合成资料模式拒绝。
- 真实必要服务同意撤回后仍可读取主监护关系。

红灯记录`logs/family-members-red.log`中的原路由404；绿灯记录`logs/family-members-green.log`中的8项最终结果。

Ruff、6个相关文件的严格mypy及格式检查通过；所有受检文件少于450行且不超过120列，无代码注释、说明性文档字符串或`Any`。最大文件为316行，最长119列。

定向命令：

```sh
uv run --no-cache --offline --frozen --no-sync -m unittest tests.product.families.test_members -v
uv run --no-cache --offline --frozen --no-sync ruff check src/shenban/product/families/members tests/product/families/test_members.py
uv run --no-cache --offline --frozen --no-sync ruff format --check src/shenban/product/families/members tests/product/families/test_members.py
uv run --no-cache --offline --frozen --no-sync mypy --strict src/shenban/product/families/members tests/product/families/test_members.py
```

模块作者未运行全项目测试，未操作Git、服务或浏览器，未覆盖或清理家庭邀请协作者的文件。

2026年12月1日，当前Agent统一重启运行服务后完成真实HTTP及H09浏览器读取、重新核对、焦点和布局验证。运行家庭只有一条真实主监护关系，按实际空态显示其他成员。具体账号、关系、14字段及证据见[家庭列表联动](family-members-page.md)；没有在运行资料中添加测试用共同监护关系。
