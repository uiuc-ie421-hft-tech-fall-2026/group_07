"""The hub agent's memory: short notes people tell it about servers (or the setup), kept across
conversations and restarts and shown to the model at the start of every run.

Notes live in /var/lib/kvm/agent/memory.json. The agent adds them with its remember tool when a person
tells it something worth keeping, and removes them with forget; people can also add and delete notes
on the Hub page.
"""

import json
import os
from pathlib import Path
import threading
import time
import uuid

MAX_NOTES = 200
MAX_NOTE = 500


class NoteError(Exception):
    pass


class Memory:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()

    def _load(self, writing=False):
        """The saved notes; none if the file cannot be read. A writer gets NoteError instead, so that it never
        replaces what it could not read."""
        try:
            data = json.loads(self.path.read_text())
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as error:
            if writing:
                raise NoteError(f"could not read {self.path}, so nothing was changed: {error}") from error
            return []
        return [note for note in data.get("notes", []) if isinstance(note, dict) and note.get("id")]

    def _save(self, notes):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump({"notes": notes}, handle, indent=1)
        os.replace(temp, self.path)

    def list(self, server=None):
        notes = self._load()
        if server:
            notes = [note for note in notes if note.get("server") in (server, "")]
        return notes

    def add(self, note, server="", by="agent"):
        note = " ".join(str(note or "").split())
        server = str(server or "").strip()
        if not note:
            raise NoteError("the note is empty")
        if len(note) > MAX_NOTE:
            raise NoteError(f"keep a note under {MAX_NOTE} characters")
        with self.lock:
            notes = self._load(writing=True)
            for existing in notes:
                if existing.get("server", "") == server and existing.get("note") == note:
                    return existing  # already remembered
            if len(notes) >= MAX_NOTES:
                raise NoteError(f"memory is full ({MAX_NOTES} notes); forget some first")
            entry = {"id": "m" + uuid.uuid4().hex[:6], "server": server, "note": note, "by": by,
                     "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
            notes.append(entry)
            self._save(notes)
            return entry

    def forget(self, note_id):
        with self.lock:
            notes = self._load(writing=True)
            kept = [note for note in notes if note.get("id") != note_id]
            if len(kept) == len(notes):
                raise NoteError(f"no note {note_id!r}")
            self._save(kept)
            return True

    def prompt(self):
        """The notes as a block for the system prompt ("" when there are none)."""
        notes = self._load()
        if not notes:
            return ""
        lines = [f"- [{note['id']}] " + (f"{note['server']}: " if note.get("server") else "") + note["note"]
                 + f" (from {note.get('by', '?')}, {note.get('time', '')[:10]})" for note in notes]
        return ("\n\nWhat people have told you to remember (your memory; ids in brackets for forget). Trust it "
                "over your assumptions, but if a reading contradicts a note, say so:\n" + "\n".join(lines))
