import argparse, gzip, hashlib, io, json, os, shutil, tarfile, tempfile, subprocess, re, sys
from collections import defaultdict
from itertools import groupby
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0,str(ROOT))
from workflow.store import already_recorded_dm, baseline_trade_counts, dm_trade_key
BASE = ROOT / 'data' / 'base'
STATIC_FILES = ('index.html', '_worker.js', '_routes.json', '_headers', '404.html',
                'robots.txt', 'appendix/legacy.html.gz')
SHARD_PATH = re.compile(r'data/[A-Za-z0-9][A-Za-z0-9_-]*\.json')
SNAPSHOT_PATH = re.compile(r'snapshot\.([a-f0-9]{64})\.json')

# The public site is built with the retired Data App shell. Its source is no longer
# part of the production frontend, so recover it from git history (or an explicit
# offline directory) into a throwaway directory for the duration of one build.
LEGACY_APP_SOURCE_ENV = 'BOND_OBS_LEGACY_APP_SOURCE'
LEGACY_APP_REF_ENV = 'BOND_OBS_LEGACY_APP_REF'
# Last public commit that still ships the complete Data App shell. Used only
# when the shell is no longer reachable from HEAD (for example a shallow clone).
LEGACY_APP_BASELINE = '9cf195055450f2412034e09c37f74b247de12340'
LEGACY_APP_FILES = (
    'index.html', 'package.json', 'package-lock.json', 'protected-runtime.json',
    'scripts/verify-protected-runtime.mjs', 'src/data.json', 'src/main.jsx', 'src/theme.css',
)
LEGACY_APP_DIRECTORIES = ('src/content',)
LEGACY_SOURCE_PATH = 'site/app'
SOURCE_EXCLUDES = {
    '.chip', '.data-app-assets', '.data-app-offline', '.git', '.pytest_cache', '.tmp', '.venv',
    '__pycache__', 'dist', 'dist-cloud', 'dist-local', 'node_modules', 'playwright-report',
    'test-results',
}
SOURCE_EXCLUDED_FILES = {'.DS_Store'}

def digest(data): return hashlib.sha256(data).hexdigest()
def encode(obj): return json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
def read(path): return json.loads(path.read_text(encoding='utf-8'))

def copy_base(stage, manifest):
    pages = (BASE/'pages').resolve()
    snapshots = [file for file in pages.iterdir() if SNAPSHOT_PATH.fullmatch(file.name)]
    if len(snapshots)!=1 or digest(snapshots[0].read_bytes())!=SNAPSHOT_PATH.fullmatch(snapshots[0].name)[1]:
        raise ValueError('invalid base snapshot identity')
    if read(snapshots[0])['observatoryManifest']!=manifest:
        raise ValueError('base manifest differs from snapshot')
    paths = [entry['path'] for entry in manifest['shards']]
    if len(paths)!=len(set(paths)) or not all(SHARD_PATH.fullmatch(path) for path in paths):
        raise ValueError('invalid base shard paths')
    for name in (*STATIC_FILES, snapshots[0].name, *(path+'.gz' for path in paths)):
        source = (pages/name).resolve()
        if not source.is_relative_to(pages) or not source.is_file():
            raise ValueError(f'invalid base asset: {name}')
        target = stage/name
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(source,target)

def fill_missing(target, incoming):
    for key, value in incoming.items():
        if key not in target or target[key] is None or target[key] == [] or target[key] == {}:
            if value is not None and value != [] and value != {}: target[key] = value
        elif key == 'sourceRefs' and isinstance(target[key], list) and isinstance(value, list):
            target[key].extend(item for item in value if item not in target[key])
        elif isinstance(target[key], dict) and isinstance(value, dict):
            fill_missing(target[key], value)

def data_app_builder() -> Path:
    """Locate the installed Data App builder used by the legacy static release."""
    explicit = os.environ.get('DATA_APP_BUILDER')
    plugin = Path.home()/'.codex/plugins/cache/openai-curated-remote/data-analytics'
    candidates = [Path(explicit).expanduser()] if explicit else []
    if plugin.is_dir():
        candidates.extend(sorted(plugin.glob('*/scripts/data-app.mjs'), reverse=True))
        candidates.extend(sorted(plugin.glob('*/output_formats/html/scripts/data-app.mjs'), reverse=True))
    candidates.append(plugin/'1.1.0-exp-homepage/scripts/data-app.mjs')
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        'Data App builder not found; set DATA_APP_BUILDER to the installed data-app.mjs path')


def _validate_legacy_source(path: Path) -> Path:
    path = path.expanduser().resolve()
    missing = [name for name in LEGACY_APP_FILES if not (path/name).is_file()]
    missing += [name for name in LEGACY_APP_DIRECTORIES if not (path/name).is_dir()]
    if missing:
        raise ValueError(f'legacy Data App source is incomplete: {path} (missing {", ".join(missing)})')
    return path


def _copy_source_tree(source: Path, destination: Path) -> None:
    for directory, names, files in os.walk(source):
        names[:] = [name for name in names if name not in SOURCE_EXCLUDES]
        for name in names + files:
            if name in SOURCE_EXCLUDES or name in SOURCE_EXCLUDED_FILES:
                continue
            entry = Path(directory)/name
            if entry.is_symlink():
                raise ValueError(f'legacy Data App source must not contain symlinks: {entry}')
    shutil.copytree(
        source, destination, symlinks=False,
        ignore=lambda _directory, names: {
            name for name in names if name in SOURCE_EXCLUDES or name in SOURCE_EXCLUDED_FILES
        },
    )


def _extract_legacy_ref(ref: str, destination: Path) -> Path:
    archive = subprocess.run(
        ['git', 'archive', '--format=tar', ref, LEGACY_SOURCE_PATH],
        cwd=ROOT, check=True, capture_output=True,
    ).stdout
    members = []
    with tarfile.open(fileobj=io.BytesIO(archive), mode='r:') as bundle:
        for member in bundle.getmembers():
            parts = tuple(part for part in member.name.split('/') if part)
            if len(parts) < 3 or parts[:2] != ('site', 'app'):
                continue
            if any(part in ('.', '..') for part in parts) or member.issym() or member.islnk():
                raise ValueError(f'unsafe legacy Data App archive entry: {member.name}')
            members.append((member, parts))
        for member, parts in members:
            target = destination.joinpath(*parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                source = bundle.extractfile(member)
                if source is None:
                    raise ValueError(f'unreadable legacy Data App archive entry: {member.name}')
                with source, target.open('wb') as handle:
                    shutil.copyfileobj(source, handle)
    return destination/'site'/'app'


def _legacy_ref_with_source(anchor: str) -> str:
    """Return the newest commit reachable from `anchor` that still carries the shell."""
    history = subprocess.run(
        ['git', 'rev-list', anchor, '--', f'{LEGACY_SOURCE_PATH}/protected-runtime.json'],
        cwd=ROOT, check=True, capture_output=True, text=True,
    ).stdout.split()
    for revision in history:
        present = subprocess.run(
            ['git', 'cat-file', '-e', f'{revision}:{LEGACY_SOURCE_PATH}/protected-runtime.json'],
            cwd=ROOT, capture_output=True,
        )
        if present.returncode == 0:
            return revision
    return ''


def legacy_app_source(destination: Path) -> Path:
    """Materialize the retired Data App shell outside the production frontend tree.

    Priority: an explicit offline directory, an explicit git ref, the newest
    historical commit that still contains the shell, then the current tree only
    when it still carries the complete legacy layout. Dependencies, build output
    and local caches are always excluded so nothing from a developer's working
    copy leaks into the public release.
    """
    explicit = os.environ.get(LEGACY_APP_SOURCE_ENV)
    if explicit:
        app = destination/'app'
        _copy_source_tree(_validate_legacy_source(Path(explicit)), app)
        return _validate_legacy_source(app)
    ref = os.environ.get(LEGACY_APP_REF_ENV)
    try:
        if ref:
            resolved = subprocess.run(
                ['git', 'rev-parse', '--verify', f'{ref}^{{commit}}'],
                cwd=ROOT, check=True, capture_output=True, text=True,
            ).stdout.strip()
            resolved = _legacy_ref_with_source(resolved)
        else:
            resolved = _legacy_ref_with_source('HEAD')
            if not resolved:
                # Shallow or rewritten history: fall back to the pinned public
                # commit that still contains the complete shell.
                probe = subprocess.run(
                    ['git', 'cat-file', '-e', f'{LEGACY_APP_BASELINE}:{LEGACY_SOURCE_PATH}/protected-runtime.json'],
                    cwd=ROOT, capture_output=True,
                )
                if probe.returncode == 0:
                    resolved = LEGACY_APP_BASELINE
    except (OSError, subprocess.CalledProcessError) as error:
        raise FileNotFoundError(
            f'cannot recover the legacy Data App source from git; set {LEGACY_APP_SOURCE_ENV} '
            f'to an offline copy or {LEGACY_APP_REF_ENV} to a commit') from error
    if resolved:
        return _validate_legacy_source(_extract_legacy_ref(resolved, destination))
    current = ROOT/LEGACY_SOURCE_PATH
    if all((current/name).is_file() for name in LEGACY_APP_FILES):
        app = destination/'app'
        _copy_source_tree(current, app)
        return _validate_legacy_source(app)
    raise FileNotFoundError(
        f'legacy Data App source is not in history or the working tree; set {LEGACY_APP_SOURCE_ENV} '
        f'to an offline copy')


def compile_app(stage: Path, manifest: dict) -> None:
    snap = next(stage.glob('snapshot.*.json')); snapshot=read(snap); snapshot['observatoryManifest']=manifest; snapshot.setdefault('meta', {})['releaseIdentity']=digest(encode(manifest))
    work = Path(tempfile.mkdtemp(prefix='.bond-legacy-app-', dir=stage.parent))
    try:
        app = legacy_app_source(work)
        source=read(app/'src/data.json')
        if source.get('buildStatus'): snapshot['buildStatus']=source['buildStatus']
        (app/'src/data.json').write_bytes(encode(snapshot))
        builder = data_app_builder()
        subprocess.run([os.environ.get('NODE', 'node'), str(builder), 'build', '--project-dir', str(app), '--separate-data'], check=True)
        info=read(app/'dist/data-app-build.json')
        snap.unlink()
        shutil.copy2(app/'dist/index.html',stage/'index.html')
        shutil.copy2(app/'dist'/info['snapshot']['path'],stage/info['snapshot']['path'])
    finally:
        shutil.rmtree(work, ignore_errors=True)

def build(imports: Path, output: Path, published: set[str] | None = None, *, bond_files=False, valuation_overrides=None,
          curve_workbook=None, curve_target=None, issue_methods=None, observation_windows=None) -> None:
    if any(value not in {'公募', '私募'} for value in (issue_methods or {}).values()):
        raise ValueError('发行方式必须为已核的公募或私募')
    if valuation_overrides is not None and (not bond_files or not valuation_overrides.is_dir()):
        raise ValueError('valuation overrides require --bond-files and an existing directory')
    if bool(curve_workbook)!=bool(curve_target) or curve_workbook and not bond_files:
        raise ValueError('curve input requires --bond-files, --curve-workbook and --curve-target')
    output = output.resolve()
    if output == ROOT or output in ROOT.parents or output == ROOT / 'data' or ROOT / 'data' in output.parents or output == ROOT / 'site' or ROOT / 'site' in output.parents:
        raise ValueError('unsafe output path')
    output.parent.mkdir(parents=True, exist_ok=True)
    marker = '.bond-observatory-build'
    if output.exists() and output != ROOT / 'dist' and not (output / marker).is_file(): raise ValueError('refusing to replace unmarked output')
    lock = output.with_name(output.name + '.build-lock')
    lock.mkdir()
    try:
        stage = Path(tempfile.mkdtemp(prefix='.site-build-', dir=output.parent))
    except BaseException:
        lock.rmdir()
        raise
    backup = output.with_name(output.name + '.previous')
    try:
        manifest = read(BASE / 'manifest.json')
        copy_base(stage,manifest)
        bundles = []
        intervals=defaultdict(list)
        catalog={c['code']:c for c in reversed(manifest['catalog'])}
        groups={}
        for item in manifest['catalog']:
            if item.get('shardKey'):
                groups.setdefault(item.get('issuer'),item['shardKey'])
        for f in sorted(imports.glob('*/*/bundle.json')):
            receipt = read(f.with_name('receipt.json'))
            raw = f.read_bytes()
            if receipt.get('status') != 'complete' or receipt.get('bundleSha256') != digest(raw): raise ValueError(f'invalid receipt: {f}')
            b = json.loads(raw)
            c = b['catalog']
            if b['schemaVersion'] != 1 or c['id'] != c['code'] or f.parent.parent.name != c['code'] or f.parent.name != b['start']+'--'+b['end'] or b['start'] > b['end']: raise ValueError(f'invalid bundle: {f}')
            code=c['code']
            for lo,hi in intervals[code]:
                if b['start']<=hi and lo<=b['end']: raise ValueError('overlapping import ranges')
            intervals[code].append((b['start'],b['end']))
            existing=catalog.get(code)
            if existing and existing['issuer']!=c['issuer']: raise ValueError('catalog issuer mismatch')
            group=existing['shardKey'] if existing else groups.setdefault(c['issuer'],c['shardKey'])
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*',group): raise ValueError('invalid shard key')
            if group=='calendar': raise ValueError('reserved shard key: calendar')
            if not existing:
                c=dict(c,shardKey=group,issuerId=group)
                catalog[code]=c
                manifest['catalog'].append(c)
            elif b.get('tradeMerge')=='provider_count':
                fill_missing(existing,c)
            bundles.append((group,f,b['start'],b['end'],receipt['bundleSha256']))
        if bundles:
            del raw,b,c
        restricted=False
        if published is not None:
            available={c['code'] for c in manifest['catalog'] if c.get('kind')!='curve'}
            if not published: raise ValueError('empty selection')
            if not set(published)<=available: raise ValueError('unknown published code')
            restricted=set(published)!=available
        rewritten=set()
        changed = {}
        baseline_indexes = {}
        trade_counts = {}
        def shard(group, year, calendar=False):
            key = ('calendar' if calendar else group, year)
            if key not in changed:
                entry = next((x for x in manifest['shards'] if x['year'] == year and (x.get('kind') == 'calendar' if calendar else x.get('group') == group)), None)
                if entry:
                    raw = gzip.decompress((stage / (entry['path']+'.gz')).read_bytes())
                    if digest(raw) != entry['sha256']: raise ValueError('base shard hash mismatch')
                    data = json.loads(raw)
                else:
                    data = {'version':manifest['version'], **({'calendar':{}, 'closedCalendar':{}} if calendar else {'observations':[], 'quantities':[], 'sourceRows':[]})}
                changed[key] = (entry, data)
                baseline_indexes[key] = {field: {(r.get('id'),r.get('date'),r.get('kind')): r for r in data.get(field, [])} for field in ('observations','quantities','sourceRows')}
            return changed[key][1]
        def flush_group(group):
            for key in [key for key in changed if key[0]==group]:
                _,year=key
                entry,data=changed.pop(key)
                baseline_indexes.pop(key)
                trade_counts.pop(key,None)
                if restricted and group!='calendar':
                    for field in ('observations','quantities'):
                        data[field]=[r for r in data.get(field,[]) if r.get('id') in published]
                    data['sourceRows']=[r for r in data.get('sourceRows',[]) if (r.get('id') or r.get('代码')) in published]
                raw=encode(data); sha=digest(raw); name=f'data/{group}-{year}-{sha[:12]}.json'
                (stage/(name+'.gz')).write_bytes(gzip.compress(raw,mtime=0))
                if entry:
                    manifest['shards'].remove(entry)
                    old_path=stage/(entry['path']+'.gz')
                    if old_path!=stage/(name+'.gz'): old_path.unlink()
                manifest['shards'].append(dict(year=year,path=name,sha256=sha,
                    **({'kind':'calendar'} if group=='calendar' else {'group':group})))
                rewritten.add(key)
        def merge_bundle(b,group):
            c=b['catalog']
            for field in ('observations','quantities','sourceRows'):
                for row in b[field]:
                    date = row.get('date')
                    if field == 'sourceRows':
                        # 来源行统一按 id 识别，「代码」仅作历史行回退：两字段同时存在且不一致
                        # 必须在构建阶段报错，否则受限白名单按「代码」优先会误留未选券的行。
                        rid, scode = row.get('id'), row.get('代码')
                        if rid and scode and rid != scode: raise ValueError(f'来源行标识冲突: id={rid} 代码={scode}')
                    if not date or not b['start'] <= date <= b['end'] or row.get('id') != c['code']: raise ValueError(f'invalid {field} row')
                    data = shard(group, int(date[:4])); rows = data[field]
                    if b.get('tradeMerge')=='provider_count' and field=='observations' and dm_trade_key(row) is not None:
                        shard_key=(group,int(date[:4]))
                        if shard_key not in trade_counts:
                            trade_counts[shard_key]=baseline_trade_counts(rows)
                        if row.get('status')!='no_return' and not already_recorded_dm(row,trade_counts[shard_key]):
                            rows.append(row)
                        continue
                    key = (row['id'], date, row.get('kind'))
                    baseline = baseline_indexes[(group, int(date[:4]))][field].get(key)
                    if baseline is not None:
                        if (field == 'quantities' or (field == 'observations' and row.get('kind') == 'valuation')) and row.get('status') != 'no_return':
                            fill_missing(baseline, row)
                    elif row.get('status') != 'no_return':
                        rows.append(row)
            for field in ('calendar','closedCalendar'):
                for market, dates in b[field].items():
                    for date in dates:
                        if not b['start'] <= date <= b['end']: raise ValueError('calendar date outside range')
                        data=shard(None,int(date[:4]),True); values=data.setdefault(field,{}).setdefault(market,[])
                        if date not in values: values.append(date); values.sort()
        for group,records in groupby(sorted(bundles),key=lambda item:item[0]):
            for _,path,_,_,expected in records:
                content=path.read_bytes()
                if digest(content)!=expected: raise ValueError(f'import changed during build: {path}')
                merge_bundle(json.loads(content),group)
            flush_group(group)
        flush_group('calendar')
        if restricted:
            manifest['catalog']=[c for c in manifest['catalog'] if c.get('kind')=='curve' or c['code'] in published]
            for entry in list(manifest['shards']):
                group=entry.get('group')
                if group and (group,entry['year']) not in rewritten:
                    shard(group,entry['year'])
                    flush_group(group)
            (stage/'appendix/legacy.html.gz').write_bytes(gzip.compress('此发布版本仅包含所选债券，完整历史附录不可用。'.encode('utf-8'),mtime=0))
        if bundles:
            manifest['dateRange']={'first':min('2019-01-01',*(b[2] for b in bundles)),
                                   'last':max('2026-10-31',*(b[3] for b in bundles))}
            for item in manifest['catalog']:
                windows = intervals.get(item['code'])
                if windows:
                    item['collectionWindows'] = [list(window) for window in sorted(windows)]
        for item in manifest['catalog']:
            if item.get('kind') == 'curve':
                continue
            code = item['code']
            if code in (issue_methods or {}):
                item['issueMethod'] = issue_methods[code]
            if code in (observation_windows or {}):
                item['observationWindow'] = list(observation_windows[code])
        if bond_files:
            from workflow.bond_packages import repackage
            curve_nodes=()
            if curve_workbook:
                from workflow.curve_source import read_curve_workbook
                registry,curve_nodes,_=read_curve_workbook(curve_workbook,curve_target)
                curve_nodes=[node for node in curve_nodes if node['date']<=curve_target]
                manifest['curveRegistry']=registry
                if any(node['family'] not in manifest['families'] for node in curve_nodes):
                    raise ValueError('Curve family not in catalog')
            repackage(stage,manifest,valuation_overrides=valuation_overrides,curve_nodes=curve_nodes,imports=imports)
        compile_app(stage, manifest)
        for entry in manifest['shards']:
            raw=gzip.decompress((stage/(entry['path']+'.gz')).read_bytes())
            if digest(raw) != entry['sha256']: raise ValueError('output shard hash mismatch')
        snapshot_file = next(stage.glob('snapshot.*.json'))
        if not SNAPSHOT_PATH.fullmatch(snapshot_file.name) or digest(snapshot_file.read_bytes()) != SNAPSHOT_PATH.fullmatch(snapshot_file.name)[1]: raise ValueError('output snapshot hash mismatch')
        if read(snapshot_file)['observatoryManifest'] != manifest: raise ValueError('output snapshot manifest mismatch')
        allowed = set(STATIC_FILES) | {p.name for p in stage.glob('snapshot.*.json')} | {e['path']+'.gz' for e in manifest['shards']}
        if len(list(stage.glob('snapshot.*.json'))) != 1 or {p.relative_to(stage).as_posix() for p in stage.rglob('*') if p.is_file()} != allowed: raise ValueError('unexpected public asset')
        if any(f.stat().st_size > 25 * 1024 * 1024 for f in stage.rglob('*') if f.is_file()): raise ValueError('asset exceeds 25 MiB')
        (stage/marker).write_text('bond-observatory build v1\n', encoding='utf-8')
        if backup.exists(): raise ValueError(f'backup already exists: {backup}')
        if output.exists(): os.replace(output,backup)
        try: os.replace(stage,output)
        except BaseException:
            if backup.exists(): os.replace(backup,output)
            raise
        if backup.exists(): shutil.rmtree(backup)
    finally:
        if stage.exists(): shutil.rmtree(stage)
        lock.rmdir()

if __name__ == '__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--imports',type=Path,default=ROOT/'data/imports'); parser.add_argument('--output',type=Path,default=ROOT/'dist'); parser.add_argument('--database',type=Path); parser.add_argument('--published'); parser.add_argument('--bond-files',action='store_true'); parser.add_argument('--valuation-overrides',type=Path); parser.add_argument('--curve-workbook',type=Path); parser.add_argument('--curve-target'); args=parser.parse_args()
    if args.database is not None:
        if args.published is None:
            selection = None
        elif args.published.lstrip().startswith('['):
            selection = json.loads(args.published)
        else:
            selection = read(Path(args.published))
        if not isinstance(selection, list) or not all(isinstance(c, str) and c for c in selection): raise ValueError('published must be a JSON array of codes')
        if not selection: raise ValueError('empty selection')
        from workflow.store import verify_base, materialize_imports
        verify_base(args.database)
        with tempfile.TemporaryDirectory(prefix='bond-imports-') as directory:
            materialize_imports(args.database, Path(directory))
            build(Path(directory), args.output, set(selection),bond_files=args.bond_files,valuation_overrides=args.valuation_overrides,
                  curve_workbook=args.curve_workbook,curve_target=args.curve_target)
    else:
        if args.published is not None: raise ValueError('--published requires --database')
        build(args.imports,args.output,bond_files=args.bond_files,valuation_overrides=args.valuation_overrides,
              curve_workbook=args.curve_workbook,curve_target=args.curve_target)



