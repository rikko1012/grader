// The site's own checks and copy handler run first. No native pasteboard access.
enum ClipboardSupport {
    static let script = #"""
    (() => {
      if (window !== window.top ||
          !['https://cs2-scout.onrender.com','https://propsgrader.com'].includes(location.origin)) return;
      const api=navigator.clipboard;
      if (typeof api?.writeText!=='function') return;
      const controls=[
        '#hub-studio-body button[data-u="copy"]','#hub-slip-content button[data-u="copy"]',
        '#u-tray button[data-u="copy"]','#hub-ev-body button[data-ev="auto-copy"]',
        '#hub-ev-body button[data-ev="copy-generated"]','#potd-section button[data-potd-copy]',
        'button#ss-copy'
      ].join(',');
      let disarm=null, dismiss=null, generation=0;
      const clear=()=>{generation++;disarm?.();dismiss?.()};
      for (const event of ['pagehide','hashchange','popstate']) window.addEventListener(event,clear);
      document.addEventListener('visibilitychange',()=>{if(document.hidden)clear()});

      function manual(value,retry,source,cancelled) {
        return new Promise((resolve,reject)=>{
          const modal=document.createElement('dialog');
          modal.id='pg-copy-dialog';
          modal.setAttribute('aria-labelledby','pg-copy-title');
          modal.setAttribute('aria-describedby','pg-copy-help');
          modal.innerHTML=`<style>
            #pg-copy-dialog{box-sizing:border-box;width:min(396px,calc(100vw - 32px));max-height:88dvh;
              margin:auto;padding:20px;border:1px solid var(--sc-edge,#455062);border-radius:20px;
              background:var(--sc-s1,#15181d);color:var(--sc-text,#f3f5f7);font:400 16px/1.4 var(--sc-font,system-ui)}
            #pg-copy-dialog::backdrop{background:rgba(0,0,0,.56)}
            #pg-copy-dialog h2{font:700 21px/1.25 var(--sc-font,system-ui);margin:0;color:inherit}
            #pg-copy-dialog p{margin:8px 0 14px;color:var(--sc-muted,#bbc3cd)}
            #pg-copy-dialog textarea{box-sizing:border-box;display:block;width:100%;height:min(28dvh,220px);
              background:var(--sc-bg,#0c0e11);border:1px solid var(--sc-edge,#455062);border-radius:12px;
              padding:12px;color:inherit;font:inherit;resize:none;-webkit-user-select:text;user-select:text;-webkit-touch-callout:default}
            #pg-copy-dialog div{display:flex;gap:12px;margin-top:16px}
            #pg-copy-dialog button{flex:1;min-height:48px;border-radius:12px;border:1px solid var(--sc-edge,#455062);
              font:600 16px/1.2 var(--sc-font,system-ui);color:inherit;background:var(--sc-s2,#20252e)}
            #pg-copy-dialog button:last-child{color:var(--sc-ink-on-accent,#05121a);background:var(--sc-accent-fill,#4cc8f0)}
          </style><h2 id="pg-copy-title">Copy text</h2>
          <p role="status" id="pg-copy-help">Tap Copy to try again, or touch and hold the text to copy it manually.</p>
          <textarea readonly aria-label="Text to copy" autocomplete="off" spellcheck="false"></textarea>
          <div><button type="button">Cancel</button><button type="button">Copy</button></div>`;
          const field=modal.querySelector('textarea'), help=modal.querySelector('p');
          const [cancel,copy]=modal.querySelectorAll('button');
          field.value=value;
          const finish=ok=>{
            if(dismiss!==close)return;
            dismiss=null;
            field.value='';
            modal.close();modal.remove();
            if(source.isConnected)source.focus({preventScroll:true});
            if(ok)resolve();else reject(cancelled);
          };
          const close=()=>finish(false);
          dismiss=close;
          cancel.onclick=close;
          modal.oncancel=e=>{e.preventDefault();close()};
          modal.onclose=close;
          copy.onclick=async e=>{
            if(!e.isTrusted || copy.disabled)return;
            copy.disabled=true;
            try{await retry();finish(true)}
            catch{
              if(dismiss!==close)return;
              copy.disabled=false;
              help.textContent='Copy was blocked. Touch and hold the selected text, then choose Copy.';
              field.focus();field.select();
            }
          };
          document.body.appendChild(modal);
          try{modal.showModal();field.focus();field.select()}catch{close()}
        });
      }

      // Temporarily wrap a single write after a real Copy tap. Never call the site action ourselves.
      window.addEventListener('click',event=>{
        if(dismiss)return;
        clear();
        const source=event.target.closest?.(controls);
        if(!event.isTrusted || !source || source.disabled || !source.getClientRects().length)return;
        const original=api.writeText, own=Object.getOwnPropertyDescriptor(api,'writeText');
        const post=source.hasAttribute('data-potd-copy');
        const ticket=generation;
        // Reject unrelated page writes while the offer checker is awaiting its response.
        const matches=value=>post || (source.dataset.u==='copy'
          ? value.includes(' entry\n') && value.includes('\nChecked ')
          : source.dataset.ev ? /^(PrizePicks|Underdog) .+ · \d+ picks\n/.test(value)
          : value.includes('\n'));
        const cancelled=new DOMException('Copy cancelled.','AbortError');
        let timer;
        function restore(){
          clearTimeout(timer);
          if(disarm===restore)disarm=null;
          if(api.writeText!==attempt)return;
          if(own)Object.defineProperty(api,'writeText',own);else delete api.writeText;
        }
        function attempt(value){
          const armed=disarm===restore;
          restore();
          if(!armed || this!==api || typeof value!=='string' || !value || value.length>32000 || !matches(value))
            return original.apply(this,arguments);
          const retry=()=>original.call(api,value);
          const action=(async()=>{
            try{await retry()}
            catch(error){
              if(ticket!==generation || document.hidden || dismiss || location.href!==page)throw cancelled;
              await manual(value,retry,source,cancelled);
            }
          })();
          // copyPost's rejection callback blindly calls execCommand and announces success.
          // Cancel must skip both callbacks for that specific operation, including its legacy fallback.
          if(post){
            const then=action.then.bind(action);
            action.then=(done,failed)=>then(done,error=>{if(error!==cancelled)return failed?.(error)});
          }
          return action;
        }
        const page=location.href;
        try{Object.defineProperty(api,'writeText',{configurable:true,writable:true,value:attempt})}catch{return}
        disarm=restore;
        timer=setTimeout(restore,post?0:12000);
      },true);
    })();
    """#
}
