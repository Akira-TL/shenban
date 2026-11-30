interface Dimensions {
  readonly width: number;
  readonly height: number;
}

function jpegDimensions(bytes: Uint8Array): Dimensions | null {
  const data = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let position = 2;
  while (position + 3 < bytes.length) {
    if (bytes[position] !== 0xff) return null;
    while (bytes[position] === 0xff) position += 1;
    const marker = bytes[position];
    position += 1;
    if (marker === undefined || marker === 0xd9 || marker === 0xda) return null;
    if (marker === 0x01 || (marker >= 0xd0 && marker <= 0xd8)) continue;
    if (position + 2 > bytes.length) return null;
    const length = data.getUint16(position);
    if (length < 2 || position + length > bytes.length) return null;
    if (
      [0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf].includes(
        marker,
      )
    ) {
      if (length < 8) return null;
      return { width: data.getUint16(position + 5), height: data.getUint16(position + 3) };
    }
    position += length;
  }
  return null;
}

function webpDimensions(bytes: Uint8Array): Dimensions | null {
  if (bytes.length < 20) return null;
  const data = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const end = data.getUint32(4, true) + 8;
  if (end > bytes.length) return null;
  let position = 12;
  while (position + 8 <= end) {
    const tag = String.fromCharCode(...bytes.slice(position, position + 4));
    const size = data.getUint32(position + 4, true);
    position += 8;
    if (position + size > end) return null;
    if (tag === "VP8X" && size >= 10) {
      return {
        width: (data.getUint32(position + 4, true) & 0x00ffffff) + 1,
        height: (data.getUint32(position + 6, true) >>> 8) + 1,
      };
    }
    if (tag === "VP8L" && size >= 5 && bytes[position] === 0x2f) {
      const packed = data.getUint32(position + 1, true);
      return { width: (packed & 0x3fff) + 1, height: ((packed >>> 14) & 0x3fff) + 1 };
    }
    if (
      tag === "VP8 " &&
      size >= 10 &&
      bytes[position + 3] === 0x9d &&
      bytes[position + 4] === 0x01 &&
      bytes[position + 5] === 0x2a
    ) {
      return {
        width: data.getUint16(position + 6, true) & 0x3fff,
        height: data.getUint16(position + 8, true) & 0x3fff,
      };
    }
    position += size + (size % 2);
  }
  return null;
}

export function checkDimensions(bytes: Uint8Array, type: string): void {
  let dimensions: Dimensions | null = null;
  if (type === "image/jpeg") dimensions = jpegDimensions(bytes);
  if (type === "image/webp") dimensions = webpDimensions(bytes);
  if (type === "image/png" && bytes.length >= 24) {
    const data = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    if (data.getUint32(12) === 0x49484452) {
      dimensions = { width: data.getUint32(16), height: data.getUint32(20) };
    }
  }
  if (!dimensions || !dimensions.width || !dimensions.height) {
    throw new Error("图片尺寸信息无效，请重新选择完整的测试图片。");
  }
  if (
    dimensions.width > 16_384 ||
    dimensions.height > 16_384 ||
    dimensions.width * dimensions.height > 40_000_000
  ) {
    throw new Error("图片像素过大，请选择不超过 4000 万像素、单边不超过 16384 像素的图片。");
  }
}
