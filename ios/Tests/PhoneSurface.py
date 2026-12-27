"""Exercise the compiled-in WKWebView scripts against a local phone-sized DOM.
Optional developer check: python -m playwright install webkit, then python ios/Tests/PhoneSurface.py.
All browser requests are answered in memory, including the HTTPS origin.
"""
from pathlib import Path
import sys
import json
import plistlib

ROOT = Path(__file__).resolve().parents[1] / 'Grader'
BOARD = (ROOT / 'Board.swift').read_text(encoding='utf8')


def source(name):
    begin = 'static let ' + name + ' = #"""\n'
    assert BOARD.count(begin) == 1
    return BOARD.split(begin, 1)[1].split('"""#', 1)[0]


def verify_assets():
    info = plistlib.loads((ROOT / 'Info.plist').read_bytes())
    color = info['UILaunchScreen']['UIColorName']
    assets = ROOT / 'Assets.xcassets'
    launch = json.loads((assets / (color + '.colorset') / 'Contents.json').read_text())
    c = launch['colors'][0]['color']['components']
    ink = (ROOT / 'Detail.swift').read_text(encoding='utf8')
    assert f"base=Color(red:{c['red']},green:{c['green']},blue:{c['blue']})" in ink
    mark = assets / 'GraderMark.imageset'
    filename = json.loads((mark / 'Contents.json').read_text())['images'][0]['filename']
    assert (mark / filename).read_bytes().startswith(b'\x89PNG\r\n\x1a\n')


def exercise(browser):
    device = browser.new_context(viewport={'width': 375, 'height': 667}, has_touch=True, is_mobile=True)
    page = device.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html',
                                                   body='<!DOCTYPE html><meta name="viewport" content="width=device-width"><body></body>'))
    page.add_init_script('''window.events=[];window.webkit={messageHandlers:{
        propGraderResearch:{postMessage:evt=>window.events.push(evt)}
    }};''')

    def visit(host, content):
        page.goto('https://' + host + '/')
        page.evaluate("html=>document.body.innerHTML=html", content)
        page.evaluate(source('install'))

    refresh = 'async()=>{' + source('refresh') + '}'
    paint = 'async()=>{' + source('firstPaint') + '}'
    visit('example.org', '<div id="tour"></div>')
    assert page.evaluate('events') == []
    visit('propsgrader.com', '<div id="tour"><button>Get started</button></div>')
    assert page.evaluate('events') == [{'action': 'pullOwner', 'inside': True}]
    assert page.evaluate(refresh) is True  # never drop progress by refreshing a tour
    assert page.evaluate(paint) is True
    page.evaluate("document.querySelector('button').click()")
    assert 'gesture' not in [e['action'] for e in page.evaluate('events')]
    page.locator('button').tap()
    assert page.evaluate("events.filter(e=>e.action==='gesture').length") == 1

    visit('cs2-scout.onrender.com', '<section id="u-hub"><button data-hub="refresh" class="h-refresh">Refresh</button></section>')
    assert page.evaluate("events[0].inside") is False
    page.evaluate("""() => {
        const hub=document.getElementById('u-hub');
        window.count=0;
        const b=hub.querySelector('button');
        b.onclick=()=>{count++;b.setAttribute('aria-busy','true');setTimeout(()=>b.setAttribute('aria-busy','false'),90);};
        hub.insertAdjacentHTML('afterbegin','<i class="fe-pull" hidden></i>');
    }""")
    page.wait_for_function("events.at(-1)?.inside===true")
    assert page.evaluate("async()=>{const pull="+refresh+";return await Promise.all([pull(),pull()]);}") == [True, True]
    assert page.evaluate("count===1 && !document.querySelector('[aria-busy=true]')")
    page.evaluate("""document.getElementById('u-hub').insertAdjacentHTML('beforeend',
        '<button data-hub="refresh-markets" onclick="count+=10">Markets</button>')""")
    assert page.evaluate(refresh) and page.evaluate("count") == 11
    page.evaluate("document.querySelector('.fe-pull').remove()")
    page.wait_for_function("events.at(-1)?.inside===false")
    page.evaluate("document.getElementById('u-hub').hidden=true")
    assert page.evaluate(refresh) is False
    assert not errors, errors
    device.close()


if __name__ == '__main__':
    verify_assets()
    from playwright.sync_api import sync_playwright
    with sync_playwright() as tools:
        for engine in sys.argv[1:] or ['webkit']:
            browser = getattr(tools, engine).launch()
            try:
                exercise(browser)
            finally:
                browser.close()
            print(engine, 'passed launch color, first frame, trusted gestures, tour and board refresh checks.')
