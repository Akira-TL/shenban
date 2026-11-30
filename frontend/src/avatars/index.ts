import { AvatarPicker } from "./picker.ts";
import type { AvatarPickerOptions, AvatarSelection } from "./types.ts";
import "./styles.css";

export type { AvatarPickerOptions, AvatarSelection } from "./types.ts";

let activePicker: AvatarPicker | null = null;

export async function openAvatarPicker(
  current: AvatarSelection | null,
  options?: AvatarPickerOptions,
): Promise<AvatarSelection | null> {
  activePicker?.cancel();
  return new Promise((resolve) => {
    const picker = new AvatarPicker(current, options ?? {}, (selection) => {
      if (activePicker === picker) activePicker = null;
      resolve(selection);
    });
    activePicker = picker;
    picker.open();
  });
}

export function releaseAvatarSelection(value: AvatarSelection | null): void {
  if (value?.kind === "photo") URL.revokeObjectURL(value.previewUrl);
}
