import { sameId } from "../grants/api/primitives.ts";

export type PresetKey = "standard" | "sunshine" | "gentle" | "energetic";

interface PresetReference {
  readonly voiceId: string;
  readonly versionId: string;
  readonly presetKey?: PresetKey;
}

const standardVoiceId = "ff3b1d20-e351-49f8-b3fc-302a91840fb1";
const standardVersionId = "536b81c1-a3d1-49c2-a973-49aff85478ab";

export function isPresetKey(value: unknown): value is PresetKey {
  return (
    value === "standard" || value === "sunshine" || value === "gentle" || value === "energetic"
  );
}

export function isStandardPreset(preset: PresetReference): boolean {
  return preset.presetKey === undefined
    ? sameId(preset.voiceId, standardVoiceId) && sameId(preset.versionId, standardVersionId)
    : preset.presetKey === "standard";
}

export function findStandardPreset<T extends PresetReference>(
  presets: readonly T[],
): T | undefined {
  return (
    presets.find(({ presetKey }) => presetKey === "standard") ??
    (presets.length === 1 ? presets.find(isStandardPreset) : undefined)
  );
}
