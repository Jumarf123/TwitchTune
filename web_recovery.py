"""Profile-local checkpoints for the web player and partial review forms."""
import json
from pathlib import Path
import sqlite3
import time

from ratings import BEAT_CRITERIA, CRITERIA


def review_draft(data):
    if not isinstance(data, dict):
        raise ValueError('Не удалось сохранить черновик оценки.')
    result = {'mode': 'beat' if data.get('mode') == 'beat' else 'track',
              'textEnabled': data.get('textEnabled') is not False,
              'comment': str(data.get('comment', ''))[:2000]}
    for mode, criteria in (('track', CRITERIA), ('beat', BEAT_CRITERIA)):
        scores = data.get(mode)
        scores = scores if isinstance(scores, dict) else {}
        result[mode] = {key: scores[key] for key, _ in criteria
                        if type(scores.get(key)) is int and 1 <= scores[key] <= 6}
    return result


class RecoveryJournal:
    def __init__(self, path):
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(target)
        self.db.execute('''CREATE TABLE IF NOT EXISTS checkpoints (
                           key TEXT PRIMARY KEY, payload TEXT NOT NULL, updated INTEGER NOT NULL)''')
        self.db.commit()

    def write(self, key, value):
        with self.db:
            if value is None:
                self.db.execute('DELETE FROM checkpoints WHERE key=?', (key,))
            else:
                self.db.execute('''INSERT INTO checkpoints VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET payload=excluded.payload, updated=excluded.updated
                    WHERE payload!=excluded.payload''', (key, json.dumps(value, ensure_ascii=False), time.time_ns()))

    def playback(self):
        row = self.db.execute("SELECT payload FROM checkpoints WHERE key='playback'").fetchone()
        if row:
            return json.loads(row[0])
        return None

    def drafts(self):
        rows = self.db.execute("""SELECT key, payload FROM checkpoints WHERE key LIKE 'draft/%'
                                  ORDER BY updated DESC""")
        return {key[6:]: json.loads(payload) for key, payload in rows}

    def clear(self):
        with self.db:
            self.db.execute('DELETE FROM checkpoints')
