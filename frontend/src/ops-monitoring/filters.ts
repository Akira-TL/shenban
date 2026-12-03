import { button, element, labelled, live, OpsError, row } from "../ops-models/workspace.ts";

export const services = {
  asr: "语音识别",
  tts: "语音合成",
  pronunciation: "发音分析",
  training: "训练服务",
  deployment: "部署服务",
  product: "产品接口",
} as const;

interface Period {
  readonly start: string;
  readonly end: string;
}

type PeriodChoice = 7 | 30 | Period;

export interface Window extends Period {
  readonly environment: string;
}

function local(value: Date): string {
  return new Date(value.getTime() - value.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

function environmentField(): HTMLInputElement {
  const environment = element("input");
  environment.placeholder = "已授权的环境标识";
  environment.required = true;
  environment.maxLength = 40;
  return environment;
}

function selectedEnvironment(field: HTMLInputElement): string {
  const id = field.value.trim();
  if (!/^[a-z][a-z0-9_-]{0,39}$/.test(id)) throw new OpsError("请输入已授权的环境标识。");
  return id;
}

function dateTimeField(): HTMLInputElement {
  const input = element("input");
  input.type = "datetime-local";
  input.required = true;
  return input;
}

export function windowFields() {
  const environment = environmentField();
  const start = dateTimeField();
  const end = dateTimeField();
  const preset = element("select");
  preset.append(new Option("近 7 天", "7"), new Option("近 30 天", "30"), new Option("自定义", ""));
  for (const input of [start, end]) {
    input.addEventListener("input", () => {
      preset.value = "";
    });
  }
  function range(days: number) {
    const now = new Date();
    start.value = local(new Date(now.getTime() - days * 86_400_000));
    end.value = local(now);
  }
  range(7);
  preset.addEventListener("change", () => {
    if (preset.value) range(Number(preset.value));
  });
  return {
    environment,
    element: row(
      labelled("环境", environment),
      labelled("时间范围", preset),
      labelled("开始时间", start),
      labelled("结束时间", end),
    ),
    read(): Window {
      const id = selectedEnvironment(environment);
      const from = new Date(start.value);
      const to = new Date(end.value);
      if (!Number.isFinite(from.getTime()) || !Number.isFinite(to.getTime()) || from >= to)
        throw new OpsError("请设置有效的开始和结束时间。");
      return { environment: id, start: from.toISOString(), end: to.toISOString() };
    },
  };
}

export function exactTime(value: string): string {
  return value.replace("T", " ").replace(/(Z|[+-]\d{2}:\d{2})$/, (zone) => {
    return zone === "Z" ? " UTC" : ` UTC${zone}`;
  });
}

export function exactWindow(period: Period): string {
  return `${exactTime(period.start)} 至 ${exactTime(period.end)}`;
}

function recent(days: 7 | 30): Period {
  const end = Date.now();
  return {
    start: new Date(end - days * 86_400_000).toISOString(),
    end: new Date(end).toISOString(),
  };
}

function parseLocal(value: string): Date | null {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value) || value.startsWith("0000-")) return null;
  const time = new Date(value);
  return Number.isFinite(time.getTime()) && local(time) === value ? time : null;
}

export function monitoringWindow(signal: AbortSignal, apply: () => void) {
  const environment = environmentField();
  const start = dateTimeField();
  const end = dateTimeField();
  const dialog = element("dialog", "", "plan-dialog ops-dialog");
  const title = element("h2", "自定义监控时段");
  title.id = "ops-monitoring-period-title";
  dialog.setAttribute("aria-labelledby", title.id);
  const form = element("form", "", "plan-dialog-form");
  form.noValidate = true;
  const notice = live();
  const confirm = element("button", "应用日期", "plan-button plan-primary");
  confirm.type = "submit";
  const close = button("取消", () => dialog.close());
  form.append(
    title,
    element("p", "按此设备的本地时区填写开始和结束时间。", "ops-note"),
    labelled("开始时间", start),
    labelled("结束时间", end),
    notice,
    row(close, confirm),
  );
  dialog.append(form);

  let selection: PeriodChoice = 7;
  const summary = element("p", "", "ops-note");
  const week = button("近 7 天", () => choose(7));
  const month = button("近 30 天", () => choose(30));
  const custom = button("自定义日期", () => {
    const period = selectedPeriod();
    start.value = local(new Date(period.start));
    end.value = local(new Date(period.end));
    notice.textContent = "";
    dialog.showModal();
  });
  custom.setAttribute("aria-haspopup", "dialog");
  const choices = row(week, month, custom);
  choices.setAttribute("role", "group");
  choices.setAttribute("aria-label", "监控周期");

  function selectedPeriod(): Period {
    return typeof selection === "number" ? recent(selection) : selection;
  }

  function updateSelection(): void {
    const customActive = typeof selection === "object";
    week.setAttribute("aria-pressed", String(selection === 7));
    month.setAttribute("aria-pressed", String(selection === 30));
    custom.setAttribute("aria-pressed", String(customActive));
    custom.classList.toggle("plan-primary", customActive);
    week.classList.toggle("plan-primary", selection === 7);
    month.classList.toggle("plan-primary", selection === 30);
    summary.textContent = typeof selection === "object" ? exactWindow(selection) : "";
  }

  function choose(next: PeriodChoice): void {
    selection = next;
    updateSelection();
    if (environment.value.trim()) apply();
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const from = parseLocal(start.value);
    const to = parseLocal(end.value);
    if (!from || !to || from >= to) {
      notice.textContent = "请填写有效的本地时间，结束时间必须晚于开始时间。";
      return;
    }
    dialog.close();
    choose({ start: from.toISOString(), end: to.toISOString() });
  });
  signal.addEventListener("abort", () => dialog.close(), { once: true });
  const controls = element("div", "", "ops-stack");
  controls.append(row(labelled("环境", environment), choices), summary, dialog);
  updateSelection();
  return {
    element: controls,
    read(): Window {
      return { environment: selectedEnvironment(environment), ...selectedPeriod() };
    },
  };
}

export function servicePicker(): HTMLSelectElement {
  const selection = element("select");
  selection.append(
    new Option("全部服务", ""),
    ...Object.entries(services).map(([key, name]) => new Option(name, key)),
  );
  return selection;
}
