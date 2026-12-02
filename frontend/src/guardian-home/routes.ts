export function guardianHomePath(childId?: string | null): string {
  return childId ? `/parent/me?${new URLSearchParams({ childId })}` : "/parent/me";
}

export function fromGuardianHome(search: string): boolean {
  const sources = new URLSearchParams(search).getAll("source");
  return sources.length === 1 && sources[0] === "HME";
}
