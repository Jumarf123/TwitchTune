"""One-time renderer fix for the missing v1.2 desktop update panel."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parents[1]
renderer = root/'web/dist'
archive = root/'release-desktop/TwitchTune-1.2-repair.zip'
archive.parent.mkdir(exist_ok=True)
with ZipFile(archive, 'w', ZIP_DEFLATED) as repair:
    for file in [renderer/'index.html', *sorted((renderer/'assets').glob('index-*'))]:
        repair.write(file, 'resources/dist/'+file.relative_to(renderer).as_posix())
print(archive, archive.stat().st_size)
