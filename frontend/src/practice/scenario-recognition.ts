import { RecognitionApi, type AudioExpression } from "../expression-recognition/api.ts";
import { readScenes } from "../expression-scenes/client.ts";
import { boundChild, type ChildBinding } from "./api/transport.ts";

export const scenarioGroups = [
  { label: "在学校", categories: ["school", "学校", "在学校"] },
  { label: "在家里", categories: ["home", "family", "家庭", "家里", "在家里"] },
  { label: "去购物", categories: ["shop", "shopping", "购物", "去购物"] },
  { label: "去医院", categories: ["hospital", "医院", "去医院"] },
  { label: "在公园", categories: ["park", "公园", "在公园"] },
];

export function scenarioGroup(category: string): string | undefined {
  const key = category.trim().toLowerCase();
  return scenarioGroups.find((group) => group.categories.includes(key))?.label;
}

async function waitForJob(signal: AbortSignal): Promise<void> {
  signal.throwIfAborted();
  await new Promise<void>((resolve, reject) => {
    function abort(): void {
      window.clearTimeout(timer);
      reject(signal.reason);
    }
    const timer = window.setTimeout(() => {
      signal.removeEventListener("abort", abort);
      resolve();
    }, 1100);
    signal.addEventListener("abort", abort, { once: true });
  });
}

export async function recognizeScenario(
  child: ChildBinding,
  category: string,
  recordingId: string,
  operationId: string,
  signal: AbortSignal,
): Promise<string> {
  await boundChild(signal, child);
  const label = scenarioGroup(category);
  const scenes = await readScenes({ childId: child.childId }, signal);
  const scene = scenes.find((item) => item.source === "system" && item.name === label);
  if (!scene) throw new Error("无法核对这类情景的识别范围");
  const api = new RecognitionApi({ childId: child.childId, sceneId: scene.sceneId, recordingId });
  let expression: AudioExpression | null = null;
  let adopted = false;
  try {
    await api.check(signal);
    try {
      expression = await api.create(operationId, signal);
    } catch (error: unknown) {
      expression = await api.recover(operationId, signal);
      if (expression === null) throw error;
    }
    const current = await api.read(expression.id, signal);
    let jobId = current.job;
    if (current.status === "submitted") {
      try {
        jobId = await api.start(current, crypto.randomUUID(), signal);
      } catch (error: unknown) {
        const recovered = await api.read(current.id, signal);
        if (!recovered.job) throw error;
        jobId = recovered.job;
      }
    }
    if (!jobId) throw new Error("无法核对识别任务");
    while (!signal.aborted) {
      const result = await api.readJob(jobId, expression.id, signal);
      if (result.status === "succeeded") {
        const recognized = await api.read(expression.id, signal);
        if (
          recognized.status !== "awaiting_confirmation" ||
          recognized.revision !== result.resultRevision ||
          !recognized.text
        ) {
          throw new Error("录音与识别结果的修订不一致");
        }
        await boundChild(signal, child);
        adopted = true;
        return recognized.text;
      }
      if (result.status === "failed" || result.status === "cancelled") {
        throw new Error("未取得可用识别结果");
      }
      await waitForJob(signal);
    }
    throw signal.reason;
  } finally {
    if (!adopted) {
      const stopSignal = AbortSignal.timeout(8000);
      const previous = expression;
      void (async () => {
        await api.check(stopSignal);
        const id = previous?.id ?? (await api.recover(operationId, stopSignal))?.id;
        if (!id) return;
        const latest = await api.read(id, stopSignal);
        if (latest.status === "submitted" || latest.status === "recognizing") {
          await api.cancel(latest, crypto.randomUUID(), stopSignal);
        }
      })().catch(() => {});
    }
  }
}
