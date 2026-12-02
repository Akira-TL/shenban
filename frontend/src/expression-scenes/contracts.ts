import { isUuid } from "../member-invitations/primitives.ts";

export interface SceneContent {
  readonly name: string;
  readonly phrases: readonly string[];
}

export interface Scene extends SceneContent {
  readonly sceneId: string;
  readonly childId: string | null;
  readonly source: "system" | "custom";
  readonly revision: number;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly createdBy: string;
  readonly dataOrigin: "synthetic" | "real";
}

export type SceneScope = { readonly childId: string | null };
export function booksPath(scope: SceneScope | null): string | null {
  return scope && isUuid(scope.childId)
    ? "/books?" + new URLSearchParams({ childId: scope.childId })
    : null;
}
export type SceneChange =
  | { readonly kind: "create"; readonly content: SceneContent }
  | { readonly kind: "update"; readonly base: Scene; readonly content: SceneContent }
  | { readonly kind: "delete"; readonly base: Scene };

export function sceneScope(search: string, allowed: boolean): SceneScope | null {
  if (!allowed) return null;
  const query = new URLSearchParams(search);
  const ids = query.getAll("childId");
  if (!ids.length && !query.has("context")) return { childId: null };
  const id = ids[0];
  return ids.length === 1 && isUuid(id) ? { childId: id.toLowerCase() } : null;
}

export function normalize(value: string): string {
  return value.trim().normalize("NFC");
}

export function sceneContent(
  name: string,
  lines: string,
  scenes: readonly Scene[],
  editing?: string,
): SceneContent {
  const title = normalize(name);
  if (!title || [...title].length > 12) throw new Error("请填写 1 至 12 个字的场景名称。");
  if (scenes.some((item) => item.sceneId !== editing && item.name === title))
    throw new Error("已有同名场景，请换一个名字。");
  const phrases = lines.trim().split(/\r?\n/).map(normalize);
  if (phrases.length < 1 || phrases.length > 4 || phrases.some((item) => !item))
    throw new Error("请填写 1 至 4 条短语，每行一条，不留空行。");
  if (phrases.some((item) => [...item].length > 30)) throw new Error("每条短语最多 30 个字。");
  return { name: title, phrases };
}
