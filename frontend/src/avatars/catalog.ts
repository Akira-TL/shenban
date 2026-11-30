import type { AvatarCatalog, AvatarGroup, CatalogAvatar } from "./types.ts";

const catalogUrl = "/assets/avatars/v1/catalog.json";
const identifier = /^[a-z][a-z0-9-]{0,63}$/;
const assetIdentifier = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function exactKeys(value: Record<string, unknown>, keys: readonly string[]): boolean {
  const actual = Object.keys(value);
  return actual.length === keys.length && keys.every((key) => Object.hasOwn(value, key));
}

function text(value: unknown, limit: number): value is string {
  return (
    typeof value === "string" &&
    value.trim().length > 0 &&
    value === value.trim() &&
    [...value].length <= limit &&
    !/[\u0000-\u001f\u007f]/.test(value)
  );
}

function avatar(value: unknown): CatalogAvatar {
  if (
    !record(value) ||
    !exactKeys(value, ["assetId", "slug", "name", "src"]) ||
    typeof value.assetId !== "string" ||
    !assetIdentifier.test(value.assetId) ||
    typeof value.slug !== "string" ||
    !identifier.test(value.slug) ||
    !text(value.name, 24) ||
    (value.src !== `/assets/avatars/v1/${value.slug}.png` &&
      value.src !== `/assets/avatars/v1/${value.slug}.webp`)
  ) {
    throw new Error("头像目录中的图片信息不完整，请重新加载。");
  }
  return {
    assetId: value.assetId,
    slug: value.slug,
    name: value.name,
    src: value.src,
  };
}

function group(value: unknown): AvatarGroup {
  if (
    !record(value) ||
    !exactKeys(value, ["groupId", "title", "avatars"]) ||
    typeof value.groupId !== "string" ||
    !identifier.test(value.groupId) ||
    !text(value.title, 40) ||
    !Array.isArray(value.avatars) ||
    value.avatars.length !== 3
  ) {
    throw new Error("头像分组信息不完整，请重新加载。");
  }
  return {
    groupId: value.groupId,
    title: value.title,
    avatars: value.avatars.map((value: unknown) => avatar(value)),
  };
}

function parseCatalog(value: unknown): AvatarCatalog {
  if (
    !record(value) ||
    !exactKeys(value, ["schemaVersion", "version", "groups"]) ||
    value.schemaVersion !== 1 ||
    value.version !== "avatars-v1" ||
    !Array.isArray(value.groups) ||
    value.groups.length !== 3
  ) {
    throw new Error("头像目录版本不符合要求，请重新加载。");
  }
  const groups = value.groups.map((value: unknown) => group(value));
  const avatars = groups.flatMap((value) => value.avatars);
  if (
    new Set(groups.map((value) => value.groupId)).size !== 3 ||
    new Set(avatars.map((value) => value.assetId)).size !== 9 ||
    new Set(avatars.map((value) => value.slug)).size !== 9
  ) {
    throw new Error("头像目录存在重复项目，请重新加载。");
  }
  return { schemaVersion: 1, version: "avatars-v1", groups };
}

export async function loadCatalog(signal: AbortSignal): Promise<AvatarCatalog> {
  let response: Response;
  try {
    response = await fetch(catalogUrl, {
      method: "GET",
      mode: "same-origin",
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
      headers: { Accept: "application/json" },
      signal: AbortSignal.any([signal, AbortSignal.timeout(10_000)]),
    });
  } catch {
    throw new Error("头像目录暂时无法读取，请检查网络后重试。");
  }
  if (!response.ok || !response.headers.get("Content-Type")?.includes("application/json")) {
    throw new Error("暂时无法读取头像目录，请重试或选择测试图片。");
  }
  let raw: string;
  try {
    raw = await response.text();
  } catch {
    throw new Error("头像目录未能完整载入，请重新加载。");
  }
  if (raw.length > 65_536) throw new Error("头像目录大小异常，请稍后重试。");
  let value: unknown;
  try {
    value = JSON.parse(raw) as unknown;
  } catch {
    throw new Error("头像目录无法读取，请重新加载。");
  }
  return parseCatalog(value);
}
