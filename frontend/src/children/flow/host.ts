import type { Child, ChildAction } from "../contracts.ts";
import type { ChildrenState } from "../state.ts";

export interface MutationHost {
  readonly state: ChildrenState;
  render(focus?: string): void;
  rejectAccess(error: unknown): boolean;
  afterMutation(child: Child, action: ChildAction): Promise<void>;
}
