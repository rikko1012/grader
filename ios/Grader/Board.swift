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
      function openLab(header) {
        const doc=header?.__v3Card?.doc, r=doc?.record;
        if (!header || !r?.player || !r?.offer || !r?.market || !Number.isFinite(r.offer.line)) {
          send({action:'lab'});return;
        }
        // Read only the card document accepted for this offer by the live site, when the user asks.
        const list=doc.history?.series?.length ? doc.history.series : doc.history?.hltv_series;
        const samples=(Array.isArray(list)?list:[])
          .filter(g=>Number.isFinite(g?.value) && Math.abs(g.value)<=10000).slice(0,20)
          .map(g=>({label:text([g.date,g.opponent].filter(Boolean).join(' · ')),value:g.value})).reverse();
        send({action:'lab',study:{title:text(r.player.name),subtitle:text([r.market.stat_label||r.market.stat,
          r.market.period_label||r.market.period,r.offer.platform_label||r.offer.platform].filter(Boolean).join(' · ')),
          sport:text(r.sport),player:text(r.player.key),stat:text(r.market.stat),period:text(r.market.period),
          book:text(r.offer.platform),target:r.offer.line,samples}});
      }
      const listen = (node,fn) => node.addEventListener('click',e=>{
        if (!e.isTrusted) return;
        e.preventDefault(); e.stopPropagation();fn();
      });
      function button(label,style,fn) {
        const b=document.createElement('button');b.type='button';b.className=style;b.dataset.pgIos='1';
        b.textContent=label;listen(b,fn);return b;
      }
      function install() {
        const sheet=document.getElementById('sc-v3-more');
        if(sheet && !sheet.hidden && !sheet.querySelector('[data-pg-ios]')) {
          const g=document.createElement('div');g.className='sc-more__g';g.dataset.pgIos='1';
          g.innerHTML='<div class="sc-more__h">On this iPhone</div><div class="sc-more__list"></div>';
          const box=g.lastElementChild;
          box.append(button('Line Lab','sc-more__a',()=>openLab(null)),
                     button('iPhone options','sc-more__a',()=>send({action:'settings'})));
          sheet.appendChild(g);
        }
        const tabs=document.querySelector('#hub-detail > .v3p-tabs3 > .v3p-tabs3__in');
        if(tabs && !tabs.querySelector('[data-pg-ios]')) {
          const b=button('Line Lab','',()=>openLab(document.querySelector('#hub-detail > .h-card-head')));
          b.setAttribute('aria-label','Open this line in Line Lab on iPhone');
          tabs.appendChild(b);
        }
        const foot=document.querySelector('body.m3 footer .wrap');
        if(foot && !foot.querySelector('[data-pg-ios]')) {
          foot.appendChild(button('Line Lab on iPhone','tl',()=>openLab(null)));
        }
      }
      let queued=false;
      const request=()=>{if(!queued){queued=true;requestAnimationFrame(()=>{queued=false;install()})}};
      new MutationObserver(list=>{
        for(const change of list) {
          if(change.target?.id==='hub-detail'||change.target?.id==='sc-v3-more'||change.target?.classList?.contains('v3p-tabs3')){request();return;}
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
    static let privacy = #"""
    if (['propsgrader.com','www.propsgrader.com','cs2-scout.onrender.com'].includes(location.hostname)){
      try {Object.defineProperty(navigator,'globalPrivacyControl',{get:()=>true,configurable:false})}catch{}
      try {Object.defineProperty(navigator,'doNotTrack',{get:()=>'1',configurable:false})}catch{}
    }
    """#
    static func start(on c:WKUserContentController) {
        c.addUserScript(WKUserScript(source:privacy,injectionTime:.atDocumentStart,forMainFrameOnly:true))
        var script=install
#if DEBUG && targetEnvironment(simulator)
        if ProcessInfo.processInfo.arguments.contains("--fixture"){
            script=script.replacingOccurrences(of:"if (!e.isTrusted) return;",with:"if (!e.isTrusted && location.origin!=='http://127.0.0.1:8764') return;")
                .replacingOccurrences(of:"if (location.protocol",with:"if (location.hostname!=='127.0.0.1' && (location.protocol")
                .replacingOccurrences(of:"includes(location.hostname)) return;",with:"includes(location.hostname))) return;")
        }
#endif
        c.addUserScript(WKUserScript(source:script,injectionTime:.atDocumentEnd,forMainFrameOnly:true))
    }
}
