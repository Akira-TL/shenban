export function onboardingReturnPath(search: string): string | null {
  const parameters = new URLSearchParams(search);
  if (parameters.getAll("next").length !== 1 || parameters.get("next") !== "/onboarding") {
    return null;
  }
  if ([...parameters.keys()].some((key) => key !== "next" && key !== "role")) return null;
  if (!parameters.has("role")) return "/onboarding";
  if (parameters.getAll("role").length !== 1) return null;
  const role = parameters.get("role");
  if (role !== "child" && role !== "guardian" && role !== "therapist") return null;
  return `/onboarding?role=${role}`;
}
