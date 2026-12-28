"""Shared, lazy image readers for portraits and member photos.

Use specific buffer readers only. Loading the header creates a libvips pipeline.
The caller checks dimensions before requesting pixels or saving an image.
"""
import pyvips as vips

# The cache warmer and upload handler already limit concurrency. Never keep
# a completed upload in the native operation cache or fan out across CPUs.
vips.cache_set_max(0)
vips.concurrency_set(1)


def identify(raw):
    if not isinstance(raw, (bytes, bytearray)):
        return None
    if raw.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return "WEBP"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "GIF"
    return None


def header(raw, fmt, *, shrink=1):
    opts = {"access": "sequential", "fail_on": "error"}
    if fmt == "JPEG":
        return vips.Image.jpegload_buffer(raw, shrink=shrink, **opts)
    if fmt == "PNG":
        return vips.Image.pngload_buffer(raw, **opts)
    if fmt == "WEBP":
        return vips.Image.webpload_buffer(raw, n=1, **opts)
    if fmt == "GIF":
        return vips.Image.gifload_buffer(raw, n=1, **opts)
    raise ValueError("unsupported image")


def jpeg_draft(raw, im, target):
    # Decode directly at the largest supported reduction that keeps the
    # short side at least target pixels, without allocating the original.
    factor = min(im.width, im.height) // target
    for shrink in (8, 4, 2):
        if factor >= shrink:
            return header(raw, "JPEG", shrink=shrink)
    return im


def resize(im, width, height):
    """Lanczos resize with premultiplied alpha to avoid transparent edge halos."""
    if (im.width, im.height) == (width, height):
        return im
    alpha = im.hasalpha()
    src = im.premultiply() if alpha else im
    out = src.resize(width / im.width, vscale=height / im.height, kernel="lanczos3")
    return out.unpremultiply().cast("uchar") if alpha else out


def fit(im, box):
    scale = min(1, box / max(im.width, im.height))
    return resize(im, max(1, round(im.width * scale)), max(1, round(im.height * scale)))


def centered(im, side):
    return im.embed((side - im.width) // 2, (side - im.height) // 2, side, side, extend="black")
