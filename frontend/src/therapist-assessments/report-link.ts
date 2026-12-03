export function therapistReportsPath(
  orgId: string | null,
  childId: string | null,
  reportId?: string,
): string {
  const query = new URLSearchParams();
  if (orgId) query.set("orgId", orgId);
  if (childId) query.set("childId", childId);
  if (reportId) query.set("reportId", reportId);
  return query.size ? `/therapist/reports?${query}` : "/therapist/reports";
}
