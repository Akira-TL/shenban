# 合成演示运营查看员

## 准备登录凭证

在项目根目录运行准备命令。

```bash
bash scripts/product/demo/ops.sh --synthetic-only
```

入口使用已准备的 `outputs/family-demo/dec04-showcase/product.sqlite3`。它先核对实例私有路径、合成清单、资料库来源及演示有效期，再创建独立的「声伴合成运营演示机构」。初始化管理员邀请一位政策管理员，接受后由该管理员安装合成只读政策。查看员通过实际邀请、签发合成身份匹配证明和接受获得有效机构成员资格。

命令成功时输出一次性登录凭证的文件路径。文件为 `outputs/family-demo/dec04-showcase/private/ops.credential`，权限为 `0600`，有效期为 5 分钟。请从私有文件取用凭证，在既有本机演示服务的账号页登录。凭证使用后或到期时，可在演示有效期内重新执行同一命令签发。准备记录保存在实例的私有目录，重跑复用既有机构和成员，并重验当前政策。成员期限取原演示截止时间和本次准备后两天的较早者。

## 运营范围

查看员使用本机研究身份和运营支持角色，唯一资源是专用合成机构本身，动作是 `ops.models.read` 与 `ops.monitoring.read`。两个动作均使用现有运营鉴权核对成员资格与接受证据。 [合成政策](../../src/shenban/product/organizations/fixtures/models.py)

登录后可从账号页打开 `/ops`，再进入 `/ops/model-versions` 查看仓库现有的成人普通话研究报告。版本比较沿用原报告的评测范围。监控页按现有本机研究分支显示数据未知或暂未接入。服务启停由现有演示入口负责。 [演示服务](demo-access.md) · [模型运营契约](model-operations.md)
