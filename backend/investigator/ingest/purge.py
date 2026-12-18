"""Complete deletion of a chat and everything uploaded into it, plus a sweeper that removes leftovers.

Deleting a chat removes, in this order:
  1. the original files of its attached documents (disk) and their manifest entries;
  2. cached agent findings that quote those files;
  3. the conversation row, which cascades to messages, runs, events, snapshots, the documents and everything extracted from them.

If a file cannot be deleted, nothing else is deleted and the caller gets an error, so a retry can finish the job.
The sweeper (`sweep_orphans`) is the backup: it removes files and manifest entries of chats that no longer exist.
"""
from __future__ import annotations
import json
import logging
import re
import threading
import time
import uuid
from pathlib import Path

from investigator.core.config import corpus_dir
from investigator.db import connection as db
from investigator.ingest import upload as up
from investigator.ingest.manifest import load_manifest

log = logging.getLogger(__name__)
CHAT_FILE = re.compile(r"^chat-[0-9a-f]{8}-", re.I)
GRACE_SECONDS = 3600                     # an unregistered chat file younger than this may be an upload that is still being registered


class PurgeError(RuntimeError):
    pass


def _inside(root: Path, p: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _write_manifest(root: Path, m: dict) -> None:
    tmp = root / "manifest.json.tmp"
    tmp.write_text(json.dumps(m, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(root / "manifest.json")


def _remove_files(names: set[str], conversation_ids: set[str]) -> list[str]:
    """Delete the files and their manifest entries. Raises PurgeError when a file is still there afterwards."""
    root = corpus_dir()
    removed: list[str] = []
    with up._lock:                                           # the same lock the upload path takes for manifest writes
        m = load_manifest(root)
        entries = [e for e in m["files"] if e["file"] in names or (e.get("upload") or {}).get("conversation_id") in conversation_ids]
        for n in {e["file"] for e in entries} | names:
            p = root / n
            if not _inside(root, p) or not CHAT_FILE.match(Path(n).name):
                raise PurgeError(f"refusing to delete a file that is not a chat document: {n}")      # a shared-corpus file must never be removed here
            try:
                p.unlink(missing_ok=True)
            except OSError as e:
                raise PurgeError(f"could not delete {n}: {e.__class__.__name__}") from e
            removed.append(n)
        if entries:
            drop = {e["file"] for e in entries}
            m["files"] = [e for e in m["files"] if e["file"] not in drop]
            _write_manifest(root, m)
    for n in removed:
        up.JOBS.pop(n, None)
    return removed


def purge_conversation(conversation_id: str, owner_id: str) -> dict:
    """Delete one of the owner's chats and all of its uploaded documents. Returns counts, or raises LookupError when the chat is not theirs."""
    cid = str(uuid.UUID(conversation_id))
    with db.connect() as c:
        if not c.execute("select 1 from conversations where id=%s and owner_id=%s", (cid, owner_id)).fetchone():
            raise LookupError("conversation not found")
        names = {r[0] for r in c.execute("select file from sources where scope_conversation_id=%s", (cid,)).fetchall()}
    removed = _remove_files(names, {cid})                    # 1. files first: a failure stops here and the chat stays
    with db.connect() as c:
        with c.transaction():
            for n in removed:                                # 2. cached findings can quote a private document: drop those
                c.execute("delete from agent_cache where findings::text like %s", (f"%{n}%",))
            c.execute("delete from agent_cache where findings::text like %s", (f"%chat-{cid[:8]}-%",))
            c.execute("delete from conversations where id=%s and owner_id=%s", (cid, owner_id))      # 3. cascades to everything else
    log.info("purged conversation %s: %d file(s)", cid[:8], len(removed))
    return {"files_removed": len(removed)}


def sweep_orphans(dry_run: bool = False) -> dict:
    """Remove chat files and manifest entries whose chat no longer exists. Safe to run at any time."""
    root = corpus_dir()
    with db.connect() as c:
        live = {str(r[0]) for r in c.execute("select id from conversations").fetchall()}
    found: list[str] = []
    with up._lock:
        m = load_manifest(root)
        registered = {e["file"] for e in m["files"]}
        orphan_entries = [e for e in m["files"] if (e.get("upload") or {}).get("conversation_id") and e["upload"]["conversation_id"] not in live]
        names = {e["file"] for e in orphan_entries}
        now = time.time()
        for p in root.glob("chat-*"):                        # files that never got a manifest entry (a crash between writing and registering)
            if p.is_file() and CHAT_FILE.match(p.name) and p.name not in registered and now - p.stat().st_mtime > GRACE_SECONDS:
                names.add(p.name)
    if dry_run:
        return {"orphans": sorted(names), "removed": 0}
    if names:
        found = _remove_files(names, {e["upload"]["conversation_id"] for e in orphan_entries})
    return {"orphans": sorted(names), "removed": len(found)}


_started = False


def start_sweeper(interval_hours: float = 6.0) -> None:
    """Run the sweeper once at startup and then on a timer, in a background thread. Failures are logged, never raised."""
    global _started
    if _started:
        return
    _started = True

    def loop():
        while True:
            try:
                res = sweep_orphans()
                if res["removed"]:
                    log.info("orphan sweep removed %d file(s)", res["removed"])
            except Exception:
                log.warning("orphan sweep failed", exc_info=True)
            time.sleep(interval_hours * 3600)

    threading.Thread(target=loop, name="orphan-sweeper", daemon=True).start()
