import { element, labelled, OpsError, row } from "../ops-models/workspace.ts";

export const services = {
  asr: "语音识别",
  tts: "语音合成",
  pronunciation: "发音分析",
  training: "训练服务",
  deployment: "部署服务",
  product: "产品接口",
} as const;

export interface Window {
  readonly environment: string;
  readonly start: string;
  readonly end: string;
}

function local(value: Date): string {
  return new Date(value.getTime() - value.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

export function windowFields() {
  const environment = element("input");
  environment.placeholder = "已授权的环境标识";
  environment.required = true;
  environment.maxLength = 40;
  const start = element("input");
  const end = element("input");
  const preset = element("select");
  preset.append(new Option("近 7 天", "7"), new Option("近 30 天", "30"), new Option("自定义", ""));
  for (const input of [start, end]) {
    input.type = "datetime-local";
    input.required = true;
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
      const id = environment.value.trim();
      if (!/^[a-z][a-z0-9_-]{0,39}$/.test(id)) throw new OpsError("请输入已授权的环境标识。");
      const from = new Date(start.value);
      const to = new Date(end.value);
      if (!Number.isFinite(from.getTime()) || !Number.isFinite(to.getTime()) || from >= to)
        throw new OpsError("请设置有效的开始和结束时间。");
      return { environment: id, start: from.toISOString(), end: to.toISOString() };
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
