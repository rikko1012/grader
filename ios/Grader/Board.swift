import Foundation
import WebKit

// Attach iPhone tools to the existing site. Never redraw a board, card, chart or slip here.
enum PhoneBridge {
    static let name="propGraderResearch"
    static let install = #"""
    (() => {
      if (location.protocol!=='https:' || !['cs2-scout.onrender.com','propsgrader.com','www.propsgrader.com'].includes(location.hostname)) return;
      const send = body => window.webkit.messageHandlers.propGraderResearch.postMessage(body);
      const text = s => String(s ?? '').slice(0,110);
      document.addEventListener('click',e=>{
        if(e.isTrusted && e.target.closest?.('a,button,[role="button"]'))send({action:'gesture'});
      },true);
      // Read the site's accepted card at tap time. A hidden, loading or replaced card has no study.
      function currentCard() {
        const box=document.getElementById('hub-detail');
        if (!box?.getClientRects().length || box.closest('[hidden]') || getComputedStyle(box).visibility!=='visible') return;
        const doc=box.querySelector(':scope > .h-card-head')?.__v3Card?.doc, r=doc?.record;
        if (!r?.player?.name || !r.market || !Number.isFinite(r.offer?.line) || Math.abs(r.offer.line)>10000) return;
        const key=[r.sport,r.offer.platform,r.offer.offer_id].join('|');
        const selected=box.querySelector('#hub-card-line')?.value;
        if ((box.dataset.id && box.dataset.id!==key) || (selected && selected!==key)) return;
        return doc;
      }
      function openLab() {
        const doc=currentCard(), r=doc?.record;
        if (!r) {send({action:'lab'});return;}
        const list=doc.history?.series?.length ? doc.history.series : doc.history?.hltv_series;
        const samples=(Array.isArray(list)?list:[])
          .filter(g=>Number.isFinite(g?.value) && Math.abs(g.value)<=10000).slice(0,20)
          .map(g=>({label:text([text(g.date).replace(/^(\d{4}-\d{2}-\d{2})T.*/,'$1'),g.opponent||g.opp].filter(Boolean).join(' · ')),value:g.value})).reverse();
        const study={title:text(r.player.name),subtitle:text([r.market.stat_label||r.market.stat,
          r.market.period_label||r.market.period,r.offer.platform_label||r.offer.platform].filter(Boolean).join(' · ')),
          sport:text(r.sport),player:text(r.player.key),stat:text(r.market.stat),period:text(r.market.period),
          book:text(r.offer.platform),target:r.offer.line,samples};
        const scope=doc.history?.scope || r.history?.scope;
        if (r.sport==='soccer' && scope==='regulation') {
          study.historyNote='Historical soccer results cover regulation time.';
          if (r.market.period==='full_game') study.historyNote+=' The app’s full-match settlement rules still apply.';
        }
        send({action:'lab',study});
      }
      const listen = (node,fn) => node.addEventListener('click',e=>{
        if (!e.isTrusted) return;
        e.preventDefault(); e.stopPropagation();fn();
      });
      const chart='<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 16.5h14M5.5 13.5V9M10 13.5V4M14.5 13.5V7"/></svg>';
      const options='<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 6h3m3 0h8M3 14h8m3 0h3"/><circle cx="7.5" cy="6" r="1.5"/><circle cx="12.5" cy="14" r="1.5"/></svg>';
      function button(label,style,fn,icon='') {
        const b=document.createElement('button');b.type='button';b.className=style;b.dataset.pgIos='1';
        const span=document.createElement('span');span.textContent=label;
        if (icon) b.innerHTML=icon;
        b.appendChild(span);listen(b,fn);return b;
      }
      // Reserve the action column *before* the site measures and reveals its selected tab on redraw.
      const style=document.createElement('style');
      style.textContent=`
        #u-hub #hub-detail > .v3p-tabs3{display:grid;grid-template-columns:minmax(0,1fr) 88px;align-items:center}
        #u-hub #hub-detail > .v3p-tabs3 > .v3p-tabs3__in{min-width:0}
        html[data-ui-v3] #u-hub #hub-detail.v3p-l3 > .v3p-tabs3 > button[data-pg-ios]{
          position:relative;display:flex;align-items:center;justify-content:center;gap:4px;
          min-height:48px;padding:0;border:0;background:none;color:var(--c-text);font:600 13px/1 var(--c-body)}
        #hub-detail .v3p-tabs3 > button[data-pg-ios]::before{
          content:"";position:absolute;inset:8px 1px;border-radius:10px;background:var(--c-blue);opacity:.12}
        #hub-detail .v3p-tabs3 > button[data-pg-ios]:active::before{opacity:.24}
        #hub-detail .v3p-tabs3 > button[data-pg-ios] svg{
          width:16px;height:16px;fill:none;stroke:var(--c-blue);stroke-width:2;stroke-linecap:round}
        /* The fitted board uses a .75 viewport. Give actions a 45-point
           target while keeping the history chart and board at the same scale. */
        html[data-app-feel][data-fe-fit] #u-hub #hub-detail.v3p-l3>.v3p-tabs3{grid-template-columns:minmax(0,1fr) 100px}
        html[data-app-feel][data-fe-fit] #u-hub #hub-detail.v3p-l3>.v3p-tabs3>button[data-pg-ios]{flex-basis:100px}
        html[data-app-feel][data-fe-fit] #u-hub #hub-detail.v3p-l3>.v3p-dock:not(.is-view){
          min-height:70px!important;padding-top:5px!important;padding-bottom:5px!important}
        html[data-app-feel][data-fe-fit] #u-hub #hub-detail.v3p-l3>.v3p-dock>.v3p-dock-add{min-width:96px!important}
        html[data-app-feel][data-fe-fit] #u-hub #hub-detail.v3p-l3 .v3p-picker3:not([hidden]){height:60px}
        html[data-app-feel][data-fe-fit] #u-hub #hub-detail.v3p-l3 :is([data-hub=open-line],[data-hub=detail-line],[data-hub=line-target]){min-height:60px!important;font-size:15px}
        html[data-app-feel][data-fe-fit] #u-hub #hub-detail.v3p-l3>.v3p-tabs3 button,
        html[data-app-feel][data-fe-fit] #u-hub #hub-detail.v3p-l3 :is(.v3p-c2__seg,.v3p-dock,.v3s-tools,.v3s-browse) button,
        html[data-app-feel][data-fe-fit] #u-hub #hub-detail.v3p-l3 .v3s-tools .v3s-step label{
          min-height:60px!important;min-width:60px!important}
        html[data-app-feel][data-fe-fit] #u-hub #hub-detail.v3p-l3 :is(.v3p-tabs3,.v3p-c2__seg,.v3p-dock) button{
          font-size:16px!important}
        html[data-app-feel][data-fe-fit] #u-hub #hub-detail.v3p-l3 .v3s-step input{height:27px;font-size:19px}
        html[data-app-feel][data-fe-fit] #u-hub #hub-detail.v3p-l3 .v3s-step label{font-size:14px}
        html[data-app-feel][data-fe-fit] #u-hub #hub-card>.v3p-foldbar{height:62px}
        html[data-app-feel][data-fe-fit] #u-hub #hub-detail.v3p-l3.is-folded>.v3p-tabs3{top:62px}
        html[data-app-feel][data-fe-fit] #u-hub #hub-card>.v3p-foldbar>:is(.h-back,.h-share,.h-star){height:60px;width:60px}
        html[data-app-feel][data-fe-fit] #u-hub #hub-card>.v3p-foldbar>p{font-size:15px}
        html[data-app-feel][data-fe-fit] #u-hub #hub-card>.v3p-foldbar>p b{font-size:17px}
      `;
      document.head.appendChild(style);
      // The app's tour has draggable controls. The signed-in board owns its
      // own pull inside #hub-center. Neither should reload the whole page.
      let inside;
      function syncPull(force=false) {
        const owns=!!(document.getElementById('tour') || document.querySelector('#u-hub .fe-pull'));
        if (force || inside!==owns) {inside=owns;send({action:'pullOwner',inside});}
      }
      window.addEventListener('pageshow',()=>syncPull(true));
      function install() {
        syncPull();
        const sheet=document.getElementById('sc-v3-more');
        if(sheet && !sheet.hidden && !sheet.querySelector('[data-pg-ios]')) {
          const g=document.createElement('div');g.className='sc-more__g';g.dataset.pgIos='1';
          g.setAttribute('role','group');g.setAttribute('aria-label','On this iPhone');
          g.innerHTML='<div class="sc-more__h" aria-hidden="true">On this iPhone</div><div class="sc-more__list"></div>';
          const afterClosing=fn=>()=>{
            // Use the site's close handler to restore focus and reset both More triggers.
            const scrim=document.querySelector('.sc-v3-scrim:not([hidden])');
            if (!sheet.hidden && scrim?.getClientRects().length) scrim.click();
            fn();
          };
          g.lastElementChild.append(button('Line Lab','sc-more__a',afterClosing(openLab),chart),
                     button('iPhone options','sc-more__a',afterClosing(()=>send({action:'settings'})),options));
          sheet.insertBefore(g,sheet.querySelector(':scope > .sc-more__g[aria-label="Legal"]'));
        }
        const tabs=document.querySelector('#hub-detail > .v3p-tabs3 > .v3p-tabs3__in[role="tablist"]');
        if(tabs) {
          const b=tabs.parentElement.querySelector(':scope > button[data-pg-ios]') || button('Line Lab','',openLab,chart);
          const r=currentCard()?.record;
          b.setAttribute('aria-label',r ? ['Line Lab for '+text(r.player.name),r.market.stat_label||r.market.stat,
              r.offer.line,r.market.period_label||r.market.period,r.offer.platform_label||r.offer.platform].join(', ') : 'Open Line Lab');
          if (tabs.nextElementSibling!==b) tabs.after(b);
        }
        const foot=document.querySelector('body.m3 footer .wrap');
        if(foot && !foot.querySelector('[data-pg-ios]')) {
          foot.appendChild(button('Line Lab on iPhone','tl',openLab));
        }
      }
      let queued=false;
      const request=()=>{if(!queued){queued=true;requestAnimationFrame(()=>{queued=false;install()})}};
      new MutationObserver(list=>{
        for(const change of list) {
          if(change.target?.id==='u-hub'||change.target?.id==='hub-detail'||change.target?.id==='sc-v3-more'||change.target?.classList?.contains('v3p-tabs3')){request();return;}
          for(const n of change.addedNodes) {
            if(n.nodeType===1 && !n.hasAttribute('data-pg-ios') && (
              n.id==='sc-v3-more'||n.id==='hub-detail'||n.classList.contains('v3p-tabs3')||
              n.classList.contains('v3p-tabs3__in')||n.querySelector('.v3p-tabs3__in')
            )) {request();return;}
          }
        }
      }).observe(document.documentElement,{childList:true,subtree:true});
      document.addEventListener('click',e=>{if(e.target.closest?.('[data-v3="more"]'))request()},true);
      install();
    })();
    """#
    // Wait for an actual frame of the new document, not WebKit's first
    // response bytes. Images and analytics must never hold up entry.
    static let firstPaint = #"""
    if (document.readyState==='loading')
        await new Promise(resolve=>document.addEventListener('DOMContentLoaded',()=>resolve(),{once:true}));
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve())));
    return true;
    """#
    // Use the visible board's own in-place refresh. Its busy flag measures
    // the real read. True also means "keep this page" on a duplicate pull.
    static let refresh = #"""
    if (document.getElementById('tour')) return true;
    const hub=document.getElementById('u-hub');
    if(!hub || hub.hidden) return false;
    const markets=Array.from(hub.querySelectorAll('[data-hub="refresh-markets"]')).find(b=>b.getClientRects().length);
    const b=markets || hub.querySelector('.h-refresh[data-hub="refresh"]') || hub.querySelector('[data-hub="refresh"]');
    if(!b || b.getAttribute('aria-disabled')==='true') return true;
    const busy=()=>b.isConnected && (b.disabled || b.getAttribute('aria-busy')==='true');
    if(!busy()) b.click();
    if(!busy()) return true;
    await new Promise(resolve=>{
        const observer=new MutationObserver(()=>{if(!busy()) done();});
        const timeout=setTimeout(done,7000);
        function done(){clearTimeout(timeout);observer.disconnect();resolve();}
        observer.observe(b,{attributes:true,attributeFilter:['aria-busy','disabled']});
    });
    return true;
    """#
    static let privacy = #"""
    if (['propsgrader.com','www.propsgrader.com','cs2-scout.onrender.com'].includes(location.hostname)){
      try {Object.defineProperty(navigator,'globalPrivacyControl',{get:()=>true,configurable:false})}catch{}
      try {Object.defineProperty(navigator,'doNotTrack',{get:()=>'1',configurable:false})}catch{}
    }
    """#
    static func start(on c:WKUserContentController) {
        c.addUserScript(WKUserScript(source:privacy,injectionTime:.atDocumentStart,forMainFrameOnly:true))
        c.addUserScript(WKUserScript(source:PurchasePage.flag,injectionTime:.atDocumentStart,forMainFrameOnly:true))
        c.addUserScript(WKUserScript(source:NoticePage.flag,injectionTime:.atDocumentStart,forMainFrameOnly:true))
        var script=install
#if DEBUG && targetEnvironment(simulator)
        if ProcessInfo.processInfo.arguments.contains("--fixture"){
            script=script.replacingOccurrences(of:"if (!e.isTrusted) return;",with:"if (!e.isTrusted && location.origin!=='http://127.0.0.1:8764') return;")
                .replacingOccurrences(of:"if (location.protocol",with:"if (location.hostname!=='127.0.0.1' && (location.protocol")
                .replacingOccurrences(of:"includes(location.hostname)) return;",with:"includes(location.hostname))) return;")
        }
#endif
        c.addUserScript(WKUserScript(source:script,injectionTime:.atDocumentEnd,forMainFrameOnly:true))
        c.addUserScript(WKUserScript(source:ClipboardSupport.script,injectionTime:.atDocumentEnd,forMainFrameOnly:true))
    }
}
