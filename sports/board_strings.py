"""Share repeated string values within one cached JSON board, as the decoder does for keys."""
import json
import os


_LIMIT = 8192


class _Strings:
    """A short-lived table of references, never a global intern pool or a second board."""

    def __init__(self):
        self.values = {}

    def __call__(self, obj, depth=0):
        # object_hook receives each dictionary exactly once, children first.
        # Arrays don't get hooks. Walk their direct strings and nested arrays
        # in place, skipping already handled dictionaries and very deep arrays.
        values = self.values
        for key, value in (obj.items() if type(obj) is dict else enumerate(obj)):
            if type(value) is str and 1 < len(value) <= 128:
                if len(values) >= _LIMIT:
                    values.clear()
                obj[key] = values.setdefault(value, value)
            elif type(value) is list and depth < 8:
                self(value, depth + 1)
        return obj


def loads(text):
    if os.environ.get("SPORTS_COMPACT_BOARD_STRINGS_1229", "1") != "1":
        return json.loads(text)
    return json.loads(text, object_hook=_Strings())
