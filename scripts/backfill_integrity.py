"""Verify isolated backfill files before saving a resumable GitHub copy."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3


def inspect(root):
    root=Path(root).resolve()
    if not root.is_dir():raise ValueError('history directory missing')
    files=[]
    for path in sorted(root.rglob('*')):
        if path.is_symlink():raise ValueError('history must not contain links')
        if not path.is_file() or path.name=='integrity.json' or path.name.endswith('-shm'):continue
        with path.open('rb') as stream:
            header=stream.read(16);stream.seek(0)
            digest=hashlib.file_digest(stream,'sha256').hexdigest()
        item={'path':path.relative_to(root).as_posix(),'bytes':path.stat().st_size,'sha256':digest}
        if header==b'SQLite format 3\x00':
            with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=5) as con:
                if con.execute('PRAGMA quick_check').fetchall()!=[('ok',)]:
                    raise ValueError('history database integrity failed')
                item['tables']={}
                for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                    quoted='"'+name.replace('"','""')+'"'
                    item['tables'][name]=con.execute('SELECT COUNT(*) FROM '+quoted).fetchone()[0]
        elif path.suffix=='.db':
            raise ValueError('history database header invalid')
        files.append(item)
    return {'files':files,'database_count':sum('tables' in f for f in files),'bytes':sum(f['bytes'] for f in files)}


def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True)
    p.add_argument('--verify',action='store_true');a=p.parse_args()
    a.root.mkdir(parents=True,exist_ok=True)
    if a.verify and (a.root/'integrity.json').exists():
        previous=json.loads((a.root/'integrity.json').read_text(encoding='utf-8'))
        for item in previous['files']:
            path=(a.root/item['path']).resolve()
            if not path.is_relative_to(a.root.resolve()):raise ValueError('invalid history manifest path')
            with path.open('rb') as stream:
                if hashlib.file_digest(stream,'sha256').hexdigest()!=item['sha256']:
                    raise ValueError('restored history checksum mismatch')
    result=inspect(a.root)
    (a.root/'integrity.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='files'}))


if __name__=='__main__':main()
