export type InputSource = "recognition" | "phrase" | "typed" | "example";

export interface Draft {
  readonly screen: "review";
  readonly text: string;
  readonly source: InputSource;
}

export interface Confirmed {
  readonly screen: "show";
  readonly text: string;
  readonly source: InputSource;
}

export type Session = { readonly screen: "speak" } | Draft | Confirmed;

export function beginDraft(text: string, source: InputSource): Draft {
  return { screen: "review", text, source };
}

export function confirmDraft(draft: Draft): Confirmed {
  if (!draft.text.trim()) throw new Error("请先写下要表达的文字");
  return { screen: "show", text: draft.text.trim(), source: draft.source };
}

export function revise(confirmed: Confirmed): Draft {
  return beginDraft(confirmed.text, confirmed.source);
}
