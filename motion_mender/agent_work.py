"""What an agent has done since it got a message: its steps in words and the pictures it made, for the chat to show live."""
from pathlib import Path
import shutil
import time

KINDS = {'.png', '.jpg', '.jpeg'}
LOOK = 1.               # seconds between looks in the work folder
SETTLED = .5            # a younger file may still be half written
KEPT = 4                # pictures that stay in the chat with the answer


class Work:
    def __init__(self, folder):
        self.folder, self.since, self.looked = Path(folder), time.time(), 0.
        self.steps, self.pictures = [], []      # both with the newest last
        self.elsewhere = set()                  # pictures the agent opened outside the work folder

    def step(self, words):
        words = ' '.join(words.partition('VIEWER:')[0].split())
        if words and words not in self.steps[-1:]:
            self.steps.append(words)

    def opened(self, path):
        self.elsewhere.add(Path(path))

    def look(self, settled=SETTLED):
        """Find new and redrawn pictures. Returns True when there are any."""
        now = time.time()
        if settled and now - self.looked < LOOK:
            return False
        self.looked, found = now, []
        for path in {*self.folder.rglob('*'), *self.elsewhere}:
            if path.suffix.lower() not in KINDS:
                continue
            try:
                made = path.stat().st_mtime
            except OSError:
                continue                        # deleted or moved meanwhile
            if self.since <= made <= now - settled:
                found.append((made, str(path)))
        before, self.pictures = self.pictures, [path for _, path in sorted(found)]
        return self.pictures != before

    def keep(self, folder):
        """Copy the last pictures, because the next fix may overwrite them. Returns the copies."""
        self.look(settled=0)
        kept = []
        for i, path in enumerate(self.pictures[-KEPT:]):
            place = Path(folder) / f'{int(self.since)}_{i}'
            place.mkdir(parents=True, exist_ok=True)
            kept.append(str(shutil.copy2(path, place)))
        return kept
