import {
  availabilityLabel,
  type Candidate,
  type ConsentSnapshot,
  type Dataset,
  type Isolation,
  isCandidate,
  isDataset,
  isIsolation,
  isSnapshot,
  isSplit,
  splits,
  states,
} from "./contracts.ts";
import {
  action,
  anchor,
  appendRow,
  confirmAction,
  denied,
  el,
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
} from "./shared.ts";

mountWorkspace("ops.datasets.read", show);

function matchesIsolation(report: Isolation, item: Dataset): boolean {
  return (
    report.datasetVersionId === item.datasetVersionId &&
    report.manifestHash === item.manifestHash &&
    report.split === item.split
  );
}

function versionIsolation(item: Dataset): Isolation | null {
  const report = item.isolationReport;
  if (!report || !matchesIsolation(report, item)) return null;
  if (item.frozenAt && (item.status === "frozen" || item.status === "blocked") && report.passed) {
    if (
      report.approvedRevision == null ||
      report.approvedRevision + 1 === item.revision ||
      (item.status === "blocked" && report.approvedRevision + 2 === item.revision)
    )
      return report;
    return null;
  }
  return item.status === "approved" &&
    item.availability === "available" &&
    report.approvedRevision === item.revision
    ? report
    : null;
}

function show(root: HTMLElement, workspace: Workspace): void {
  const { project, signal, request, message, fail } = workspace;
  const params = new URLSearchParams(location.search);
  const keys = new OperationKeys();
  const can = (name: string) => project.actions.includes("ops.datasets." + name);
  const versionQuery = (id: string, tail = "") =>
    `/ops/datasets/${id}${tail}` + query(project.projectId);
  const datasetPanel = panel("数据版本");
  const search = el("input");
  search.type = "search";
  search.maxLength = 80;
  const splitFilter = select([["", "全部划分"], ...Object.entries(splits)]);
  const filters = el("form", undefined, "ops-actions");
  const apply = el("button", "筛选", "ops-button");
  apply.type = "submit";
  filters.append(field("按名称查找", search), field("用途划分", splitFilter), apply);
  datasetPanel.append(filters);
  const list = table(["名称", "用途划分", "清单样本", "审核状态", "当前授权", "操作"]);
  const empty = el("p", "", "ops-note");
  const more = action("加载更多版本", () => void loadList(true));
  more.hidden = true;
  datasetPanel.append(empty, list.node, more);
  const detail = el("div");
  const editor = el("div");
  root.append(datasetPanel, detail, editor);

  let nextPage: string | null = null;
  let loadSequence = 0;
  let detailSequence = 0;
  let loaded = 0;
  let active: Dataset | null = null;
  let viewedVersion: string | null = null;
  let checkingVersion: string | null = null;
  let writing = false;
  let selectedFrom: string | null = null;

  const matchesVersion = (item: Dataset, id: string) =>
    item.projectId === project.projectId && item.datasetVersionId === id;

  function appendVersion(item: Dataset): void {
    if (item.projectId !== project.projectId) return;
    const open = action("查看", () => void loadDetail(item.datasetVersionId));
    open.setAttribute("aria-label", `查看数据版本 ${item.name}`);
    appendRow(list.rows, [
      item.name,
      splits[item.split],
      String(item.sampleCount),
      states[item.status],
      availabilityLabel(item),
      open,
    ]);
  }

  async function loadList(append = false): Promise<void> {
    const sequence = ++loadSequence;
    if (!append) {
      list.rows.replaceChildren();
      loaded = 0;
      nextPage = null;
      empty.textContent = "正在读取数据版本…";
    }
    more.disabled = true;
    try {
      const extra = {
        q: search.value.trim(),
        ...(splitFilter.value ? { split: splitFilter.value } : {}),
        ...(append && nextPage ? { cursor: nextPage } : {}),
      };
      const reply = await request(
        "/ops/datasets" + query(project.projectId, extra),
        (value): value is Dataset[] => listOf(value, isDataset),
      );
      if (signal.aborted || sequence !== loadSequence) return;
      reply.data.forEach(appendVersion);
      loaded += reply.data.length;
      nextPage = reply.cursor;
      more.hidden = !nextPage;
      empty.textContent = loaded ? "" : "当前筛选没有数据版本。";
    } catch (error: unknown) {
      if (!signal.aborted && sequence === loadSequence) fail(error);
    } finally {
      if (sequence === loadSequence) more.disabled = false;
    }
  }

  async function loadDetail(id: string): Promise<Dataset | null> {
    if (signal.aborted) return null;
    const version = id.toLowerCase();
    const sequence = ++detailSequence;
    viewedVersion = version;
    active = null;
    detail.replaceChildren(el("p", "正在读取所选版本…", "ops-note"));
    try {
      const { data } = await request(versionQuery(version), isDataset);
      if (signal.aborted || sequence !== detailSequence) return null;
      if (!matchesVersion(data, version)) throw new OpsError("无法核对所选数据版本。", 0);
      active = data;
      renderDetail();
      return data;
    } catch (error: unknown) {
      if (!signal.aborted && sequence === detailSequence) {
        detail.replaceChildren(action("重新读取数据版本", () => void loadDetail(version)));
        fail(error);
      }
      return null;
    }
  }

  async function recover(id: string, error: unknown, readDetail: boolean): Promise<void> {
    if (signal.aborted || viewedVersion !== id) return;
    if (denied(error)) {
      ++detailSequence;
      active = null;
      viewedVersion = null;
      fail(error);
      return;
    }
    fail(error);
    if (readDetail) await loadDetail(id);
  }

  async function mutate(
    path: string,
    current: Dataset,
    body: object,
    success: string,
  ): Promise<void> {
    if (writing || signal.aborted || active !== current) return;
    const id = current.datasetVersionId;
    const freezing = path === "/freeze";
    writing = true;
    if (freezing) checkingVersion = id;
    renderDetail();
    try {
      const { data } = await request(versionQuery(id, path), isDataset, {
        body,
        key: keys.get(id + path, body),
      });
      if (signal.aborted) return;
      if (!matchesVersion(data, id)) throw new OpsError("无法核对数据版本的操作回执。", 0);
      keys.clear();
      if (viewedVersion === id) {
        if (freezing || active !== current) await loadDetail(id);
        else active = data;
        if (active && !signal.aborted && viewedVersion === id) message(success);
      }
      if (!signal.aborted) void loadList();
    } catch (error: unknown) {
      await recover(id, error, freezing);
    } finally {
      writing = false;
      checkingVersion = null;
      if (!signal.aborted) renderDetail();
    }
  }

  async function check(item: Dataset): Promise<void> {
    if (writing || signal.aborted || active !== item) return;
    const id = item.datasetVersionId;
    writing = true;
    checkingVersion = id;
    renderDetail();
    const body = { expectedRevision: item.revision };
    try {
      const { data } = await request(versionQuery(id, "/isolation-checks"), isIsolation, {
        body,
        key: keys.get(id + "/isolation", body),
        status: 201,
      });
      if (signal.aborted) return;
      if (!matchesIsolation(data, item) || data.approvedRevision !== item.revision)
        throw new OpsError("无法核对当前批准修订的隔离检查回执。", 0);
      keys.clear();
      if (viewedVersion !== id) return;
      const latest = await loadDetail(id);
      if (latest && !signal.aborted && viewedVersion === id)
        message("已重读当前数据版本的隔离证据。");
    } catch (error: unknown) {
      await recover(id, error, true);
    } finally {
      writing = false;
      checkingVersion = null;
      if (!signal.aborted) renderDetail();
    }
  }

  function renderDetail(): void {
    const item = active;
    if (!item) return;
    const checking = checkingVersion === item.datasetVersionId;
    const isolation = checking ? null : versionIsolation(item);
    const box = panel(item.name);
    box.append(
      facts([
        ["版本标识", item.datasetVersionId],
        ["划分", splits[item.split]],
        ["清单样本", String(item.sampleCount)],
        ["状态", states[item.status]],
        ["授权", availabilityLabel(item)],
        ["证据有效至", when(item.validUntil)],
        ["授权快照", item.consentSnapshotId],
        ["清单摘要", item.manifestHash],
        [
          item.frozenAt ? "冻结时隔离报告" : "最近一次隔离检查",
          checking
            ? "正在核对…"
            : isolation
              ? `${isolation.passed ? "通过" : "有冲突"} · ${when(isolation.checkedAt)}`
              : "暂无",
        ],
        ...(isolation ? [["报告标识", isolation.isolationReportId] as const] : []),
        ...(item.frozenAt ? [["冻结时间", when(item.frozenAt)] as const] : []),
        ...(item.derivedFromVersionId ? [["来源版本", item.derivedFromVersionId] as const] : []),
      ]),
    );
    const links = el("div", undefined, "ops-actions");
    if (can("write"))
      links.append(
        action("从此版本新建", () => {
          selectedFrom = item.datasetVersionId;
          showEditor(item.name, item.split, item.sampleIds ?? []);
          editor.scrollIntoView({ block: "start" });
        }),
      );
    if (project.actions.includes("ops.training.read"))
      links.append(
        anchor(
          "查看关联训练任务",
          "/ops/training" + query(project.projectId, { datasetVersionId: item.datasetVersionId }),
        ),
      );
    if (
      item.status === "frozen" &&
      item.availability === "available" &&
      item.split === "train" &&
      project.actions.includes("ops.training.create")
    )
      links.append(
        anchor(
          "使用此版本新建训练",
          "/ops/training" + query(project.projectId, { trainVersionId: item.datasetVersionId }),
        ),
      );
    if (can("block") && item.availability !== "blocked")
      links.append(
        action("阻断后续用途", () => {
          confirmAction(
            "阻断这个数据版本的后续用途？",
            (reason) =>
              void mutate(
                "/block",
                item,
                { expectedRevision: item.revision, reason },
                "已阻断该版本的后续用途。",
              ),
            "阻断原因",
            true,
          );
        }),
      );
    if (item.availability === "available") {
      const review = (decision: "submit" | "approve" | "return", reason: string | null = null) =>
        void mutate(
          "/review",
          item,
          { expectedRevision: item.revision, decision, reason },
          decision === "submit"
            ? "已提交独立审核。"
            : decision === "approve"
              ? "审核已通过。"
              : "已退回草稿。",
        );
      if (can("write") && item.status === "draft")
        links.append(action("提交审核", () => review("submit"), true));
      if (can("review") && item.status === "in_review")
        links.append(
          action(
            "通过审核",
            () => confirmAction("通过本版清单审核？", () => review("approve")),
            true,
          ),
          action("退回", () =>
            confirmAction(
              "退回这个数据版本？",
              (reason) => review("return", reason),
              "退回原因",
              true,
            ),
          ),
        );
      if (can("freeze") && item.status === "approved") {
        links.append(action("检查说话者隔离", () => void check(item)));
        if (isolation?.passed)
          links.append(
            action(
              "确认冻结",
              () =>
                confirmAction(
                  "冻结后需新建版本才能修改划分或清单。确定冻结？",
                  () =>
                    void mutate(
                      "/freeze",
                      item,
                      {
                        expectedRevision: item.revision,
                        isolationReportId: isolation.isolationReportId,
                      },
                      "数据版本已冻结。",
                    ),
                ),
              true,
            ),
          );
      }
    }
    for (const button of links.querySelectorAll("button")) button.disabled = writing;
    box.append(links);
    detail.replaceChildren(box);
  }

  function showEditor(
    initialName = "",
    initialSplit = "train",
    initialSamples: readonly string[] = [],
  ): void {
    if (!can("write")) return;
    const box = panel(selectedFrom ? "新建数据版本" : "登记数据版本");
    const form = el("form", undefined, "ops-form");
    const name = el("input");
    name.required = true;
    name.maxLength = 80;
    name.value = initialName;
    const split = select(Object.entries(splits));
    split.value = initialSplit;
    const choices = el("fieldset");
    choices.append(el("legend", "可用样本"));
    const candidates = el("div", undefined, "ops-samples");
    const candidateMessage = el("p", "", "ops-note");
    const checked = new Set(initialSamples);
    let availableSamples = 0;
    let cursor: string | null = null;
    let permit: ConsentSnapshot | null = null;
    let busy = false;
    const count = el("p", "", "ops-note");
    count.setAttribute("aria-live", "polite");

    function showCount(): void {
      count.textContent = permit
        ? `已核对 ${permit.sampleCount} 个样本，授权快照有效至 ${when(permit.validUntil)}。`
        : `已选 ${checked.size} 个样本。`;
      prepare.disabled = busy || !checked.size;
      create.disabled = busy || permit === null;
      for (const toggle of candidates.querySelectorAll("input")) toggle.disabled = busy;
    }

    async function loadCandidates(): Promise<void> {
      sampleMore.disabled = true;
      try {
        const result = await request(
          "/ops/datasets/eligible-samples" + query(project.projectId, cursor ? { cursor } : {}),
          (value): value is Candidate[] => listOf(value, isCandidate),
        );
        if (signal.aborted) return;
        for (const candidate of result.data) {
          const toggle = el("input");
          toggle.type = "checkbox";
          toggle.checked = checked.has(candidate.sampleId);
          toggle.addEventListener("change", () => {
            if (toggle.checked) checked.add(candidate.sampleId);
            else checked.delete(candidate.sampleId);
            permit = null;
            showCount();
          });
          candidates.append(
            field(`${candidate.sampleId} · 标注第 ${candidate.annotationRevision} 版`, toggle),
          );
          availableSamples += 1;
        }
        cursor = result.cursor;
        sampleMore.hidden = !cursor;
        candidateMessage.textContent = availableSamples ? "" : "当前页暂无可选择的合格样本。";
      } catch (error: unknown) {
        if (!signal.aborted) {
          candidateMessage.textContent = "合格样本暂不可读取。";
          fail(error);
        }
      } finally {
        sampleMore.disabled = false;
      }
    }

    async function prepareSnapshot(): Promise<void> {
      if (busy || !checked.size || signal.aborted) return;
      const body = { projectId: project.projectId, sampleIds: [...checked].sort() };
      busy = true;
      showCount();
      try {
        const { data } = await request("/ops/datasets/consent-snapshots", isSnapshot, {
          body,
          key: keys.get("prepare", body),
          status: 201,
        });
        if (
          signal.aborted ||
          data.projectId !== project.projectId ||
          data.sampleCount !== checked.size
        )
          return;
        permit = data;
        message("已核对样本审批与用途许可，可以创建草稿。");
      } catch (error: unknown) {
        if (!signal.aborted) fail(error);
      } finally {
        busy = false;
        if (!signal.aborted) showCount();
      }
    }

    async function createVersion(): Promise<void> {
      if (busy || !permit || !name.value.trim() || !isSplit(split.value) || signal.aborted) return;
      const body = {
        projectId: project.projectId,
        name: name.value.trim(),
        split: split.value,
        sampleIds: [...checked].sort(),
        consentSnapshotId: permit.consentSnapshotId,
        derivedFromVersionId: selectedFrom,
      };
      busy = true;
      showCount();
      try {
        const { data } = await request("/ops/datasets", isDataset, {
          body,
          key: keys.get("create", body),
          status: 201,
        });
        if (signal.aborted) return;
        keys.clear();
        message("已创建待提交审核的数据草稿。");
        selectedFrom = null;
        showEditor();
        void loadList();
        void loadDetail(data.datasetVersionId);
      } catch (error: unknown) {
        if (!signal.aborted) fail(error);
      } finally {
        busy = false;
        if (!signal.aborted) showCount();
      }
    }

    const sampleMore = action("加载更多样本", () => void loadCandidates());
    const prepare = action("核对样本授权", () => void prepareSnapshot());
    const create = el("button", "创建草稿", "ops-button ops-primary");
    create.type = "submit";
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      void createVersion();
    });
    choices.append(candidateMessage, candidates, sampleMore);
    const buttons = el("div", undefined, "ops-actions");
    buttons.append(prepare, create);
    if (selectedFrom)
      buttons.append(
        action("取消复制", () => {
          selectedFrom = null;
          showEditor();
        }),
      );
    form.append(field("数据版本名称", name), field("用途划分", split), choices, count, buttons);
    box.append(form);
    editor.replaceChildren(box);
    showCount();
    void loadCandidates();
  }

  filters.addEventListener("submit", (event) => {
    event.preventDefault();
    void loadList();
  });
  if (can("write")) showEditor();
  void loadList();
  const initial = params.get("datasetVersionId");
  if (isUuid(initial)) void loadDetail(initial);
}
