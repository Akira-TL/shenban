export const practiceKinds = {
  initials: { label: "声母练习", icon: "music-note" },
  finals: { label: "韵母练习", icon: "waveform" },
  syllables: { label: "音节练习", icon: "stack" },
  words: { label: "词语练习", icon: "image" },
  sentences: { label: "句子拼一拼", icon: "puzzle-piece" },
  scenarios: { label: "情景对话", icon: "chats" },
} as const;

export type PracticeKind = keyof typeof practiceKinds;
export const feedbackPath = "/training/feedback";
export const completionPath = "/training/complete";
export const scenarioPath = "/training/scenario";

export function isArticulation(kind: PracticeKind | undefined): boolean {
  return kind === "initials" || kind === "finals" || kind === "syllables" || kind === "words";
}

export function practiceKind(type: string, category: string): PracticeKind | null {
  if (type === "word") return "words";
  if (type === "sentence") return "sentences";
  if (type === "scenario") return "scenarios";
  if (type !== "phoneme") return null;
  switch (category.trim().toLowerCase()) {
    case "initials":
    case "声母":
      return "initials";
    case "finals":
    case "韵母":
      return "finals";
    case "syllables":
    case "音节":
      return "syllables";
    default:
      return null;
  }
}

export function practicePath(kind: PracticeKind): string {
  return `/training/${kind}`;
}

interface PracticeLocation {
  readonly contentVersionId: string;
  readonly taskInstanceId?: string | null;
  readonly trainingSessionId?: string;
  readonly itemId?: string;
}

export function practiceHref(kind: PracticeKind, target: PracticeLocation): string {
  const query = new URLSearchParams({ contentVersionId: target.contentVersionId });
  if (target.taskInstanceId) query.set("taskInstanceId", target.taskInstanceId);
  if (target.trainingSessionId) query.set("trainingSessionId", target.trainingSessionId);
  if (target.itemId) query.set("itemId", target.itemId);
  const path = kind === "scenarios" ? scenarioPath : practicePath(kind);
  return `${path}?${query}`;
}

export function feedbackHref(
  trainingSessionId: string,
  attemptId: string,
  nextItemId?: string,
): string {
  const params = new URLSearchParams({ trainingSessionId, attemptId });
  if (nextItemId) params.set("nextItemId", nextItemId);
  return `${feedbackPath}?${params}`;
}

export function completionHref(trainingSessionId: string, itemId?: string): string {
  const query = new URLSearchParams({ trainingSessionId });
  if (itemId) query.set("itemId", itemId);
  return `${completionPath}?${query}`;
}
