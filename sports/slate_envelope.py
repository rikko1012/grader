"""Check explicit completeness markers on existing provider replies only."""

FLAGS = ("has_more", "partial", "truncated", "next_page", "error", "errors")
FIELDS = frozenset(FLAGS + ("total_pages", "current_page", "total_count", "meta", "pagination", "links"))


def observe(page, key, array, item, start):
    """Keep only page metadata. Never collect an error payload or an offer array."""
    if key not in FIELDS:
        return
    if array:
        if key not in ("errors", "error") or item is not start:
            raise ValueError("invalid or incomplete provider slate")
    elif key in FLAGS:
        if item:
            raise ValueError("incomplete provider slate")
    else:
        page[key] = item


def check(envelope, size):
    """An explicit partial response cannot confirm withdrawals or a zero count."""
    links = envelope.get("links", {})
    meta = envelope.get("meta", {})
    if (not isinstance(links, dict) or any(links.get(k) for k in ("next", "prev", "previous"))
            or not isinstance(meta, dict)):
        raise ValueError("incomplete slate links")
    for page in (envelope, meta, envelope.get("pagination", {}), meta.get("pagination", {})):
        if (not isinstance(page, dict) or any(page.get(k) for k in FLAGS)
                or page.get("current_page") not in (None, 1) or page.get("total_pages") not in (None, 1)
                or page.get("total_count") not in (None, size)):
            raise ValueError("incomplete provider slate")
