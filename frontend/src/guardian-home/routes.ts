export function guardianHomePath(childId?: string | null): string {
  return childId ? `/parent/me?${new URLSearchParams({ childId })}` : "/parent/me";
}

export function fromGuardianHome(search: string): boolean {
  const sources = new URLSearchParams(search).getAll("source");
  return sources.length === 1 && sources[0] === "HME";
}

export interface PrivacyEntry {
  readonly page: "H02" | "H07";
  readonly fromHome: boolean;
}

export function readPrivacyEntry(search: string): PrivacyEntry | null {
  const values = new URLSearchParams(search).getAll("privacyFrom");
  const page = values[0];
  return values.length === 1 && (page === "H02" || page === "H07")
    ? { page, fromHome: fromGuardianHome(search) }
    : null;
}

export function privacyEntryPath(
  childId: string,
  page: PrivacyEntry["page"],
  fromHome: boolean,
): string {
  const parameters = new URLSearchParams({ childId, privacyFrom: page });
  if (fromHome) parameters.set("source", "HME");
  return `/parent/me?${parameters}`;
}

export function privacyReturnPath(entry: PrivacyEntry, childId: string | null): string {
  const route = entry.page === "H02" ? "/children" : "/recognition-profile";
  const parameters = new URLSearchParams();
  if (childId) parameters.set("childId", childId);
  if (entry.fromHome) parameters.set("source", "HME");
  return parameters.size ? `${route}?${parameters}` : route;
}
