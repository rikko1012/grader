/* Multiple salary lineups are one local build. Recompute the entire set if
   a cost, projection, approved average, game clock or player state changes. */
(function(w){
  'use strict';
  const {e,num,icon,select,button}=w.PGDeskUI;
  const range=n=>Array.from({length:n},(_,i)=>i+1);
  const label=(title,input)=>'<div class="pgd-set-label"><span>'+e(title)+'</span>'+input+'</div>';
  w.PGDfsSet=function(C){
    let count=1, minUnique=1, maxExposure=100, current=0, result=null, items=[];
    function clear(full=false,options={}){
      C.forget();items=[];result=null;current=0;
      // Only an exact contest renewal supplies this controller's prior config.
      if(full){count=options.count??1;minUnique=options.minUnique??1;maxExposure=options.maxExposure??100;}
    }
    function config(){return count>1?{count,minUnique,maxExposure}:{count};}
    function validate(input){return !!(result&&items[current]&&w.verifyDfsPortfolio(input,result));}
    function install(solved){
      clear();
      result=solved;
      items=(solved.lineups||[solved]).map(r=>({...r,basis:C.basis(r.ids)}));
      return items[0];
    }
    function caption(built,short=false){
      if(count===1)return built?(short?'Rebuild':'Rebuild lineup'):'Build lineup';
      return (built?'Rebuild ':'Build ')+count+(short?'':' lineups');
    }
    function field(k,v){
      if(k==='set-view'){
        const index=Number(v);
        if(items[index]&&/^\d+$/.test(v)){current=index;C.change(items[index]);}
        C.draw();return true;
      }
      const max={'set-count':20,'set-unique':C.slots(),'set-exposure':100}[k];
      if(!max||!Number.isInteger(Number(v))||Number(v)<1||Number(v)>max)return false;
      C.dirty();
      if(k==='set-count')count=Number(v);
      if(k==='set-unique')minUnique=Number(v);
      if(k==='set-exposure')maxExposure=Number(v);
      C.draw();return true;
    }
    function controls(){
      const c=select('set-count',range(20).map(x=>[x,x+(x===1?' lineup':' lineups')]),count,'Number of lineups');
      if(count===1)return '<div class="pgd-set-header"><b>Build size</b>'+c+'</div>';
      const limit=Math.floor(maxExposure*count/100);
      const caps=range(100).reverse().filter(x=>x%5===0||x===maxExposure).map(x=>[x,x+'%',x*count<100]);
      const meaning=C.locked()&&maxExposure<100?'Locked players need 100% exposure. Unlock them or raise the limit.':
        limit<1?'Raise the percentage so each player can appear at least once.':
        'Each player can appear in up to '+limit+' of '+count+' lineups. Every pair changes at least '+minUnique+' player'+(minUnique===1?'':'s')+'.';
      return '<div class="pgd-set-config"><div class="pgd-set-header"><b>Build size</b>'+c+'</div><div class="pgd-set-split">'+
        label('Min. changes',select('set-unique',range(C.slots()).map(x=>[x,x]),minUnique,'Minimum unique players'))+
        label('Max. exposure',select('set-exposure',caps,maxExposure,'Maximum exposure'))+'</div>'+
        '<p class="'+(!limit||C.locked()&&maxExposure<100?'pgd-warn':'pgd-note')+'">'+e(meaning)+'</p></div>';
    }
    function summary(){
      if(!result||count===1)return '';
      const n=items.length;
      const uses=new Map();
      for(const row of items)for(const id of row.ids)uses.set(id,(uses.get(id)||0)+1);
      const chosen=new Set(items[current].ids);
      const exposures=Array.from(uses).sort((a,b)=>b[1]-a[1]||C.player(a[0]).name.localeCompare(C.player(b[0]).name));
      const lines=exposures.map(([id,x])=>{
        const p=C.player(id),pct=100*x/n;
        return button('slot','<span>'+e(p.name)+'<small>'+e(p.team)+'</small></span><span class="pgd-track"><i style="width:'+pct+'%"></i></span>'+
          '<b>'+x+'/'+n+'</b>','Inspect '+p.name+' · '+num(pct,1)+'% exposure',id,'pgd-set-bar'+(chosen.has(id)?' here':''));
      }).join('');
      const list=items.map((r,i)=>[i,'#'+(i+1)+' · '+num(r.points,2)+' pts']);
      const delivery=result.complete?(result.timedOut?'<p class="pgd-note">All lineups fit. Some searches reached their time limit.</p>':''): '<p class="pgd-warn" role="status">'+n+' of '+count+' lineups filled. '+
        (result.timedOut?'The search reached its time limit.':'The other slots could not be filled under these limits.')+'</p>';
      return '<section class="pgd-set-overview" aria-label="Lineup results">'+delivery+
        '<div class="pgd-set-header"><b>Lineup '+(current+1)+' of '+n+'</b>'+select('set-view',list,current,'View lineup')+'</div>'+
        '<details class="pgd-why"><summary>Player exposure · '+uses.size+' players'+icon('down')+'</summary>'+
        '<p class="pgd-note">Blue bars mark players in this lineup. Counts use the '+n+' built lineups.</p>'+
        '<div class="pgd-bar-list" data-scroll="exposure">'+lines+'</div></details>'+
        button('save-set',icon('upload',15)+'Save all '+n+' for research','Save lineup set for research','','pgd-soft pgd-file-action')+'</section>';
    }
    return {config,clear,caption,field,controls,summary,install,validate,items:()=>items,count:()=>count};
  };
})(window);
