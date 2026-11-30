"""Build an offline export from a normal candidate, without modifying the candidate."""
import argparse, base64, gzip, hashlib, json, os, re, shutil, subprocess, tempfile
from pathlib import Path
from build import SHARD_PATH, SNAPSHOT_PATH, STATIC_FILES, data_app_builder

ROOT = Path(__file__).resolve().parents[1]
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('candidate', type=Path)
    parser.add_argument('output', type=Path)
    args=parser.parse_args()
    candidate=args.candidate.resolve()
    if (candidate/'.bond-observatory-build').read_text(encoding='utf-8').strip() != 'bond-observatory build v1': raise ValueError('invalid build marker')
    snapshots=list(candidate.glob('snapshot.*.json'))
    if len(snapshots)!=1: raise ValueError('expected one snapshot')
    raw=snapshots[0].read_bytes()
    match=SNAPSHOT_PATH.fullmatch(snapshots[0].name)
    if not match or hashlib.sha256(raw).hexdigest()!=match[1]: raise ValueError('invalid snapshot hash')
    manifest=json.loads(raw)['observatoryManifest']
    index=(candidate/'index.html').read_text(encoding='utf-8')
    refs=re.findall(r'<meta\s+name=[\"\']data-app-local-snapshot[\"\']\s+content=[\"\']([^\"\']+)[\"\']',index)
    if refs != [snapshots[0].name]: raise ValueError('index snapshot reference mismatch')
    allowed=set(STATIC_FILES)|{snapshots[0].name,'.bond-observatory-build'}|{entry['path']+'.gz' for entry in manifest['shards']}
    actual={p.relative_to(candidate).as_posix() for p in candidate.rglob('*') if p.is_file()}
    if actual != allowed or any(p.is_symlink() for p in candidate.rglob('*')): raise ValueError('unexpected public asset')
    appendix=(candidate/'appendix/legacy.html.gz').read_bytes()
    if appendix != (ROOT/'data/base/pages/appendix/legacy.html.gz').read_bytes(): raise ValueError('appendix differs from public base')
    gzip.decompress(appendix)
    assets={'appendix/legacy.html':base64.b64encode(appendix).decode('ascii')}
    for entry in manifest['shards']:
        path=entry['path']
        if not SHARD_PATH.fullmatch(path) or path in assets: raise ValueError('invalid shard path')
        compressed=(candidate/(path+'.gz')).read_bytes()
        if hashlib.sha256(gzip.decompress(compressed)).hexdigest()!=entry['sha256']: raise ValueError('invalid shard hash: '+path)
        assets[path]=base64.b64encode(compressed).decode('ascii')
    builder=data_app_builder()
    with tempfile.TemporaryDirectory(prefix='bond-portable-') as tmp:
        app=Path(tmp)/'app'
        shutil.copytree(ROOT/'site/app',app,ignore=shutil.ignore_patterns('dist','.data-app-offline','node_modules'))
        (app/'src/data.json').write_bytes(raw)
        node=os.environ.get('NODE','node')
        subprocess.run([node,str(builder),'build','--project-dir',str(app),'--separate-data'],check=True)
        export=app/'.data-app-offline/exports/dashboard.html'
        subprocess.run([node,str(builder),'export-offline','--project-dir',str(app),'--output',str(export)],check=True)
        html=export.read_text(encoding='utf-8')
        payload='<script type="application/json" id="bond-portable-shards">'+json.dumps(assets,separators=(',',':'))+'</script>'
        if '</head>' not in html: raise ValueError('missing head')
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(html.replace('</head>',payload+'</head>',1),encoding='utf-8')
if __name__=='__main__': main()
