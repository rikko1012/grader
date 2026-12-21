"""PrizePicks art checks for rows already bound by provider ID. No identity lookup."""
import re
import unicodedata


def filename_letters(name):
    # Removing non-ASCII characters first would erase the entire accented
    # letter. Decompose it so, for example, Vučević retains both c's.
    return re.sub("[^a-z0-9]", "", unicodedata.normalize("NFD", str(name).lower()))


def pair(player):
    """Only the exact two-player PP composite. Never attach a teammate or a team badge."""
    key = player.get("ppid")
    name = player.get("display_name") or player.get("name")
    url = player.get("image_url")
    if (player.get("combo") is True and isinstance(key, str) and re.fullmatch(r"CMBO_group_[A-Za-z0-9_-]{12,80}", key)
            and isinstance(name, str) and re.fullmatch(r"[^+]{1,80} \+ [^+]{1,80}", name)
            and url == f"https://static.prizepicks.com/images/players/{key}.webp"):
        return url
