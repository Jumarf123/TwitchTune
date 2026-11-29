"""Stable identity for repeat requests that refer to the same recording."""
import hashlib
from pathlib import Path
import re
from urllib.parse import parse_qs, unquote, urlsplit

from core import parse_link
from source_metadata import yandex_reference
from vk_audio import vk_audio_id


def link_key(url, source):
    if not url:
        return None
    if source == 'Яндекс Музыка':
        try:
            return source, yandex_reference(url)[0]
        except ValueError:
            return None
    if source == 'VK':
        vk_id = vk_audio_id(url)
        if vk_id:
            return source, vk_id
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or '').lower().removeprefix('www.')
    except ValueError:
        return None
    path = parsed.path.rstrip('/')
    segments = path.strip('/').split('/')
    if source == 'YouTube':
        video = (segments[0] if host == 'youtu.be'
                 else parse_qs(parsed.query).get('v', [''])[0] if path == '/watch'
                 else segments[1] if len(segments) > 1 and segments[0] in ('shorts', 'embed', 'live') else '')
        return (source, video) if re.fullmatch(r'[\w-]{11}', video) else None
    if source == 'Spotify' and len(segments) >= 2 and segments[-2] == 'track':
        return source, segments[-1]
    if source == 'SoundCloud' and host in ('soundcloud.com', 'm.soundcloud.com') and len(segments) >= 2:
        return source, unquote('/'.join(segments[:2])).lower()
    if source == 'SoundCloud' and host in ('on.soundcloud.com', 'snd.sc'):
        return ('url', host, path, '') if path else None
    return ('url', host, path, parsed.query) if host and path else None


def recording_keys(row):
    keys = set()
    for field in ('audio_hash', 'recording_hash'):
        if value := row.get(field):
            keys.add((field, value))
    if key := link_key(row.get('url'), row.get('source')):
        keys.add(key)
    canonical = row.get('recording_url')
    if isinstance(canonical, str) and canonical:
        try:
            key = link_key(*parse_link(canonical))
        except ValueError:
            key = None
        if key:
            keys.add(key)
    return keys


def mp3_recording_hash(path):
    """Hash the MPEG payload so editing ID3 tags leaves the identity intact."""
    if not path or Path(path).suffix.lower() != '.mp3':
        return ''
    try:
        with Path(path).open('rb') as file:
            end = file.seek(0, 2)
            start = 0
            file.seek(0)
            header = file.read(10)
            if header[:3] == b'ID3':
                if len(header) < 10 or any(byte & 0x80 for byte in header[6:]):
                    return ''
                start = 10
                for i, byte in enumerate(header[6:], 1):
                    start += byte << (7 * (4 - i))
                if header[3] == 4 and header[5] & 0x10:
                    start += 10
            if end - start >= 128:
                file.seek(end - 128)
                if file.read(3) == b'TAG':
                    end -= 128
            if end <= start:
                return ''
            file.seek(start)
            digest = hashlib.sha256()
            remaining = end - start
            while remaining:
                chunk = file.read(min(remaining, 1024 * 1024))
                if not chunk:
                    return ''
                digest.update(chunk)
                remaining -= len(chunk)
            return digest.hexdigest()
    except (OSError, ValueError):
        return ''
