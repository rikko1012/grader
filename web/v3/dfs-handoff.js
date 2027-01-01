/* Entry templates never go through the salary endpoint. Keep only one open
   template in this tab, and forget it when its lineup inputs change. */
(function (w) {
  'use strict';
  const {e,icon,button,toggle,select,num} = w.PGDeskUI;
  const pageSize = 5;
  const hint = m => '<p class="pgd-note">'+e(m)+'</p>';
  const warn = m => '<p class="pgd-warn" role="status">'+e(m)+'</p>';
  const ctrl = (a,s,disabled=false,primary=false) => button('handoff-'+a,s,'','',
    (primary?'pgd-primary':'pgd-soft')+' pgd-file-action',disabled?'disabled':'');
  const safeError = err => err instanceof Error && err.name === 'Error' && err.message.length < 230 ?
    err.message : 'Check the entry file, player IDs and contest lock time.';
  w.PGDfsHandoff = function (C) {
    let ticket = 0, opened = false, busy = false, message = '', saved = false;
    let text = '', entries = [], contest = '', page = 0, accepted = false;
    const picked = new Map();
    function reset() {
      ticket++;
      text = message = contest = '';
      busy = opened = accepted = saved = false;
      picked.clear(); entries = []; page = 0;
    }
    function changed() {saved = accepted = false; message = '';}
    function byContest() {return entries.filter(row => row.contest === contest);}
    const reader = () => C.site()==='draftkings'?w.PGDfsDKEntries:w.PGDfsFDEntries;
    const rows = () => C.items();
    const can = () => C.allowed() && rows().length && reader();
    function selectContest(key) {
      picked.clear();
      contest=key; page=0; changed();
    }
    function attach(raw,suggest) {
      if(!can()||!C.current()) throw Error('Recheck the current lineup before choosing an entry file.');
      const sheet=reader().inspect({...C.context(),text:raw});
      if(!sheet?.entries?.length) throw Error('Choose a provider entry file with at least one editable entry.');
      if(!C.current()) throw Error('Refresh the lineup and choose the entry file again.');
      entries=sheet.entries; text=raw;
      const choices=new Set(entries.map(row=>row.contest));
      selectContest(choices.size===1?entries[0].contest:'');
      if(suggest&&contest){
        let index=0;
        for(const row of byContest()){
          if(index>=rows().length)break;
          if(!row.occupied)picked.set(row.id,index++);
        }
      }
    }
    function prepare(raw) {
      reset();opened=true;
      try{attach(raw,true);}
      catch(err){message=safeError(err);}
    }
    async function load(file) {
      if (!file || busy || !can()) return;
      reset(); opened=busy=true;
      const request=ticket;
      C.draw();
      try {
        const raw=await w.PGDfsCSV.read(file);
        if (request!==ticket) return;
        attach(raw,false);
      } catch (err) {
        if (request===ticket) message=safeError(err);
      } finally {
        if (request===ticket) {busy=false; C.draw();}
      }
    }
    function selectFor(row,index) {
      const number=picked.get(row.id);
      const taken=new Set(picked.values());
      const label='Row '+(index+1)+' · '+(row.occupied?(number==null?'Existing lineup':'Replace lineup'):'Empty');
      return '<div class="pgd-entry-row"><div><b>'+e(label)+'</b><small>Entry ending '+e(row.id.slice(-5))+
        (row.fee?' · '+e(row.fee):'')+'</small></div>'+
        select('assign-'+index,[['',row.occupied?'Keep':'Skip'],...rows().map((x,i)=>[i,'#'+(i+1)+' · '+num(x.points,2),taken.has(i)&&i!==number])],
          number??'','Lineup for entry '+(index+1))+'</div>';
    }
    function sheetView() {
      const groups=Array.from(new Map(entries.map(x=>[x.contest,x])).values());
      const group=byContest(), total=picked.size;
      const occupied=group.filter(x=>picked.has(x.id)&&x.occupied).length;
      let form = '<div class="pgd-file-meta"><b>'+e(C.brand())+' · '+entries.length+' entr'+(entries.length===1?'y':'ies')+'</b>'+
        button('handoff-forget','Remove file','Remove entry file','','pgd-text')+'</div>';
      form += groups.length>1?select('entry-group',[['','Select a contest'],...groups.map(x=>[x.contest,(x.name||'Contest')+' · '+x.contest])],contest,'Select a contest','pgd-file-select'):'';
      if (!group.length) return form;
      const first=group[0];
      form+='<div class="pgd-entry-summary"><strong>'+e(first.name||'Contest')+'</strong>'+
        '<small>Contest '+e(first.contest)+' · '+group.length+' rows</small></div>';
      const from=page*pageSize;
      const available=group.filter(x=>!x.occupied&&!picked.has(x.id)).length;
      const open=Math.min(available,rows().length-total);
      if (open>0) form+=ctrl('suggest','Assign '+open+' empty '+(open===1?'row':'rows'));
      if (total) form+=button('handoff-clear','Clear selections','Clear assignments','','pgd-text');
      form+='<div class="pgd-assignments">'+group.slice(from,from+pageSize).map((r,i)=>selectFor(r,from+i)).join('')+'</div>';
      if (group.length>pageSize) form+='<div class="pgd-entry-pages">'+ctrl('prev','Back',!page)+'<span>'+
        (from+1)+' to '+Math.min(from+pageSize,group.length)+' of '+group.length+'</span>'+ctrl('next','Next',from+pageSize>=group.length)+'</div>';
      if (!total) return form+hint('Choose rows for the new file. You can use each lineup once.');
      const preview=group.filter(x=>picked.has(x.id)).map(row=>{
        const index=picked.get(row.id),line=rows()[index];
        return '<li><b>…'+e(row.id.slice(-5))+' → #'+(index+1)+'</b> · '+num(line.points,2)+' pts'+
          '<small>'+line.ids.map(id=>e(C.player(id)?.name)).join(' · ')+'</small></li>';
      }).join('');
      form+='<details class="pgd-why"><summary>Review '+total+' assigned '+(total===1?'entry':'entries')+icon('down')+
        '</summary><ol class="pgd-preview-file">'+preview+'</ol></details>';
      if(occupied) form+=warn('This copy will replace '+occupied+' existing '+(occupied===1?'lineup.':'lineups.'));
      form+=toggle('handoff-confirm',icon(accepted?'check':'info',16)+'<span>These are my entries. I checked the assigned players and contest.</span>',accepted,
        'Confirm my entries, players and contest','','pgd-file-consent');
      form+=ctrl('save','Save entry CSV',!accepted||C.pending(),true);
      form+=hint('Unselected rows stay intact. Review and upload the new file on '+C.brand()+' before lock. Prop Grader never submits entries.');
      if(saved) form+='<p class="pgd-note" role="status">CSV prepared. Check the saved copy on your device.</p>';
      return form;
    }
    function view() {
      if (!can()) return '';
      if (!opened) return ctrl('open',icon('upload',16)+'Prepare entry CSV',C.pending());
      let body='<div class="pgd-file-meta"><h3>Contest entries</h3>'+button('handoff-close',icon('close'),'Close and clear entry file','','pgd-icon')+'</div>';
      if(!text) {
        body+=hint('Use your '+C.brand()+' '+(C.site()==='draftkings'?'Edit Entries':'CSV Edit')+' file for this slate. Include the player list. The file stays in this tab.');
        body+='<label class="pgd-btn pgd-upload pgd-file-action">'+icon('upload')+(busy?'Reading entries…':'Choose entry CSV')+
          '<input data-field="entry-file" type="file" accept=".csv,text/csv" aria-label="Choose entry CSV" '+(busy||C.pending()?'disabled':'')+'></label>';
      } else body+=sheetView();
      return '<section class="pgd-handoff" aria-label="Contest entry file">'+body+(message?warn(message):'')+'</section>';
    }
    function save() {
      if (!text||!accepted||!picked.size||!can()||!C.current()) {
        changed(); message='Recheck this lineup before creating the file.'; return;
      }
      try {
        const assignments=byContest().filter(x=>picked.has(x.id)).map(x=>({id:x.id,contest:x.contest,lineup:rows()[picked.get(x.id)]}));
        if(assignments.length!==picked.size||new Set(picked.values()).size!==picked.size)throw Error('Review the selected entry rows again.');
        const out=reader().fill({...C.context(),text,assignments});
        if (out?.count!==assignments.length||!out.csv||!C.current()) throw Error('The slate changed. Check the entries again.');
        const size=new Blob([out.csv]).size;
        if (size>2097152) throw Error('The new file exceeds 2 MB. Choose a smaller entry file.');
        const name='prop-grader-'+C.site()+'-'+C.sport()+'-entries.csv';
        C.download(name,out.csv);
        changed(); saved=true;
      } catch(err) {changed();message=safeError(err);}
    }
    function act(k) {
      if (!k.startsWith('handoff-')||!can()) return false;
      const group=byContest();
      switch(k.slice(8)){
        case 'open': reset();opened=true;break;
        case 'close': reset();break;
        case 'forget': reset();opened=true;break;
        case 'clear': picked.clear();changed();break;
        case 'prev': page=Math.max(0,page-1);break;
        case 'next': if((page+1)*pageSize<group.length)page++;break;
        case 'suggest': {
          const used=new Set(picked.values());
          const options=rows().map((_,i)=>i).filter(i=>!used.has(i));
          for(const r of group){
            if(!options.length) break;
            if(!r.occupied&&!picked.has(r.id)) picked.set(r.id,options.shift());
          }
          changed(); break;
        }
        case 'confirm': if(picked.size){accepted=!accepted;saved=false;message='';}break;
        case 'save': save();break;
      }
      C.draw();return true;
    }
    function field(k,v,el) {
      if (!can()) return false;
      if(k==='entry-file'){load(el.files?.[0]);return true;}
      if(k==='entry-group'&&(!v||entries.some(row=>row.contest===v)))selectContest(v);
      else if(/^assign-\d+$/.test(k)){
        const i=Number(k.slice(7)), r=byContest()[i], ix=Number(v);
        if(!r||i<page*pageSize||i>=(page+1)*pageSize)return true;
        changed();
        if(v==='')picked.delete(r.id);
        else if(/^\d+$/.test(v)&&rows()[ix]&&![...picked.values()].includes(ix))picked.set(r.id,ix);
      } else return false;
      C.draw();return true;
    }
    return {reset,prepare,view,act,field};
  };
})(window);
