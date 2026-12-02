"""Offline research: python -m dota_projection_run --output DIRECTORY.

--retrospective permits development experiments with availability reconstructed
from match end. Such artifacts explicitly cannot authorize member publication.
"""
import argparse
import json
from pathlib import Path
from dota_projection import training_examples, digest
from dota_projection_data import load_maps, coverage
from dota_projection_fit import evaluate


def run(maps, output, retrospective=False):
    out=Path(output);out.mkdir(parents=True,exist_ok=True)
    report=coverage(maps)
    report['timing_verified']=not retrospective
    report['release_allowed']=False
    # Archive each distinct source export without overwriting earlier snapshots.
    raw=json.dumps(maps,sort_keys=True,allow_nan=False)
    snapshot=out/('snapshot-'+digest(maps)+'.json')
    if not snapshot.exists(): snapshot.write_text(raw,encoding='utf-8')
    selected=[{**g,'observed_at':g['ended_at']} for g in maps] if retrospective else maps
    examples=training_examples(selected)
    report['eligible_training_rows']=len(examples)
    try:
        artifact,scored,comparison=evaluate(examples)
        artifact['timing_verified']=not retrospective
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
    parser.add_argument('--retrospective',action='store_true')
    args=parser.parse_args()
    maps=json.loads(Path(args.input).read_text(encoding='utf-8')) if args.input else load_maps()
    print(json.dumps(run(maps,args.output,args.retrospective),indent=2))
