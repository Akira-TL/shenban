import type { FamilyWorkspace } from "./workspace.ts";
import type { FamilyScope } from "./state.ts";
import { readFamilySlice, verifyFamilyIdentity } from "./readers.ts";
import type { FamilySlice } from "./readers.ts";
import { familySliceState } from "./slice.ts";
import { failureStatus } from "./state.ts";
import { GrantError } from "../api/index.ts";

export async function collectionFailure(
  host: Pick<FamilyWorkspace, "reject" | "revalidate">,
  error: unknown,
): Promise<boolean> {
  if (failureStatus(error) === 401 || (error instanceof GrantError && error.kind === "contract")) {
    host.reject(error);
    return true;
  }
  return [403, 404].includes(failureStatus(error)) && !(await host.revalidate());
}

type Host = Pick<
  FamilyWorkspace,
  | "session"
  | "management"
  | "currentConsents"
  | "state"
  | "matches"
  | "observe"
  | "patch"
  | "reject"
  | "now"
>;

export async function refreshFamily(
  host: Host,
  scope: FamilyScope,
  current: () => boolean,
  signal: AbortSignal,
): Promise<FamilySlice | null> {
  const session = host.session;
  const facts = host.management;
  if (!session || !facts || !host.matches(scope) || !current()) return null;
  const valid = (): boolean => host.matches(scope) && current() && !signal.aborted;
  try {
    const slice = await readFamilySlice(session, scope.childId, signal);
    const checked = await verifyFamilyIdentity(session, scope.childId, facts, signal);
    if (!valid()) return null;
    host.session = checked;
    host.management = slice.management;
    host.currentConsents = slice.currentConsents;
    for (const value of [...slice.serverTimes, checked.meta.serverTime]) host.observe(value);
    host.patch(familySliceState(slice, checked, host.state.children.items, host.now()));
    return slice;
  } catch (error: unknown) {
    if (valid()) host.reject(error);
    return null;
  }
}
