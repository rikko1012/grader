"""A completed background read must not yank a member back mid-swipe."""
import pytest

from tests.test_page_restart_1223 import HUB, NODE, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")


@pytest.mark.parametrize("width", [320, 440])
def test_phone_swipe_while_board_finishes_and_rotate(tmp_path, width):
    run("""
let active="nhl", rect={left:0,right:204}, offset=0, onResize;
const window={innerWidth:WIDTH,addEventListener:(name,fn)=>{if(name==="resize")onResize=fn}};
const afterFrame=(_,fn)=>fn();
const strip={
  get scrollLeft(){return offset},
  set scrollLeft(x){offset=Math.max(0,Math.min(Math.round(x),this.scrollWidth-this.clientWidth))},
  get clientWidth(){return rect.right}, scrollWidth:839,
  getBoundingClientRect(){return rect},
  querySelector(){return !active?null:{dataset:{id:active},getBoundingClientRect:()=>{
    const left=(active==="nhl"?774.84:55)-offset;
    return {left,right:left+47.98};
  }}},
};
const $=id=>id==="hub-sports"?strip:null;
""".replace("WIDTH", str(width)) + cut(HUB, "function fitStrip()", "function syncFields(") + """
fitStrip();
assert.ok(offset>=625);
const selectedOffset=offset;
strip.scrollLeft=0;  // Swipe back toward the first tab while NHL inventory finishes.
fitStrip();fitStrip();
assert.equal(offset,0,'a passive inventory repaint stole the swipe');
strip.scrollLeft=147; // Keyboard browsing to another tab also changes scrollLeft.
fitStrip();assert.equal(offset,147);
active="cs2";fitStrip();assert.equal(offset,47);
strip.scrollLeft=360;fitStrip();assert.equal(offset,360);
active="nhl";fitStrip();assert.equal(offset,selectedOffset);
strip.scrollLeft=0;
assert.equal(typeof onResize,"function");
onResize();assert.equal(offset,0,'a vertical-only resize should not fight horizontal scrolling');
window.innerWidth=800;rect.right=468;onResize();
assert.ok(offset>=361 && offset<=363,'rotation must bring the active league back into view');
rect.right=0;strip.scrollLeft=0;onResize();assert.equal(offset,0);
active=null;fitStrip();
""", tmp_path)
