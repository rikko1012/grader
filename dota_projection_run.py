"""Offline research: python -m dota_projection_run --output DIRECTORY.

--retrospective permits development experiments with availability reconstructed
from match end. Such artifacts explicitly cannot authorize member publication.
"""
import argparse
import json
from pathlib import Path
from dota_projection import training_examples, digest
from dota_projection_data import load_maps, load_prop_lines, coverage
from dota_projection_fit import evaluate


def run(maps, output, retrospective=False, prop_lines=None):
    out=Path(output);out.mkdir(parents=True,exist_ok=True)
    report=coverage(maps)
    verified=not retrospective and bool(maps) and all(g.get('timing_verified') for g in maps)
    report['timing_verified']=verified
    report['release_allowed']=False
    # Archive each distinct source export without overwriting earlier snapshots.
    raw=json.dumps(maps,sort_keys=True,allow_nan=False)
    snapshot=out/('snapshot-'+digest(maps)+'.json')
    if not snapshot.exists(): snapshot.write_text(raw,encoding='utf-8')
    selected=([{**g,'observed_at':g['ended_at'],'lanes_available':g['ended_at'] if g.get('lanes') else None} for g in maps]
              if retrospective else maps)
    examples=training_examples(selected)
    report['eligible_training_rows']=len(examples)
    try:
        artifact,scored,comparison=evaluate(examples,prop_lines)
        artifact['timing_verified']=verified
        # Identity covers the timing status as well as coefficients.
        artifact['id']=digest({k:v for k,v in artifact.items() if k!='id'})
        report['comparison']=comparison
        (out/('candidate-'+artifact['id']+'.json')).write_text(json.dumps({'artifact':artifact,'residuals':scored},allow_nan=False),encoding='utf-8')
    except ValueError as exc:
        report['blocked']=str(exc)
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',required=True)
    parser.add_argument('--input',help='Previously exported JSON; otherwise read DLTV database')
    parser.add_argument('--prop-lines',help='Previously exported dota.prop_line_snapshots JSON (else read when --input is absent)')
    parser.add_argument('--retrospective',action='store_true')
    args=parser.parse_args()
    maps=json.loads(Path(args.input).read_text(encoding='utf-8')) if args.input else load_maps()
    lines=(json.loads(Path(args.prop_lines).read_text(encoding='utf-8')) if args.prop_lines else
           None if args.input else load_prop_lines())
    print(json.dumps(run(maps,args.output,args.retrospective,lines),indent=2))
