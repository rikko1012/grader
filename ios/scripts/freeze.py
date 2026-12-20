"""Make an offline, no-account walkthrough from the site's published example lines only."""
from pathlib import Path
import json,hashlib
root=Path(__file__).resolve().parents[1]
src=root.parent/'web/v3/landing-multi3.json'
data=json.loads(src.read_bytes())
assert data['screens']['date']=='Dec 17, 2026', 'Audit the published examples again before changing dates.'
labels={'PG':'Point guard','PF':'Power forward','SG':'Shooting guard','C':'Center','WR':'Wide receiver','FB':'Fullback','TE':'Tight end'}
# Mirrors the exclusions in seo.START_HELD, including display-only holds.
exclude={('nba','Points'),('nfl','Receiving yards'),('nfl','Rush yards'),('nfl','Rush attempts'),('cs2','Kills')}
refs=[]
for s in ('nfl','nba','cs2'):
    for k,row in enumerate(data['sets'][s]['rows']):
        if (s,row['stat']) in exclude:continue
        sample=data['cards'][s]
        series=sample.get('games',[]) if all(row[key]==sample[key] for key in ('name','per','stat','match')) else []
        if series:
            for n in (5,10,20):
                vals=[v for _,v in series[-n:]]
                assert sum((v>row['line'] if row['side']=='over' else v<row['line'])for v in vals)==row['hist']['l'+str(n)][row['side']]
        subject=labels.get(row['role'],row['role'])
        key=f'{s}-demo-{k}'
        for ix,line in enumerate([l for l in row['lines']if l.get('g')]):
            main=row['app']==line['app'] and row['line']==line['line']
            leg={'id':key+'-'+str(ix), 'playerID':key,'sport':s,'event':s+'-archive',
                 'eventName':row['match'],'name':subject,'role':s.upper(),'stat':row['stat'],'period':row['per'],'book':line['label'],
                 'line':line['line'],'grade':line['g'],'chance':line['p']/100,'side':line['side'],
                 'projection':row['proj'] if main else None,'isExample':True,'archiveDate':data['screens']['date'],
                 'history':row['hist'] if main else {},'games':[{'label':a,'value':b} for a,b in series]}
            if 'from' in line:leg['opening']=line['from']
            refs.append(leg)
out=root/'Grader'/'Examples.json'
out.write_text(json.dumps(refs,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(len(refs),hashlib.sha256(src.read_bytes()).hexdigest())
