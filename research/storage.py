from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import sqlite3
import sys
import tempfile

@contextmanager
def atomic(path, newline=None):
    f = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False, newline=newline)
    try:
        with f:
            yield f
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def write_json(path, obj):
    with atomic(path) as f:
        json.dump(obj, f, indent=2, ensure_ascii=True, allow_nan=False)
        f.write("\n")


@contextmanager
def lock(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".writer.lock").open("a+b") as f:
        if not f.tell():
            f.write(b"0")
            f.flush()
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as ex:
            raise ValueError("Another writer holds this run directory.") from ex
        yield


def environment():
    root = Path(__file__).resolve().parents[1]
    files = sorted(root.glob("*.py")) + sorted((root / "research").glob("*.py"))
    return {"python": sys.version, "os": platform.platform(),
            "sources": {p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest() for p in files}}


class Journal:
    def __init__(self, folder, manifest=None):
        self.folder = folder
        path = folder / "trials.sqlite3"
        if manifest is None and not path.exists():
            raise ValueError("No saved experiment in this directory.")
        self.db = sqlite3.connect(path)
        try:
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("CREATE TABLE IF NOT EXISTS metadata (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS trials (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
            saved = self.db.execute("SELECT value FROM metadata WHERE id=1").fetchone()
            if saved:
                self.manifest = json.loads(saved[0])
                if manifest is not None and self.manifest != manifest:
                    keys = [k for k in self.manifest.keys() | manifest.keys() if self.manifest.get(k) != manifest.get(k)]
                    raise ValueError("Cannot resume. Changed " + ", ".join(sorted(keys)) + ". Choose a new --out directory.")
            elif manifest is not None:
                self.manifest = manifest
                with self.db:
                    self.db.execute("INSERT INTO metadata VALUES (1,?)", (json.dumps(manifest),))
            else:
                raise ValueError("No saved manifest.")
            if manifest is not None:
                write_json(folder / "manifest.json", self.manifest)
        except BaseException:
            self.db.close()
            raise

    def save(self, key, row):
        row["trial_id"] = key
        with self.db:
            self.db.execute("INSERT INTO trials VALUES (?,?)", (key, json.dumps(row, allow_nan=False)))

    def ids(self):
        return {r[0] for r in self.db.execute("SELECT id FROM trials")}

    def get(self, key):
        row = self.db.execute("SELECT data FROM trials WHERE id=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def rows(self):
        for (data,) in self.db.execute("SELECT data FROM trials ORDER BY rowid"):
            yield json.loads(data)

    def close(self):
        self.db.close()
