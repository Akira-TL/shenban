from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

from shenban.product.errors import ProductError

MAX_INPUT_BYTES = 5 * 1024 * 1024
MAX_OUTPUT_BYTES = 800 * 1024
MAX_PIXELS = 16 * 1024 * 1024
MAX_DIMENSION = 8192
AVATAR_SIZE = 512


@dataclass(frozen=True)
class ProcessedAvatar:
    payload: bytes
    width: int
    height: int
    mime_type: str


def declared_format(content_type: str) -> str:
    match content_type.strip().lower():
        case "image/jpeg":
            return "JPEG"
        case "image/png":
            return "PNG"
        case "image/webp":
            return "WEBP"
        case _:
            raise ProductError(415, "UNSUPPORTED_MEDIA_TYPE", "请选择JPEG、PNG或WebP图片")


def inspect_image(image: Image.Image, expected: str) -> None:
    if image.format != expected:
        raise ProductError(415, "UNSUPPORTED_MEDIA_TYPE", "图片实际格式与声明类型不符")
    if (
        image.width < 1
        or image.height < 1
        or image.width > MAX_DIMENSION
        or image.height > MAX_DIMENSION
        or image.width * image.height > MAX_PIXELS
    ):
        raise ProductError(422, "VALIDATION_FAILED", "图片像素过大，请选择尺寸较小的图片")
    if getattr(image, "is_animated", False) or getattr(image, "n_frames", 1) != 1:
        raise ProductError(422, "VALIDATION_FAILED", "头像不支持动画或多帧图片")


def process_avatar(payload: bytes, content_type: str) -> ProcessedAvatar:
    if len(payload) > MAX_INPUT_BYTES:
        raise ProductError(413, "PAYLOAD_TOO_LARGE", "原始图片不能超过5 MiB")
    if not payload:
        raise ProductError(422, "VALIDATION_FAILED", "请选择包含有效图像的文件")
    expected = declared_format(content_type)
    try:
        with Image.open(BytesIO(payload), formats=("JPEG", "PNG", "WEBP")) as probe:
            inspect_image(probe, expected)
            probe.verify()
        with Image.open(BytesIO(payload), formats=("JPEG", "PNG", "WEBP")) as source:
            inspect_image(source, expected)
            source.load()
            oriented = ImageOps.exif_transpose(source)
            cropped = ImageOps.fit(oriented.convert("RGBA"), (AVATAR_SIZE, AVATAR_SIZE), Image.Resampling.LANCZOS)
            clean = Image.new("RGBA", (AVATAR_SIZE, AVATAR_SIZE))
            clean.paste(cropped)
            for quality in (90, 80, 70):
                output = BytesIO()
                clean.save(output, format="WEBP", quality=quality, method=6, exact=True)
                result = output.getvalue()
                if len(result) <= MAX_OUTPUT_BYTES:
                    return ProcessedAvatar(result, AVATAR_SIZE, AVATAR_SIZE, "image/webp")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError, EOFError) as error:
        raise ProductError(422, "VALIDATION_FAILED", "无法安全解码这张图片，请重新选择") from error
    raise ProductError(422, "VALIDATION_FAILED", "图片处理结果过大，请选择其他图片")
