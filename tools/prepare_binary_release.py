"""Stamp and package the Windows build; publish only artifacts produced here."""
import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from binary_updates import version_tuple,https_url,UNITS,DESKTOP_UNITS,DESKTOP_REQUIRED
from release_notes import notes_text

BROWSER_FILES = {'TwitchTuneBridge.exe', 'BROWSER_EXTENSION.md'}


def validate_repository(repository):
    if not isinstance(repository,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+',repository) or repository.split('/')[1] in ('.','..'):
        raise ValueError('Укажи репозиторий owner/name.')


def stamp(root,version,repository):
    version_tuple(version);validate_repository(repository)
    channel='https://github.com/'+repository+'/releases/latest/download/latest.json'
    desktop_channel='https://github.com/'+repository+'/releases/latest/download/latest-desktop.json'
    (Path(root)/'release_version.py').write_text('VERSION='+repr(version)+'\nUPDATE_URL='+repr(channel)+'\nDESKTOP_UPDATE_URL='+repr(desktop_channel)+'\n',encoding='utf-8')
    desktop = Path(root)/'desktop/package.json'
    if desktop.is_file():
        config = json.loads(desktop.read_text(encoding='utf-8'))
        config['version'] = version
        desktop.write_text(json.dumps(config,indent=2), encoding='utf-8')
    return channel


def package_build(folder,output,version,repository,asset_name='TwitchTune-Windows-x64.zip',manifest_name='latest.json'):
    version_tuple(version);validate_repository(repository);stamp_path='https://github.com/'+repository+'/releases/download/v'+version+'/'+asset_name
    https_url(stamp_path)
    folder=Path(folder);output=Path(output);output.mkdir(parents=True,exist_ok=True)
    desktop = (folder/'resources/app.asar').is_file()
    complete = all((folder/name).is_file() for name in DESKTOP_REQUIRED) if desktop else (folder/'_internal').is_dir()
    if not (folder/'TwitchTune.exe').is_file() or not complete:raise ValueError('Сначала собери Windows onedir-приложение.')
    info=dict(app='TwitchTune',version=version,updater=2 if desktop else 1)
    (folder/'release-info.json').write_text(json.dumps(info),encoding='utf-8')
    for path in folder.iterdir():
        if path.name in (DESKTOP_UNITS if desktop else UNITS):
            continue
        if desktop or path.name not in BROWSER_FILES or not path.is_file() or (folder/'_internal'/path.name).exists():
            raise ValueError('В папке сборки есть посторонние файлы.')
    archive=output/asset_name
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=2) as zipped:
        for path in sorted(folder.rglob('*')):
            if path.is_symlink():raise ValueError('Сборка содержит символьную ссылку.')
            if path.is_file():
                relative = path.relative_to(folder)
                # Existing updaters only accept the original top-level release entries.
                if path.parent == folder and path.name in BROWSER_FILES:
                    relative = Path('_internal') / path.name
                zipped.write(path, 'TwitchTune/' + relative.as_posix())
    digest=hashlib.sha256()
    with archive.open('rb') as stream:
        while chunk:=stream.read(1024*1024):digest.update(chunk)
    manifest=dict(info,platform='windows-x64',url=stamp_path,size=archive.stat().st_size,sha256=digest.hexdigest(),
                  notes=notes_text(version) or 'Обновление TwitchTune '+version)
    (output/manifest_name).write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    return archive


def chunks(data):
    # Content boundaries survive insertions in an EXE.
    start = 0
    while start < len(data):
        end = min(start + 256*1024, len(data))
        marker = data.find(bytes((147,175)), start + 8192, end)
        if marker >= 0:
            end = marker + 2
        yield start, memoryview(data)[start:end]
        start = end


def encode_change(old,new):
    if old == new:
        return ([[0,len(new)]] if new else []), b''
    offsets = {hashlib.sha256(block).digest(): pos for pos,block in chunks(old)}
    payload = bytearray()
    ranges = []
    for _,block in chunks(new):
        pos = offsets.get(hashlib.sha256(block).digest(), -1)
        if pos == -1:
            payload.extend(block)
        if ranges and ((pos == -1 and ranges[-1][0] == -1) or
                       (ranges[-1][0] >= 0 and sum(ranges[-1]) == pos)):
            ranges[-1][1] += len(block)
        else:
            ranges.append([pos,len(block)])
    return ranges,payload


def make_delta(folder,previous,output,version,repository,asset_name,manifest_name):
    """Compare final ZIP layouts, including packaging-time relocations."""
    version_tuple(version)
    validate_repository(repository)
    output = Path(output)
    manifest_path = output/manifest_name
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    archive = output/asset_name
    files = {}
    with zipfile.ZipFile(previous) as old, zipfile.ZipFile(folder) as current:
        before = json.loads(old.read('TwitchTune/release-info.json'))
        after = json.loads(current.read('TwitchTune/release-info.json'))
        base = before['version']
        if (version_tuple(base) >= version_tuple(version) or after['version'] != version
                or before['updater'] != after['updater'] or manifest['version'] != version):
            raise ValueError('Нужны две последовательные сборки одного типа.')
        with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as zipped:
            for name in current.namelist():
                data = current.read(name)
                original = old.read(name) if name in old.NameToInfo else b''
                ranges,payload = encode_change(original,data)
                files[name] = dict(sha256=hashlib.sha256(data).hexdigest(),chunks=ranges)
                zipped.writestr(name,payload)
            metadata = dict(kind='blocks-v1',base_version=base,version=version,files=files)
            zipped.writestr('TwitchTune/.delta.json',json.dumps(metadata,separators=(',',':')))
    size = archive.stat().st_size
    if size >= manifest['size']:
        return 'Full package is smaller'
    with archive.open('rb') as source:
        digest = hashlib.file_digest(source,'sha256').hexdigest()
    channel = 'https://github.com/'+repository+'/releases/download/v'+version+'/'+asset_name
    manifest['delta'] = dict(base_version=base,url=channel,size=size,sha256=digest)
    manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    return archive


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=('stamp','package','delta'))
    parser.add_argument('--version',required=True);parser.add_argument('--repository',required=True)
    parser.add_argument('--folder',default='dist/TwitchTune');parser.add_argument('--output',default='release')
    parser.add_argument('--asset-name',default='TwitchTune-Windows-x64.zip');parser.add_argument('--manifest-name',default='latest.json')
    parser.add_argument('--previous',default='')
    args=parser.parse_args();root=Path(__file__).resolve().parents[1]
    if args.action=='stamp':print(stamp(root,args.version,args.repository))
    elif args.action=='package':print(package_build(root/args.folder,root/args.output,args.version,args.repository,args.asset_name,args.manifest_name))
    else:
        if not args.previous:parser.error('--previous обязателен для delta')
        print(make_delta(root/args.folder,root/args.previous,root/args.output,args.version,args.repository,args.asset_name,args.manifest_name))
