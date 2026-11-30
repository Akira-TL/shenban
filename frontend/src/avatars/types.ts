export type AvatarSelection =
  | {
      readonly kind: "builtin";
      readonly assetId: string;
      readonly label: string;
      readonly previewUrl: string;
    }
  | {
      readonly kind: "photo";
      readonly file: File;
      readonly label: string;
      readonly previewUrl: string;
    };

export interface AvatarPickerOptions {
  readonly allowPhoto?: boolean;
  readonly notice?: string;
}

export interface CatalogAvatar {
  readonly assetId: string;
  readonly slug: string;
  readonly name: string;
  readonly src: string;
}

export interface AvatarGroup {
  readonly groupId: string;
  readonly title: string;
  readonly avatars: readonly CatalogAvatar[];
}

export interface AvatarCatalog {
  readonly schemaVersion: 1;
  readonly version: "avatars-v1";
  readonly groups: readonly AvatarGroup[];
}

export type AvatarSource = "builtin" | "album" | "camera";

export interface CropPosition {
  readonly zoom: number;
  readonly horizontal: number;
  readonly vertical: number;
}

export interface DecodedPhoto {
  readonly bitmap: ImageBitmap;
  readonly width: number;
  readonly height: number;
}
