export interface ChildSelection {
  readonly type: "child-selection";
  readonly childId: string | null;
}

export function validChildId(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length > 0 &&
    value.length <= 128 &&
    value.trim() === value &&
    !/[\u0000-\u001f\u007f]/.test(value)
  );
}

export function parseChildSelection(value: unknown): ChildSelection | null {
  if (
    typeof value !== "object" ||
    value === null ||
    Array.isArray(value) ||
    Object.keys(value).length !== 2 ||
    !Object.hasOwn(value, "type") ||
    !Object.hasOwn(value, "childId") ||
    !("type" in value) ||
    value.type !== "child-selection" ||
    !("childId" in value) ||
    (value.childId !== null && !validChildId(value.childId))
  ) {
    return null;
  }
  return { type: "child-selection", childId: value.childId };
}

export function selectionPath(childId: string | null): string {
  const query = new URLSearchParams();
  if (childId === null) query.set("context", "children");
  else query.set("childId", childId);
  return `/?${query}`;
}
