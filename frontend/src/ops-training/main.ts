import { sameId } from "../grants/api/primitives.ts";
import { type Dataset, isDataset } from "../ops-datasets/contracts.ts";
import {
  action,
  anchor,
  appendRow,
  confirmAction,
  el,
  errorText,
  facts,
  field,
  isUuid,
  listOf,
  mountWorkspace,
  OperationKeys,
  OpsError,
  panel,
  query,
  select,
  table,
  when,
  type Workspace,
} from "../ops-datasets/shared.ts";
import {
  families,
  isOptions,
  isRun,
  type Profile,
  type Run,
  schedulerLabel,
  statuses,
} from "./contracts.ts";

mountWorkspace("ops.training.read", show);

function show(root: HTMLElement, workspace: Workspace): void {
  const { project, signal, request, message, fail } = workspace;
  const keys = new OperationKeys();
  const params = new URLSearchParams(location.search);
  const relatedParam = params.get("datasetVersionId");
  let related = isUuid(relatedParam) ? relatedParam : null;
  const initialTrain = params.get("trainVersionId");
  const can = (action: string) => project.actions.includes("ops.training." + action);
  const queryProject = (extra: Record<string, string> = {}) => query(project.projectId, extra);
  const runPath = (run: string, tail = "") => `/ops/training-runs/${run}${tail}` + queryProject();
  const list = panel("训练任务");
  const filters = el("form", undefined, "ops-actions");
  const search = el("input");
  search.type = "search";
  search.maxLength = 80;
  const state = select([["", "全部状态"], ...Object.entries(statuses)]);
  const apply = el("button", "筛选", "ops-button");
  apply.type = "submit";
  filters.append(field("名称或任务标识", search), field("任务状态", state), apply);
  list.append(filters);
  const relatedTag = el("p", "", "ops-note");
  if (related) {
    relatedTag.append(
      "当前查看关联数据版本 ",
      related,
      " ",
      action("查看全部任务", () => {
        related = null;
        relatedTag.hidden = true;
        void loadRuns();
      }),
    );
    list.append(relatedTag);
  }
  const result = table(["名称", "模型家族", "任务状态", "调度回执", "进度", "操作"]);
  const empty = el("p", "", "ops-note");
  const loadMore = action("加载更多任务", () => void loadRuns(true));
  loadMore.hidden = true;
  list.append(empty, result.node, loadMore);
  const detail = el("div");
  const creation = el("div");
  root.append(list, detail, creation);

  let current: Run | null = null;
  let cursor: string | null = null;
  let count = 0;
  let listing = 0;
  let viewing = 0;
  let writing = false;

  async function loadRuns(append = false): Promise<void> {
    const generation = ++listing;
    if (!append) {
      cursor = null;
      count = 0;
      result.rows.replaceChildren();
      empty.textContent = "正在读取训练任务…";
    }
    loadMore.disabled = true;
    const extra = {
      q: search.value.trim(),
      ...(state.value ? { status: state.value } : {}),
      ...(related ? { datasetVersionId: related } : {}),
      ...(append && cursor ? { cursor } : {}),
    };
    try {
      const reply = await request(
        "/ops/training-runs" + queryProject(extra),
        (value): value is Run[] => listOf(value, isRun),
      );
      if (signal.aborted || generation !== listing) return;
      for (const run of reply.data) {
        if (!sameId(run.projectId, project.projectId)) continue;
        appendRow(result.rows, [
          run.name,
          families[run.input.modelFamily],
          run.inputsBlocked ? `${statuses[run.status]} · 输入已阻断` : statuses[run.status],
          schedulerLabel(run),
          run.progress === null ? "暂无" : `${run.progress}%`,
          action("查看任务", () => void readRun(run.runId)),
        ]);
        count += 1;
      }
      cursor = reply.cursor;
      loadMore.hidden = !cursor;
      empty.textContent = count ? "" : "当前筛选没有训练任务。";
    } catch (error: unknown) {
      if (!signal.aborted && generation === listing) fail(error);
    } finally {
      if (generation === listing) loadMore.disabled = false;
    }
  }

  async function readRun(runId: string): Promise<void> {
    const generation = ++viewing;
    detail.replaceChildren(el("p", "正在读取任务回执…", "ops-note"));
    current = null;
    try {
      const { data } = await request(runPath(runId), isRun);
      if (signal.aborted || generation !== viewing) return;
      if (!sameId(data.projectId, project.projectId) || !sameId(data.runId, runId))
        throw new OpsError("训练回执与当前项目或任务不符。", 0);
      current = data;
      renderRun();
    } catch (error: unknown) {
      if (!signal.aborted && generation === viewing) fail(error);
    }
  }

  async function operate(
    tail: "/cancel" | "/retry" | "/sync" | "/dispatch",
    run: Run,
    reason: string | null = null,
  ): Promise<void> {
    if (writing || signal.aborted || current !== run) return;
    const generation = viewing;
    const stillViewing = () => !signal.aborted && viewing === generation && current === run;
    writing = true;
    renderRun();
    const actionBody = { expectedRevision: run.revision, reason };
    const simple = tail === "/sync" || tail === "/dispatch";
    try {
      const reply = await request(
        runPath(run.runId, tail),
        isRun,
        simple
          ? { status: tail === "/dispatch" ? 202 : 200 }
          : { status: 202, body: actionBody, key: keys.get(run.runId + tail, actionBody) },
      );
      if (signal.aborted) return;
      const updated = reply.data;
      const matches =
        tail === "/retry"
          ? updated.parentRunId !== null &&
            sameId(updated.parentRunId, run.runId) &&
            !sameId(updated.runId, run.runId)
          : sameId(updated.runId, run.runId) &&
            updated.inputDigest === run.inputDigest &&
            updated.revision >= run.revision;
      if (!sameId(updated.projectId, project.projectId) || !matches)
        throw new OpsError("训练回执与原项目或任务不符。", 0);
      if (!simple) keys.clear();
      if (stillViewing()) {
        current = updated;
        message(
          tail === "/cancel"
            ? "停止指令已记录。任务状态以调度器回执为准。"
            : updated.schedulerHealth === "unknown"
              ? "调度回执尚未核对，请刷新调度状态。"
              : "已读取本次请求的状态。",
        );
      }
      void loadRuns();
    } catch (error: unknown) {
      if (stillViewing()) fail(error);
    } finally {
      writing = false;
      if (!signal.aborted) renderRun();
    }
  }

  function renderRun(): void {
    const run = current;
    if (!run) return;
    const snapshot = run.input;
    const artifact = run.inputsBlocked ? null : run.artifact;
    const box = panel(run.name);
    box.append(
      facts([
        ["任务标识", run.runId],
        ["当前状态", statuses[run.status]],
        ["调度状态", schedulerLabel(run)],
        ...(run.cancellationReason
          ? [
              [
                "停止指令来源",
                run.cancellationReason === "inputs_blocked" ? "输入授权失效" : "人工请求",
              ] as const,
            ]
          : []),
        ["上次回执核对", run.observedAt ? when(run.observedAt) : "暂无"],
        ["模型家族", families[snapshot.modelFamily]],
        ["训练数据版本", snapshot.training.datasetVersionId],
        ["独立选模数据版本", snapshot.evaluationOnly?.datasetVersionId ?? "未指定"],
        ["代码提交", snapshot.codeCommit],
        ["随机种子", String(snapshot.seed)],
        ["运行输入摘要", run.inputDigest],
        ["训练轮次", String(snapshot.parameters.epochs)],
        ["批大小", String(snapshot.parameters.batchSize)],
        ["学习率", String(snapshot.parameters.learningRate)],
        ...(run.errorCode ? [["调度错误码", run.errorCode] as const] : []),
        ...(artifact
          ? [
              ["产物标识", artifact.artifactId] as const,
              ["产物摘要", artifact.artifactHash] as const,
              ["评测报告标识", artifact.evaluationReportId ?? "暂无"] as const,
            ]
          : []),
      ]),
    );
    if (run.progress !== null) {
      const progress = el("progress");
      progress.max = 100;
      progress.value = run.progress;
      progress.setAttribute("aria-label", `调度器报告的进度 ${run.progress}%`);
      box.append(progress, el("p", `调度器报告的进度 ${run.progress}%`));
    }
    if (run.inputsBlocked)
      box.append(
        el(
          "p",
          "数据用途授权撤回、到期或输入失效后，服务会阻断新输入和重试。该任务的相关产物当前不可用。",
          "ops-message",
        ),
      );
    if (run.status === "cancel_requested")
      box.append(
        el("p", "停止指令已记录。后台会继续处理，当前仍在等待调度器确认停止。", "ops-note"),
      );
    if (run.status === "cancelled") box.append(el("p", "调度器回执已确认任务停止。", "ops-note"));
    const actions = el("div", undefined, "ops-actions");
    actions.append(action("刷新调度状态", () => void operate("/sync", run)));
    if (run.parentRunId)
      actions.append(
        anchor("查看父任务", "/ops/training" + queryProject({ runId: run.parentRunId })),
      );
    if (
      can(run.parentRunId ? "retry" : "create") &&
      run.status === "pending_dispatch" &&
      !run.inputsBlocked
    ) {
      actions.append(action("重新提交原调度请求", () => void operate("/dispatch", run)));
    }
    if (can("cancel") && ["pending_dispatch", "queued", "running"].includes(run.status)) {
      actions.append(
        action("请求取消", () =>
          confirmAction(
            "登记停止指令？收到调度器确认后才会显示已取消。",
            (reason) => void operate("/cancel", run, reason),
            "取消原因",
          ),
        ),
      );
    }
    if (can("retry") && ["failed", "cancelled"].includes(run.status) && !run.inputsBlocked) {
      actions.append(
        action(
          "创建重试任务",
          () =>
            confirmAction(
              "重新核对授权并创建新的训练任务？",
              (reason) => void operate("/retry", run, reason),
              "重试原因",
            ),
          true,
        ),
      );
    }
    for (const button of actions.querySelectorAll("button")) button.disabled = writing;
    box.append(actions, el("h2", "调度日志"));
    if (!run.logs.length) box.append(el("p", "暂无已返回的日志事件。", "ops-note"));
    else {
      const log = table(["时间", "事件码"]);
      for (const entry of run.logs) appendRow(log.rows, [when(entry.occurredAt), entry.event]);
      box.append(log.node);
    }
    detail.replaceChildren(box);
  }

  async function datasets(split: "train" | "validation"): Promise<Dataset[]> {
    const options: Dataset[] = [];
    let next: string | null = null;
    const cursors = new Set<string>();
    do {
      const result: { readonly data: Dataset[]; readonly cursor: string | null } = await request(
        "/ops/datasets" + queryProject({ split, limit: "100", ...(next ? { cursor: next } : {}) }),
        (value): value is Dataset[] => listOf(value, isDataset),
      );
      options.push(
        ...result.data.filter(
          (item) =>
            item.projectId === project.projectId &&
            item.split === split &&
            item.status === "frozen" &&
            item.availability === "available",
        ),
      );
      next = result.cursor;
      if (!next || cursors.has(next)) break;
      cursors.add(next);
    } while (!signal.aborted);
    return options;
  }

  function numeric(min: string, step = "1"): HTMLInputElement {
    const node = el("input");
    node.type = "number";
    node.min = min;
    node.step = step;
    node.required = true;
    return node;
  }

  async function showCreation(): Promise<void> {
    if (!can("create")) return;
    const box = panel("新建训练任务");
    const note = el("p", "正在核对调度和冻结版本…", "ops-note");
    box.append(note);
    creation.replaceChildren(box);
    try {
      const { data: options } = await request("/ops/training-options" + queryProject(), isOptions);
      if (signal.aborted) return;
      const firstProfile = options.profiles[0];
      if (!options.schedulerConfigured || !firstProfile) {
        note.textContent = !options.schedulerConfigured
          ? "调度服务或训练数据读取凭据尚未配置。"
          : "项目暂无获准运行的训练配置。";
        return;
      }
      const [training, validation] = await Promise.all([
        datasets("train"),
        options.evaluationInputConfigured ? datasets("validation") : [],
      ]);
      if (signal.aborted) return;
      if (!training.length) {
        note.textContent = "没有当前授权内可用的冻结训练集。";
        box.append(anchor("打开数据集管理", "/ops/datasets" + queryProject()));
        return;
      }
      const form = el("form", undefined, "ops-form");
      const name = el("input");
      name.required = true;
      name.maxLength = 60;
      const train = select(
        training.map((item) => [
          item.datasetVersionId,
          `${item.name} · ${item.sampleCount} 个样本`,
        ]),
      );
      if (isUuid(initialTrain) && training.some((item) => item.datasetVersionId === initialTrain))
        train.value = initialTrain;
      const evaluate = select([
        ["", "不指定独立验证集"],
        ...validation.map(
          (item) => [item.datasetVersionId, `${item.name} · ${item.sampleCount} 个样本`] as const,
        ),
      ]);
      const family = select(
        options.profiles.map((item) => [item.modelFamily, families[item.modelFamily]]),
      );
      const code = select([]);
      const seed = numeric("0");
      seed.max = "2147483647";
      const epochs = numeric("1");
      const batchSize = numeric("1");
      const rate = numeric("0", "any");
      const applyProfile = (profile: Profile): void => {
        code.replaceChildren(...select(profile.codeCommits.map((value) => [value, value])).options);
        epochs.max = String(profile.maxEpochs);
        batchSize.max = String(profile.maxBatchSize);
        rate.max = String(profile.maxLearningRate);
      };
      applyProfile(firstProfile);
      family.addEventListener("change", () => {
        const selected = options.profiles.find((item) => item.modelFamily === family.value);
        if (selected) applyProfile(selected);
      });
      const submit = el("button", "提交训练请求", "ops-button ops-primary");
      submit.type = "submit";
      form.append(
        field("任务名称", name),
        field("模型家族", family),
        field("冻结训练集", train),
        field("验证集（仅选模）", evaluate),
        field("代码提交", code),
        field("随机种子", seed),
        field("轮次", epochs),
        field("批大小", batchSize),
        field("学习率", rate),
        submit,
      );
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (submit.disabled || signal.aborted || !name.value.trim()) return;
        const body = {
          projectId: project.projectId,
          name: name.value.trim(),
          modelFamily: family.value,
          trainDatasetVersionId: train.value,
          validationDatasetVersionId: evaluate.value || null,
          seed: seed.valueAsNumber,
          codeCommit: code.value,
          parameters: {
            epochs: epochs.valueAsNumber,
            batchSize: batchSize.valueAsNumber,
            learningRate: rate.valueAsNumber,
          },
        };
        if (!Number.isFinite(body.parameters.learningRate) || body.parameters.learningRate <= 0) {
          message("学习率必须大于零。", true);
          return;
        }
        submit.disabled = true;
        try {
          const response = await request("/ops/training-runs", isRun, {
            body,
            key: keys.get("create-run", body),
            status: 202,
          });
          if (signal.aborted) return;
          keys.clear();
          name.value = "";
          current = response.data;
          renderRun();
          message("训练请求已登记。执行状态以调度回执为准。");
          void loadRuns();
        } catch (error: unknown) {
          if (!signal.aborted) fail(error);
        } finally {
          submit.disabled = false;
        }
      });
      note.remove();
      box.append(form);
    } catch (error: unknown) {
      if (!signal.aborted) note.textContent = errorText(error);
    }
  }

  filters.addEventListener("submit", (event) => {
    event.preventDefault();
    void loadRuns();
  });
  void loadRuns();
  void showCreation();
  const selected = params.get("runId");
  if (isUuid(selected)) void readRun(selected);
}
