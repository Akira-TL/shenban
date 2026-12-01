export function onboardingReturnPath(search: string): string | null {
  const parameters = new URLSearchParams(search);
  if (parameters.getAll("next").length !== 1) {
    return null;
  }
  const destination = parameters.get("next");
  if (
    destination === "/children" ||
    destination === "/team" ||
    destination === "/invitations/accept"
  ) {
    return [...parameters.keys()].length === 1 ? destination : null;
  }
  if (parameters.get("next") !== "/onboarding") return null;
  if ([...parameters.keys()].some((key) => !["next", "role", "returnTo"].includes(key)))
    return null;
  const target = new URLSearchParams();
  if (parameters.has("role")) {
    if (parameters.getAll("role").length !== 1) return null;
    const role = parameters.get("role");
    if (role !== "child" && role !== "guardian" && role !== "therapist") return null;
    target.set("role", role);
  }
  if (parameters.has("returnTo")) {
    if (parameters.getAll("returnTo").length !== 1 || parameters.get("returnTo") !== "children")
      return null;
    target.set("returnTo", "children");
  }
  return `/onboarding${target.size ? `?${target}` : ""}`;
}
