export type InputSource = "recognition" | "phrase" | "typed" | "example";

export interface ConfirmationReceipt {
  readonly recordId: string;
  readonly confirmedRevision: number;
  readonly textHash: string;
}

export interface ExpressionCandidate {
  readonly candidateId: string;
  readonly text: string;
}

export interface Draft {
  readonly screen: "review";
  readonly text: string;
  readonly source: InputSource;
  readonly sceneId?: string;
  readonly expressionSessionId?: string;
  readonly expressionRevision?: number;
  readonly originalText?: string;
  readonly candidates?: readonly ExpressionCandidate[];
  readonly selectedCandidateId?: string;
}

export interface Confirmed {
  readonly screen: "show";
  readonly text: string;
  readonly source: InputSource;
  readonly sceneId?: string;
  readonly expressionSessionId?: string;
  readonly expressionRevision?: number;
  readonly originalText?: string;
  readonly receipt?: ConfirmationReceipt;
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
  const { receipt: _, ...draft } = confirmed;
  return { ...draft, screen: "review" };
}
