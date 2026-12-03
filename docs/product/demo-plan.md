# 合成演示训练安排

计划用于 2026 年 12 月 4 日联测。在虚构儿童的家庭当地日安排一项「日常词语跟读」，预计 5 分钟，绑定已发布词语版本 `e50bbe21-a9f2-5231-867f-51623873ad6a`。实际训练时长和完成结果由参与者提交练习后产生。[演示内容版本](demo-content.md)

## 登记及发布

使用已准备的 `outputs/family-demo/dec04-showcase/product.sqlite3`。脚本读取同一实例的私有 `access.json` 确定目标，检查合成资料来源，并为现有监护账号使用临时会话。训练计划服务在写入时核对当前主监护关系、必要服务同意和发布内容。命令在该家庭当地的 12 月 3 日或 12 月 4 日执行。

```sh
scripts/product/demo/plan.sh --synthetic-only --run dec04-showcase \
  --date 2026-12-04 --publish
```

终端先显示已保存的草稿与服务端发布预览。核对儿童、覆盖日期、训练内容和预计分钟后，输入「发布」确认本次预览。只登记草稿并查看预览时省略 `--publish`。相同实例、儿童、日期和课件版本复用原草稿操作。该草稿已有发布记录时读回原回执。草稿发生其他修改时，从家长训练计划页核对最新状态。

发布由现有服务按本次预览的 `expectedRevision`、`effectiveAt` 和 `previewHash` 重验。提交成功后产生实际计划版本、排程实例及待投递事件。发布回执包含 `planVersionId`、`deliveryId` 和 `scheduledCount`。服务按既有规则替换生效日及之后尚未开始的旧安排。站内送达由通知后台处理，儿童签收来自实际绑定会话。

## 页面与接口

家长可在 `/parent/training` 查看草稿和发布版本，在 `/parent` 查看家庭当日已生效的任务与统计。儿童从 `/training` 进入实际排程。家庭当日有生效任务时，训练完成率按真实完成事件和有效任务计算。报告和能力指标依各自的独立数据来源。

应用沿用 `mount_plans`、`mount_training_tasks` 和计划投递接口。脚本本地复用 `Plans.create`、`Publications.preview` 与 `Publications.publish`。这些方法对应 API-38 和 API-40。D01 和 H01 仍使用 API-42 和 API-12 读取实际数据。[草稿与发布契约](training-plans.md#发布排程和签收) · [家长概览口径](parent-overview.md)
