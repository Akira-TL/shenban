export type InputSource = "recognition" | "phrase" | "typed" | "example";

export interface Draft {
  readonly screen: "review";
  readonly text: string;
  readonly source: InputSource;
  readonly sceneId?: string;
  readonly expressionSessionId?: string;
}

export interface Confirmed {
  readonly screen: "show";
  readonly text: string;
  readonly source: InputSource;
  readonly sceneId?: string;
  readonly expressionSessionId?: string;
}

export type Session = { readonly screen: "speak" } | Draft | Confirmed;

export function beginDraft(text: string, source: InputSource, sceneId?: string): Draft {
  return { screen: "review", text, source, ...(sceneId ? { sceneId } : {}) };
}

export function confirmDraft(draft: Draft): Confirmed {
  if (!draft.text.trim()) throw new Error("请先写下要表达的文字");
  return { ...draft, screen: "show", text: draft.text.trim() };
}

export function revise(confirmed: Confirmed): Draft {
  return { ...confirmed, screen: "review" };
}
