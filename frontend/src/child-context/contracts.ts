export type ExpressionCapability =
  "expression.text" | "expression.phrase" | "expression.audio" | "research.example";

export interface Child {
  readonly childId: string;
  readonly ownerFamilyId: string;
  readonly nickname: string;
  readonly birthDate: string | null;
  readonly ageYears: number | null;
  readonly gender: "boy" | "girl" | "undisclosed";
  readonly avatarAssetId: string | null;
  readonly status: "active" | "archived";
  readonly revision: number;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly createdBy: string;
  readonly dataOrigin: "synthetic" | "real";
  readonly capabilities: readonly string[];
}

export type ChildContextState =
  | { readonly kind: "inactive" }
  | { readonly kind: "research" }
  | { readonly kind: "empty" }
  | { readonly kind: "loading" }
  | { readonly kind: "error"; readonly message: string }
  | {
      readonly kind: "ready";
      readonly child: Pick<Child, "childId" | "nickname" | "capabilities" | "dataOrigin">;
    };

function nonempty(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function nullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function stringList(value: unknown): value is readonly string[] {
  return Array.isArray(value) && value.every((item: unknown) => typeof item === "string");
}

function isChild(value: unknown): value is Child {
  if (typeof value !== "object" || value === null) return false;
  return (
    "childId" in value &&
    nonempty(value.childId) &&
    "ownerFamilyId" in value &&
    nonempty(value.ownerFamilyId) &&
    "nickname" in value &&
    nonempty(value.nickname) &&
    "birthDate" in value &&
    nullableString(value.birthDate) &&
    "ageYears" in value &&
    (value.ageYears === null ||
      (typeof value.ageYears === "number" && Number.isInteger(value.ageYears))) &&
    "gender" in value &&
    (value.gender === "boy" || value.gender === "girl" || value.gender === "undisclosed") &&
    "avatarAssetId" in value &&
    nullableString(value.avatarAssetId) &&
    "status" in value &&
    (value.status === "active" || value.status === "archived") &&
    "revision" in value &&
    typeof value.revision === "number" &&
    Number.isInteger(value.revision) &&
    value.revision >= 1 &&
    "createdAt" in value &&
    nonempty(value.createdAt) &&
    "updatedAt" in value &&
    nonempty(value.updatedAt) &&
    "createdBy" in value &&
    nonempty(value.createdBy) &&
    "dataOrigin" in value &&
    (value.dataOrigin === "synthetic" || value.dataOrigin === "real") &&
    "capabilities" in value &&
    stringList(value.capabilities)
  );
}

export async function fetchChild(childId: string, signal: AbortSignal): Promise<Child> {
  let response: Response;
  try {
    response = await fetch(`/api/v1/children/${encodeURIComponent(childId)}`, {
      credentials: "same-origin",
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal,
    });
  } catch (error) {
    if (signal.aborted) throw error;
    throw new Error("暂时无法核验儿童访问权限，请检查网络后重试。");
  }
  if (response.status === 401) {
    throw new Error("登录已失效，请前往账号重新登录后重试。");
  }
  if (response.status === 403 || response.status === 404) {
    throw new Error("当前账号无法访问这个儿童档案，请由监护人检查授权。");
  }
  if (!response.ok) throw new Error("儿童资料暂时无法加载，请稍后重新核验。");
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new Error("儿童资料暂时无法读取，请重新核验。");
  }
  if (
    typeof value !== "object" ||
    value === null ||
    !("data" in value) ||
    !isChild(value.data) ||
    value.data.childId !== childId
  ) {
    throw new Error("返回的儿童资料不完整或与当前儿童不符，请重新核验。");
  }
  if (value.data.status !== "active") {
    throw new Error("该儿童档案当前不可用于表达，请由监护人检查档案状态。");
  }
  return value.data;
}
