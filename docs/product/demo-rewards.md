# 合成演示奖励

策略 `synthetic-demo-rewards-v2` 仅适用于合成儿童档案。六张二维素材与规则一同交付。`approvalRef` 记录本次合成演示规则的授权标识，六张素材共用同一演示授权标识 `licenseRef`。规则和价格有效至北京时间 2027 年 1 月 1 日零时。

## 放入私有演示实例

从项目根目录运行下列命令。`instance` 指向项目 `outputs/` 下已建立的演示实例，目录归当前用户所有，权限为 `0700`。

```sh
instance=outputs/product/demo-v1
scripts/product/demo/rewards.sh --synthetic-only "$instance"
```

脚本使用服务端的奖励规则模型和素材读取器检查交付，将策略和素材写入实例的 `rewards/`。策略和素材文件权限为 `0600`。检查通过后一次性发布目录，并打印 `SHENBAN_REWARD_APPROVALS_PATH` 和 `SHENBAN_REWARD_ASSETS_DIR` 的设置值。已有奖励目录的实例继续沿用原规则。

在该私有实例的服务配置中使用脚本输出的路径，同时设置 `SHENBAN_ALLOW_SYNTHETIC_DATA=1` 并指向该实例的合成数据库。默认奖励关联本次已发布的「日常词语（演示）」版本 `e50bbe21-a9f2-5231-867f-51623873ad6a`。若本实例发布了后续词语课程版本，可将其实际 `versionId` 作为最后一个参数传入。复制时会为该课程派生独立的规则版本并写入私有实例。

## 按实际完成事件结算

获准版本的每个实际训练完成事件入账 3 颗星星及 1 点成长值，每个家庭本地日最多发放两次。伙伴小帽、暖暖围巾和伙伴背景分别耗费 1、2、3 颗实际到账的星星。装扮分属头部、颈部及背景三个部位。

实际成长值达到 2 时升到「一起练习」，并取得暖暖围巾。暖暖围巾也可通过商店兑换，两条路径共用同一个拥有清单。

`dec04-showcase` 已装入本次第二版规则。升级展示需在联测中从实际完成记录取得成长值。

首次训练勋章需要一个已持久化的训练完成事件。第二枚勋章检查证据窗口内的历史最长连续训练天数，达到连续两个家庭本地日期即可解锁。结算读取实际事件与账本。兑换和庆祝继续走服务端的版本校验与去重。

伙伴入口为 `/companion`，商店为 `/companion/shop`，勋章墙为 `/companion/badges`。打开伙伴页并结算已同步的训练，可查看实际余额、勋章和装扮。服务端沿用 `mount_rewards`，通过 `POST /api/v1/children/{childId}/rewards/sync` 结算，兑换走 `POST /api/v1/children/{childId}/exchanges`。[现有伙伴和训练链路](child-practice-and-growth.md)
