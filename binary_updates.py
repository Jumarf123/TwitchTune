"""HTTPS release checking, verified staging and a Python-free Windows handoff."""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
from pathlib import Path,PurePosixPath
from urllib.parse import urlparse,urljoin
import requests

MAX_ARCHIVE=1024*1024*1024
MAX_EXTRACT=2*1024*1024*1024
UNITS={'TwitchTune.exe','_internal','release-info.json','run_debug.bat'}
DESKTOP_UNITS = {
    'TwitchTune.exe', 'release-info.json', 'resources', 'locales', 'chrome_100_percent.pak',
    'chrome_200_percent.pak', 'd3dcompiler_47.dll', 'dxcompiler.dll', 'dxil.dll', 'electron_wer.dll',
    'ffmpeg.dll', 'icudtl.dat', 'LICENSE', 'LICENSE.electron.txt', 'LICENSES.chromium.html',
    'resources.pak', 'snapshot_blob.bin', 'v8_context_snapshot.bin', 'version',
    'vk_swiftshader_icd.json', 'vk_swiftshader.dll', 'vulkan-1.dll',
}
DESKTOP_REQUIRED = ('resources/app.asar', 'resources/dist/index.html',
                    'resources/TwitchTuneWeb/twitchtune_EU.exe', 'resources/TwitchTuneWeb/twitchtune_RU.exe',
                    'resources/TwitchTuneWeb/_internal/apply_binary_update.ps1',
                    'locales/en-US.pak', 'resources.pak', 'icudtl.dat', 'ffmpeg.dll')


class UpdateError(RuntimeError):pass


def version_tuple(value):
    if not isinstance(value,str) or not re.fullmatch(r'(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)',value):
        raise UpdateError('Неверный номер версии обновления.')
    return tuple(map(int,value.split('.')))


def https_url(value):
    if not isinstance(value,str) or len(value)>4096:raise UpdateError('Неверный адрес обновлений.')
    parsed=urlparse(value)
    try:valid=parsed.scheme=='https' and parsed.hostname and not parsed.username and not parsed.password and parsed.port in (None,443)
    except ValueError:valid=False
    if not valid:raise UpdateError('Для обновлений нужен адрес HTTPS без пароля.')
    return value


def open_https(url):
    for _ in range(6):
        response=requests.get(https_url(url),stream=True,allow_redirects=False,timeout=(5,15),headers={'User-Agent':'TwitchTune updater','Accept':'application/json,application/zip'})
        if response.status_code in (301,302,303,307,308):
            location=response.headers.get('Location','');response.close()
            url=https_url(urljoin(url,location));continue
        if response.status_code!=200:
            response.close();raise UpdateError('Сервер обновлений недоступен. Попробуй позже.')
        return response
    raise UpdateError('Слишком много перенаправлений сервера обновлений.')


def read_manifest(url,cancelled=lambda:False, *, desktop=False):
    try:
        with open_https(url) as response:
            body=bytearray()
            for chunk in response.iter_content(16384):
                if cancelled():raise UpdateError('Проверка обновления отменена.')
                body.extend(chunk)
                if len(body)>65536:raise UpdateError('Некорректный ответ сервера обновлений.')
        data=json.loads(body.decode('utf-8-sig'))
        if not isinstance(data,dict) or data.get('app')!='TwitchTune' or data.get('platform')!='windows-x64':
            raise UpdateError('Обновление не подходит для TwitchTune Windows x64.')
        version_tuple(data.get('version'));https_url(data.get('url'))
        if not re.fullmatch(r'[a-fA-F0-9]{64}',str(data.get('sha256',''))):raise UpdateError('Нет контрольной суммы обновления.')
        if type(data.get('size')) is not int or not 0<data['size']<=MAX_ARCHIVE:raise UpdateError('Неподдерживаемый размер обновления.')
        if data.get('updater',1)!=(2 if desktop else 1):raise UpdateError('Этот выпуск предназначен для другой сборки TwitchTune.')
        # A GitHub release must stay within the configured repository.
        channel=urlparse(url);asset=urlparse(data['url'])
        if channel.hostname=='github.com':
            pieces=channel.path.strip('/').split('/')
            if len(pieces)<2 or asset.hostname!='github.com' or not asset.path.startswith('/'+'/'.join(pieces[:2])+'/releases/download/'):
                raise UpdateError('Файл обновления находится вне настроенного репозитория.')
        elif asset.hostname!=channel.hostname:raise UpdateError('Адрес файла не относится к серверу обновлений.')
        delta=data.get('delta')
        if delta is not None:
            if not isinstance(delta,dict) or not re.fullmatch(r'(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)',str(delta.get('base_version',''))):
                raise UpdateError('Некорректное описание компактного обновления.')
            delta_url=https_url(delta.get('url'))
            delta_asset=urlparse(delta_url)
            if delta_asset.hostname!=channel.hostname or (channel.hostname=='github.com' and (delta_asset.hostname!='github.com' or
                    not delta_asset.path.startswith('/'+'/'.join(channel.path.strip('/').split('/')[:2])+'/releases/download/'))):
                raise UpdateError('Файл компактного обновления находится вне настроенного репозитория.')
            if not re.fullmatch(r'[a-fA-F0-9]{64}',str(delta.get('sha256',''))) or type(delta.get('size')) is not int or not 0<delta['size']<=MAX_ARCHIVE:
                raise UpdateError('Некорректная контрольная сумма компактного обновления.')
        return {**data,'sha256':data['sha256'].lower(),'notes':str(data.get('notes') or '')[:5000]}
    except UpdateError:raise
    except Exception:raise UpdateError('Не удалось проверить обновление. Проверь интернет или повтори позже.') from None


def download_package(manifest,folder,cancelled=lambda:False,progress=lambda *_:None):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    partial=folder/'package.zip.part';complete=folder/'package.zip'
    try:
        digest=hashlib.sha256();total=0
        with open_https(manifest['url']) as response,partial.open('wb') as output:
            for chunk in response.iter_content(256*1024):
                if cancelled():raise UpdateError('Загрузка обновления отменена.')
                total+=len(chunk)
                if total>manifest['size'] or total>MAX_ARCHIVE:raise UpdateError('Размер загруженного файла не совпал с описанием.')
                output.write(chunk);digest.update(chunk);progress(total,manifest['size'])
        if total!=manifest['size'] or digest.hexdigest()!=manifest['sha256']:raise UpdateError('Файл обновления повреждён: контрольная сумма не совпала.')
        partial.replace(complete);return complete
    except UpdateError:raise
    except Exception:raise UpdateError('Не удалось скачать обновление. Текущая версия не изменена.') from None
    finally:partial.unlink(missing_ok=True)


def choose_delta(manifest,target):
    """Select a compact package only when it matches the installed release."""
    delta=manifest.get('delta') if isinstance(manifest,dict) else None
    if not isinstance(delta,dict):return manifest
    try:info=json.loads((Path(target)/'release-info.json').read_text(encoding='utf-8'))
    except (OSError,ValueError,TypeError):return manifest
    if not isinstance(info,dict) or info.get('version')!=delta.get('base_version') or delta['size']>=manifest['size']:return manifest
    return {**manifest,'url':delta['url'],'size':delta['size'],'sha256':delta['sha256'].lower(),'package_kind':'delta'}


def restore_file(target,relative,recipe,patch,output,cancelled,budget):
    """Copy ranges only from the same installed file. -1 marks new bytes."""
    digest = hashlib.sha256()
    source = None
    try:
        for offset, length in recipe['chunks']:
            if type(offset) is not int or type(length) is not int or offset < -1 or not 0 < length <= budget:
                raise UpdateError('Некорректные размеры фрагментов обновления.')
            budget -= length
            if offset != -1:
                if source is None:
                    path = target
                    for part in relative.parts:
                        path = path / part
                        if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
                            raise UpdateError('Нельзя обновить файл по ссылке.')
                    if not path.is_file() or not path.resolve().is_relative_to(target):
                        raise UpdateError('Не найден файл установленной версии.')
                    source = path.open('rb')
                source.seek(offset)
            while length:
                if cancelled():
                    raise UpdateError('Обновление отменено.')
                block = (patch if offset == -1 else source).read(min(length, 1024*1024))
                if not block:
                    raise UpdateError('Не хватает данных для восстановления файла.')
                digest.update(block)
                output.write(block)
                length -= len(block)
        if patch.read(1) or digest.hexdigest() != recipe['sha256']:
            raise UpdateError('Файлы установленной версии изменились.')
        return budget
    finally:
        if source:
            source.close()


def stage_package(archive,target,version,cancelled=lambda:False, *, desktop=False):
    target=Path(target).resolve();version_tuple(version)
    if target==target.parent:raise UpdateError('Помести TwitchTune в отдельную папку перед обновлением.')
    units = DESKTOP_UNITS if desktop else UNITS
    for name in units:
        existing=target/name
        if existing.is_symlink() or getattr(existing,'is_junction',lambda:False)():
            raise UpdateError('В папке приложения есть ссылки на другие папки. Автоматическое обновление остановлено.')
    stage=Path(tempfile.mkdtemp(prefix='.TwitchTune-update-',dir=target.parent))
    try:
        with zipfile.ZipFile(archive) as zipped:
            members = zipped.infolist()
            if len(members)>15000 or sum(m.file_size for m in members)>MAX_EXTRACT:
                raise UpdateError('Сборка обновления слишком большая.')
            seen = set()
            budget = MAX_EXTRACT
            recipes = None
            metadata = 'TwitchTune/.delta.json'
            if metadata in zipped.namelist():
                if zipped.getinfo(metadata).file_size > 8*1024*1024 or zipped.namelist().count(metadata)!=1:
                    raise UpdateError('Некорректное описание компактного обновления.')
                info = json.loads(zipped.read(metadata))
                current = json.loads((target/'release-info.json').read_text(encoding='utf-8'))
                recipes = info.get('files')
                if (info.get('kind') != 'blocks-v1' or info.get('version') != version or
                    not isinstance(recipes,dict) or current.get('version') != info.get('base_version')):
                    raise UpdateError('Компактное обновление рассчитано на другую версию.')
            for member in members:
                path=PurePosixPath(member.filename)
                reserved={'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}
                if (path.is_absolute() or '..' in path.parts or '\\' in member.filename or
                    any(':' in part or part.rstrip(' .')!=part or part.split('.')[0].upper() in reserved for part in path.parts) or
                    stat.S_ISLNK(member.external_attr>>16)):
                    raise UpdateError('Небезопасный путь в архиве обновления.')
                if not path.parts or path.parts[0]!='TwitchTune':raise UpdateError('Неверная структура Windows-сборки.')
                if len(path.parts)==1:continue
                relative=PurePosixPath(*path.parts[1:])
                if member.filename==metadata:continue
                if relative.parts[0] not in units:raise UpdateError('В сборке обнаружены посторонние файлы.')
                if member.is_dir():continue
                if relative.name=='release-info.json' and member.file_size>65536:raise UpdateError('Некорректное описание сборки.')
                key=str(relative).casefold()
                if key in seen:raise UpdateError('В архиве повторяется имя файла.')
                seen.add(key)
                if cancelled():raise UpdateError('Обновление отменено.')
                destination=stage/relative;destination.parent.mkdir(parents=True,exist_ok=True)
                with zipped.open(member) as source,destination.open('wb') as output:
                    if recipes is None:
                        shutil.copyfileobj(source,output)
                    else:
                        recipe = recipes.pop(member.filename, None)
                        if not isinstance(recipe, dict):
                            raise UpdateError('Для файла нет описания изменений.')
                        budget = restore_file(target,relative,recipe,source,output,cancelled,budget)
                        if relative.name=='release-info.json' and output.tell()>65536:
                            raise UpdateError('Некорректное описание сборки.')
            if recipes:
                raise UpdateError('Неполный пакет обновления.')
        complete = all((stage/name).is_file() for name in DESKTOP_REQUIRED) if desktop else (stage/'_internal').is_dir()
        if not (stage/'TwitchTune.exe').is_file() or not complete:raise UpdateError('В обновлении нет готовой EXE-сборки.')
        with (stage/'TwitchTune.exe').open('rb') as executable:
            if executable.read(2)!=b'MZ':raise UpdateError('В обновлении нет Windows-приложения.')
        info=json.loads((stage/'release-info.json').read_text(encoding='utf-8'))
        if info.get('version')!=version or info.get('updater')!=(2 if desktop else 1):raise UpdateError('Версия внутри архива не совпала с описанием.')
        return stage
    except Exception:
        shutil.rmtree(stage,ignore_errors=True);raise


def launch_installer(stage,target,data,version,job, *, desktop=False):
    if sys.platform!='win32' or not getattr(sys,'frozen',False):raise UpdateError('Этот обновлятор устанавливает готовую Windows EXE-сборку.')
    target=Path(target).resolve();stage=Path(stage).resolve();data=Path(data).resolve();job=Path(job).resolve()
    if stage.parent!=target.parent or not stage.name.startswith('.TwitchTune-update-') or not (target/'TwitchTune.exe').is_file():
        raise UpdateError('Не удалось определить папку установленной программы.')
    script=job/'apply_binary_update.ps1'
    shutil.copy2(Path(__file__).resolve().parent/'apply_binary_update.ps1',script)
    command=['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(script),
             '-ParentProcessId',str(os.getppid() if desktop else os.getpid()),'-InstallDir',str(target),'-StageDir',str(stage),'-DataDir',str(data),'-Version',version,
             '-ReadyFile',str(job/'installer.ready')]
    with (job/'installer.log').open('wb') as log:
        env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')
        env.pop('TWITCHTUNE_DESKTOP_EXECUTABLE', None)
        process=subprocess.Popen(command,cwd=job,env=env,creationflags=0x08000000,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
    deadline=time.monotonic()+12
    while time.monotonic()<deadline:
        if (job/'installer.ready').is_file():return
        if process.poll() is not None:break
        time.sleep(.1)
    if process.poll() is None:process.terminate()
    raise UpdateError('Не удалось запустить установку. Программа не закрыта. Журнал: '+str(job/'installer.log'))


def write_health_marker(path,data,version):
    path=Path(path).resolve();updates=(Path(data)/'updates').resolve()
    if path.suffix!='.ready' or not path.is_relative_to(updates):return False
    path.parent.mkdir(parents=True,exist_ok=True);path.write_text(version,encoding='utf-8');return True
