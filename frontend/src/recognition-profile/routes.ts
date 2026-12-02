import { isUuid } from "../member-invitations/primitives.ts";

export function recognitionProfilePath(childId: string): string {
  return "/recognition-profile?" + new URLSearchParams({ childId });
}

export function profileChildId(search: string): string | null {
  const ids = new URLSearchParams(search).getAll("childId");
  return ids.length === 1 && isUuid(ids[0]) ? ids[0].toLowerCase() : null;
}
