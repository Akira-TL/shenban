import type { CropPosition, DecodedPhoto } from "./types.ts";
import { checkDimensions } from "./media/dimensions.ts";

const maxInputBytes = 5 * 1024 * 1024;
const maxOutputBytes = 800 * 1024;
const maxPixels = 40_000_000;
const maxDimension = 16_384;
const acceptedTypes = new Set(["image/jpeg", "image/png", "image/webp"]);

function detectedType(bytes: Uint8Array): string | null {
  if (bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) return "image/jpeg";
  if (
    bytes[0] === 0x89 &&
    bytes[1] === 0x50 &&
    bytes[2] === 0x4e &&
    bytes[3] === 0x47 &&
    bytes[4] === 0x0d &&
    bytes[5] === 0x0a &&
    bytes[6] === 0x1a &&
    bytes[7] === 0x0a
  ) {
    return "image/png";
  }
  if (
    bytes[0] === 0x52 &&
    bytes[1] === 0x49 &&
    bytes[2] === 0x46 &&
    bytes[3] === 0x46 &&
    bytes[8] === 0x57 &&
    bytes[9] === 0x45 &&
    bytes[10] === 0x42 &&
    bytes[11] === 0x50
  ) {
    return "image/webp";
  }
  return null;
}

export async function decodePhoto(file: File): Promise<DecodedPhoto> {
  if (!file.size || file.size > maxInputBytes) {
    throw new Error("请选择不超过 5 MiB 的有效测试图片。");
  }
  if (file.type && !acceptedTypes.has(file.type.toLowerCase())) {
    throw new Error("只支持 JPEG、PNG 或 WebP 图片，不支持 SVG 和 GIF。");
  }
  let bytes: Uint8Array;
  try {
    bytes = new Uint8Array(await file.arrayBuffer());
  } catch {
    throw new Error("无法读取测试图片，请重新选择。");
  }
  const type = detectedType(bytes);
  if (!type || (file.type && file.type.toLowerCase() !== type)) {
    throw new Error("图片的实际格式不符合要求，请重新选择 JPEG、PNG 或 WebP 图片。");
  }
  checkDimensions(bytes, type);
  let bitmap: ImageBitmap;
  try {
    bitmap = await createImageBitmap(new Blob([file], { type }), {
      imageOrientation: "from-image",
    });
  } catch {
    throw new Error("浏览器无法解码这张图片，请选择完整、有效的测试图片。");
  }
  if (
    !bitmap.width ||
    !bitmap.height ||
    bitmap.width > maxDimension ||
    bitmap.height > maxDimension ||
    bitmap.width * bitmap.height > maxPixels
  ) {
    bitmap.close();
    throw new Error("图片像素过大，请选择不超过 4000 万像素、单边不超过 16384 像素的图片。");
  }
  return { bitmap, width: bitmap.width, height: bitmap.height };
}

export function paintCrop(
  canvas: HTMLCanvasElement,
  photo: DecodedPhoto,
  position: CropPosition,
): void {
  const context = canvas.getContext("2d");
  if (!context) throw new Error("当前浏览器无法处理图片，请改选虚拟头像。");
  const side = Math.min(photo.width, photo.height) / position.zoom;
  const left = (photo.width - side) * (position.horizontal / 100);
  const top = (photo.height - side) * (position.vertical / 100);
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.imageSmoothingEnabled = true;
  context.imageSmoothingQuality = "high";
  context.drawImage(photo.bitmap, left, top, side, side, 0, 0, canvas.width, canvas.height);
}

export function canvasBlob(canvas: HTMLCanvasElement, quality: number): Promise<Blob> {
  return new Promise((resolve, reject) => {
    try {
      canvas.toBlob(
        (blob) => {
          if (!blob || (blob.type !== "image/webp" && blob.type !== "image/png")) {
            reject(new Error("图片处理失败，请重试或选择虚拟头像。"));
            return;
          }
          resolve(blob);
        },
        "image/webp",
        quality,
      );
    } catch {
      reject(new Error("图片无法安全处理，请换一张测试图片。"));
    }
  });
}

export function photoFile(blob: Blob, source: "avatar" | "camera"): File {
  if (blob.type !== "image/webp" && blob.type !== "image/png") {
    throw new Error("生成图片的媒体类型不正确，请重新选择。");
  }
  const extension = blob.type === "image/webp" ? "webp" : "png";
  return new File([blob], `${source}-test.${extension}`, { type: blob.type });
}

export async function exportPhoto(photo: DecodedPhoto, position: CropPosition): Promise<File> {
  const canvas = document.createElement("canvas");
  canvas.width = 512;
  canvas.height = 512;
  paintCrop(canvas, photo, position);
  for (const quality of [0.92, 0.82, 0.7, 0.55]) {
    const blob = await canvasBlob(canvas, quality);
    if (blob.size > 0 && blob.size <= maxOutputBytes) {
      return photoFile(blob, "avatar");
    }
  }
  throw new Error("处理后的图片仍超过 800 KiB，请选择细节较少的测试图片。");
}
