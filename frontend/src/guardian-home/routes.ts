import { isUuid } from "../grants/api/primitives.ts";

export function guardianHomePath(childId?: string | null): string {
  return childId ? `/parent/me?${new URLSearchParams({ childId })}` : "/parent/me";
}

export function fromGuardianHome(search: string): boolean {
  const sources = new URLSearchParams(search).getAll("source");
  return sources.length === 1 && sources[0] === "HME";
}

interface HomePrivacyEntry {
  readonly page: "H02" | "H07";
  readonly fromHome: boolean;
}

export interface VoicePrivacyEntry {
  readonly page: "G01";
  readonly voiceSource: "C01" | "F01";
  readonly voiceVersionId?: string;
}

export type PrivacyEntry = HomePrivacyEntry | VoicePrivacyEntry;

export function readPrivacyEntry(search: string): PrivacyEntry | null {
  const query = new URLSearchParams(search);
  const values = query.getAll("privacyFrom");
  if (values.length !== 1) return null;
  const page = values[0];
  const versions = query.getAll("voiceVersionId");
  if (page === "H02" || page === "H07")
    return versions.length ? null : { page, fromHome: fromGuardianHome(search) };
  if (page !== "G01") return null;
  const sources = query.getAll("source");
  const source = sources[0];
  if (sources.length !== 1 || (source !== "C01" && source !== "F01")) return null;
  if (!versions.length) return { page, voiceSource: source };
  const version = versions[0];
  return versions.length === 1 && isUuid(version)
    ? { page, voiceSource: source, voiceVersionId: version.toLowerCase() }
    : null;
}

export function privacyEntryPath(
  childId: string,
  page: HomePrivacyEntry["page"],
  fromHome: boolean,
): string {
  const parameters = new URLSearchParams({ childId, privacyFrom: page });
  if (fromHome) parameters.set("source", "HME");
  return `/parent/me?${parameters}`;
}

export function privacyReturnPath(entry: PrivacyEntry, childId: string | null): string {
  const parameters = new URLSearchParams();
  if (childId) parameters.set("childId", childId);
  if (entry.page === "G01") {
    parameters.set("source", entry.voiceSource);
    return `/personal-voice?${parameters}`;
  }
  const route = entry.page === "H02" ? "/children" : "/recognition-profile";
  if (entry.fromHome) parameters.set("source", "HME");
  return parameters.size ? `${route}?${parameters}` : route;
}

export function voicePrivacyEntryPath(
  childId: string,
  source: VoicePrivacyEntry["voiceSource"],
  voiceVersionId?: string,
): string {
  const parameters = new URLSearchParams({ childId, privacyFrom: "G01", source });
  if (voiceVersionId !== undefined) parameters.set("voiceVersionId", voiceVersionId);
  return `/parent/me?${parameters}`;
}
