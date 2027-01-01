import io

from PIL import Image

from app.services.presets import PLATFORM_PRESETS

# Generous, because stored images have the size of their Platform Preset.
_MAX_PREVIEW_SOURCE_PIXELS = 4 * max(
    width * height for width, height, _name in PLATFORM_PRESETS.values()
)


def resize_to_preset(
    image_bytes: bytes, target_width: int, target_height: int
) -> bytes:
    image = Image.open(io.BytesIO(image_bytes))
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA" if "A" in image.mode else "RGB")

    img_w, img_h = image.size
    scale = max(target_width / img_w, target_height / img_h)
    new_w = int(round(img_w * scale))
    new_h = int(round(img_h * scale))
    image = image.resize((new_w, new_h), Image.Resampling.LANCZOS)

    left = (new_w - target_width) // 2
    top = (new_h - target_height) // 2
    image = image.crop((left, top, left + target_width, top + target_height))

    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def make_preview(image_bytes: bytes) -> bytes:
    """Return the image as a JPEG of at most 512 pixels a side, about 20 KB.

    Raises ValueError for an image far bigger than any Platform Preset.
    """
    image = Image.open(io.BytesIO(image_bytes))
    # Known from the header. Decoding a small file can take gigabytes of memory.
    if image.width * image.height > _MAX_PREVIEW_SOURCE_PIXELS:
        raise ValueError(f"Too big to preview: {image.width}x{image.height}")
    image = image.convert("RGBA")
    image.thumbnail((512, 512), Image.Resampling.LANCZOS)
    # JPEG has no transparency, which would otherwise turn black.
    flat = Image.new("RGB", image.size, "white")
    flat.paste(image, mask=image)

    out = io.BytesIO()
    flat.save(out, format="JPEG", quality=70)
    return out.getvalue()
