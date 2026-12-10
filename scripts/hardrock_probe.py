"""One ordinary Hard Rock page read; diagnostics only, no store or board writes."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sports import net
from sports.books import hardrock as hr


def main():
    stage = 'ladder'
    try:
        lad = hr.ladder(net.get(hr.BASE + hr.LADDER_PATH, tries=1, timeout=12, max_bytes=hr.MAX_BYTES).json())
        stage = 'events'
        body = net.get(hr.BASE + hr.EVENTS_PATH, params={
            'compIds': hr.COMP['nfl'], 'segment': hr.state(), 'region': 'us', 'language': 'enus',
            'outright': 'false', 'inplay': 'false', 'limit': 1, 'offset': 0,
        }, tries=1, timeout=20, max_bytes=hr.MAX_BYTES).json()
        count, games = hr.page_events(body)
        now = datetime.now(timezone.utc)
        sides = []
        for game in games:
            event = hr.event_of(game, 'nfl', now)
            if event:
                sides.extend(hr.parse_props(game, event, 'nfl', lad))
        print(json.dumps({'ok': True, 'at': now.isoformat(), 'games': count, 'sample_games': len(games),
                          'sample_priced_sides': len(sides), 'markets': sorted({r['market'] for r in sides})}))
        return 0
    except Exception as error:
        print(json.dumps({'ok': False, 'stage': stage, 'http_status': getattr(error, 'status', None),
                          'error': type(error).__name__}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
