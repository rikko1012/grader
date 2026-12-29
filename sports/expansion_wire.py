"""Keep a single generation per file and bound the scratch space for serving a slate."""
import io
import json
import os
import threading
from functools import lru_cache, wraps
from itertools import islice


def bounded():
    return os.getenv("SPORTS_BOUNDED_EXPANSION", "1") != "0"


def latest(loader):
    """Replace a parsed file *before* loading its successor. Never keep two full soccer slates.

    Readers that already hold a snapshot finish normally. A failed parse leaves a miss
    for the next request. The path bound covers both sports even with changing data roots.
    """
    if not bounded():
        return lru_cache(maxsize=2)(loader)
    lock = threading.Lock()
    slots = {}

    @wraps(loader)
    def get(path, stamp, size):
        with lock:
            key = (path, stamp, size)
            if key in slots:
                return slots[key]
            for old in tuple(slots):
                if old[0] == path:
                    del slots[old]
            while len(slots) >= 2:
                del slots[next(iter(slots))]
            value = loader(path, stamp, size)
            slots[key] = value
            return value

    def clear():
        with lock:
            slots.clear()

    get.cache_clear = clear
    return get


_CHUNK = 64
_COMPACT_AT = 15 * 1024 * 1024
_TAB_TO_SPACE = bytes.maketrans(b'\t', b' ')


def _finish_spacing(target, compact):
    """Resolve separator tabs in place without holding a second slate.

    JSON escapes every tab in string data. Only our separators can contain raw
    tabs, each exactly as wide as a normal space. Writes never overtake reads.
    """
    end = target.tell()
    read = write = 0
    while read < end:
        target.seek(read)
        block = target.read(65536)
        read += len(block)
        target.seek(write)
        write += target.write(block.translate(None, b'\t') if compact else block.translate(_TAB_TO_SPACE))
    target.truncate()


def _encode(doc, compact, default, stop=None):
    """Use the standard JSON encoder on bounded groups in insertion order.

    The default ASCII escapes let us splice array/object interiors exactly,
    including quotes, newlines and non-ASCII names. No unescaped raw fragments.
    """
    sep, kv = (b',', b':') if compact else (b', ', b': ')
    options = dict(default=default, separators=(',', ':') if compact else None)
    if stop is not None:
        sep, kv = b',\t', b':\t'
        options['separators'] = (',\t', ':\t')
    with io.BytesIO() as target:
        target.write(b'{')
        for i, (key, value) in enumerate(doc.items()):
            if i:
                target.write(sep)
            target.write(json.dumps(key).encode('ascii'))
            target.write(kv)
            if not isinstance(value, (dict, list)) or len(value) <= _CHUNK:
                target.write(json.dumps(value, **options).encode('ascii'))
            else:
                mapping = isinstance(value, dict)
                it = iter(value.items() if mapping else value)
                convert = dict if mapping else list
                target.write(b'{' if mapping else b'[')
                for index in range(0, len(value), _CHUNK):
                    if index:
                        target.write(sep)
                    group = convert(islice(it, _CHUNK))
                    encoded = json.dumps(group, **options).encode('ascii')
                    target.write(memoryview(encoded)[1:-1])
                    if stop is not None and target.tell() > stop:
                        # Keep the encoded prefix and finish directly in compact form.
                        _finish_spacing(target, True)
                        stop = None
                        sep, kv = b',', b':'
                        options['separators'] = (',', ':')
                target.write(b'}' if mapping else b']')
        target.write(b'}')
        if stop is not None:
            _finish_spacing(target, target.tell() > stop)
        return target.getvalue()


def encode(doc, *, research=False, sport=None):
    """Preserve compact board and standard research bytes, down to the soccer size boundary."""
    default = str if research else None
    limit = _COMPACT_AT if research and sport == 'soccer' else None
    if not bounded() or not isinstance(doc, dict) or not all(isinstance(k, str) for k in doc):
        raw = json.dumps(doc, default=default, separators=None if research else (',', ':')).encode()
        if limit is None or len(raw) <= limit:
            return raw
        return json.dumps(doc, default=default, separators=(',', ':')).encode()
    return _encode(doc, not research, default, limit)
