# dec04-showcase 康复师演示观察题

本轮用户授权为 `dec04-showcase` 准备原创非临床演示题，用于合成儿童的评估界面和任务流程。三套分别对应 `articulation`、`expression_social` 和 `reassessment`，各三题。题目围绕日常情境，记录实际话语、动作、使用的提示或未观察到回答等事实。操作者逐题填写观察即可提交和完成，无需录音。完成只表示题目观察已保存。工程演示量表的计分字段为空，完成回执保留空评分和空 `reportDraftId`。[原创题目](../content/demo/v1/assessments/questions.json) · [现有评估契约](assessment-tasks.md)

三套第一版已在 `dec04-showcase` 发布。本次工程审阅登记在合成主监护操作身份下，与题目编写主体分开。许可有效至北京时间 2026 年 12 月 5 日 00:00，覆盖 12 月 4 日联测。

## 导入和工程审阅

脚本只选择 `outputs/family-demo/dec04-showcase/product.sqlite3`，并要求 `--synthetic-only`。发布前核对实例目录和数据库的实际路径、当前系统账号所有权、私有权限、合成儿童、合成身份和目录来源。演示目录使用 `0700`，资料库使用 `0600`。脚本读取原创题目，使用 `engineering_demonstration` 许可生成版本清单和相符的独立工程审核文书，交由现有 `LocalAssessmentScalePublisher` 发布。

发布者在独立核对题目和演示范围后，使用该实例已登记的合成工程操作账号标识填写 `--reviewed-by`，并提供实际审核时间与获准演示截止时间。内容编写主体标记为项目原创演示编写身份。`--confirm-engineering-review` 由完成独立工程审核的发布者提供。审核人须与编写主体不同。时间使用带时区的完整格式。重试同一已批准版本时沿用原审核参数。素材变化使用新的内容版本号。

```bash
bash scripts/product/demo/assessments.sh --synthetic-only \
  --confirm-engineering-review --reviewed-by "$reviewer_id" \
  --reviewed-at "$reviewed_at" --expires-at "$expires_at"
```

发布后，康复师在 `/therapist/assessments` 按当前儿童和类型读取可用版本，选择标题含「合成演示」的量表。逐题页面沿用 `/therapist/assessments/task`。目录接口仍为 `GET /api/v1/assessments/scales?childId=…`，机构权限及监护人 `assessment.write` 授权由现有服务核对。演示适龄字段仅用于合成档案筛选。正式量表、临床资质、评分有效性和报告许可继续按 69、76 号议题验收。[发布脚本](../../scripts/product/demo/assessments.sh)

## 12 月 4 日录音联测任务

「合成小星」的「日常构音观察（合成演示）」已开到第一题，康复师可从评估列表续评。任务中的文字、录音和结果由联测参与者填写。本次必要服务录音许可签至北京时间 12 月 4 日 21:00，处理仍依赖实际 ClamAV。命令通过现有评估服务创建及开展任务，并签发当前儿童、康复师和用途的本机许可。重复执行复用原任务，已暂停或结束的任务由康复师在页面处理。

```bash
bash scripts/product/family-demo/demo.sh prepare-assessment-recording \
  --run dec04-showcase --synthetic-only
```
