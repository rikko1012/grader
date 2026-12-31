"""The confirmation should follow a successful save of one verified player."""
from tests.test_starred_strip_1224_browser import (  # noqa: F401
    engine, env, line, open_page,
)


def test_one_confirmation_per_verified_athlete_across_apps(open_page):  # noqa: F811
    a = line(1, "Marlon Reyes", "one")
    b = line(2, "Marlon Reyes", "two", app="underdog", stat="rebounds", label="Rebounds")
    other = line(3, "Teo Lindqvist", "three")
    for r in (a, b):
        r["player"]["group"] = "nba:group:reyes"
    p = open_page([a, b, other], ["nba|player3"], path="/#/board?sport=nba")
    p.emulate_media(reduced_motion="no-preference")
    p.wait_for_function("GraderBell().records.filter(r=>r.sport==='nba').length === 3")
    p.evaluate("""() => {
        const original=Element.prototype.animate;
        window.saved=[];
        Element.prototype.animate=function(...args){
            if(this.matches('#hub-rows .h-star'))
                saved.push([this.getAttribute('aria-pressed'),Array.from(GraderBell().watch).sort()]);
            return original.apply(this,args);
        };
    }""")
    buttons = p.locator('#hub-rows .h-star[aria-label="Watch Marlon Reyes"]')
    buttons.first.wait_for(state="visible")
    assert p.evaluate("GraderBell().watch") == ["nba|player3"]
    buttons.first.click()
    p.wait_for_function("GraderBell().watch.length === 3")
    expected = ["nba|player1", "nba|player2", "nba|player3"]
    assert p.evaluate("window.saved") == [["true", expected]]
    assert buttons.evaluate_all("xs=>xs.length>0 && xs.every(x=>x.getAttribute('aria-pressed')==='true')")
    buttons.last.click()
    p.wait_for_function("GraderBell().watch.length === 1")
    assert p.evaluate("GraderBell().watch") == ["nba|player3"]
    assert p.evaluate("window.saved") == [["true", expected]]
    assert buttons.evaluate_all("xs=>xs.length>0 && xs.every(x=>x.getAttribute('aria-pressed')==='false')")
