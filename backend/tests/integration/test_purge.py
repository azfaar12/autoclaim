"""Deleting a chat removes its uploaded files, manifest entries, cached findings and database rows; the sweeper cleans up what is left."""
import json, os, time, uuid
import pytest
from investigator.db import connection as db
from investigator.ingest import purge

pytestmark = pytest.mark.skipif(not db.database_url(), reason="DATABASE_URL not set")


def _entry(name, conv=None):
    e = {"file": name, "url": None, "bytes": 3, "sha256": "x" * 64, "pages": 1}
    if conv:
        e["upload"] = {"company": "ford", "doc_kind": "other", "conversation_id": conv}
    return e


@pytest.fixture()
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("CORPUS_DIR", str(tmp_path))
    with db.connect() as c:
        uid = str(c.execute("select id from auth.users limit 1").fetchone()[0])
        cid = str(c.execute("insert into conversations (owner_id,title,kind) values (%s,'purge-test','investigator') returning id", (uid,)).fetchone()[0])
        c.commit()
    name = f"chat-{cid[:8]}-report.pdf"
    (tmp_path / name).write_bytes(b"%PDF-1.4 private")
    (tmp_path / "shared-release.pdf").write_bytes(b"%PDF-1.4 shared")
    (tmp_path / "manifest.json").write_text(json.dumps({"files": [_entry("shared-release.pdf"), _entry(name, cid)]}), encoding="utf-8")
    with db.connect() as c:
        sid = c.execute("""insert into sources (file, company, source_type, doc_type, publication_provenance, scope_conversation_id)
                           values (%s,'ford','uploaded_filing','uploaded_filing','user_supplied',%s) returning id""", (name, cid)).fetchone()[0]
        c.execute("insert into source_versions (source_id, ref, content_hash, parser_version, bytes, pages, local_key) values (%s,%s,'x','t',1,1,'k')", (sid, f"{name}@abc123def456"))
        c.execute("insert into agent_cache (key, route, agent, corpus_version, findings) values ('purge-test-key','sql','filings','v', %s::jsonb)", (json.dumps({"registry": {f"ev:{name}@abc.pdf:b1": "private text"}}),))
        c.commit()
    yield {"uid": uid, "cid": cid, "name": name, "dir": tmp_path}
    with db.connect() as c:
        c.execute("delete from conversations where id=%s", (cid,)); c.execute("delete from agent_cache where key='purge-test-key'")
        c.execute("delete from sources where file=%s", (name,)); c.commit()


def _count(sql, *a):
    with db.connect() as c:
        return c.execute(sql, a).fetchone()[0]


def test_deleting_a_chat_removes_files_manifest_cache_and_rows(world):
    out = purge.purge_conversation(world["cid"], world["uid"])
    assert out["files_removed"] == 1
    assert not (world["dir"] / world["name"]).exists() and (world["dir"] / "shared-release.pdf").exists()
    assert [e["file"] for e in json.loads((world["dir"] / "manifest.json").read_text())["files"]] == ["shared-release.pdf"]
    assert _count("select count(*) from conversations where id=%s", world["cid"]) == 0
    assert _count("select count(*) from sources where file=%s", world["name"]) == 0
    assert _count("select count(*) from source_versions where ref like %s", world["name"] + "%") == 0
    assert _count("select count(*) from agent_cache where key='purge-test-key'") == 0


def test_someone_elses_chat_cannot_be_deleted(world):
    with pytest.raises(LookupError):
        purge.purge_conversation(world["cid"], str(uuid.uuid4()))
    assert (world["dir"] / world["name"]).exists() and _count("select count(*) from conversations where id=%s", world["cid"]) == 1


def test_a_file_that_cannot_be_deleted_keeps_the_chat_so_a_retry_can_finish(world, monkeypatch):
    from pathlib import Path
    real = Path.unlink
    monkeypatch.setattr(Path, "unlink", lambda self, missing_ok=False: (_ for _ in ()).throw(PermissionError("locked")) if self.name.startswith("chat-") else real(self, missing_ok=missing_ok))
    with pytest.raises(purge.PurgeError):
        purge.purge_conversation(world["cid"], world["uid"])
    assert _count("select count(*) from conversations where id=%s", world["cid"]) == 1
    monkeypatch.setattr(Path, "unlink", real)
    assert purge.purge_conversation(world["cid"], world["uid"])["files_removed"] == 1        # the retry completes


def test_only_chat_files_can_be_removed(world):
    with pytest.raises(purge.PurgeError):
        purge._remove_files({"shared-release.pdf"}, set())
    with pytest.raises(purge.PurgeError):
        purge._remove_files({"../outside.pdf"}, set())
    assert (world["dir"] / "shared-release.pdf").exists()


def test_sweeper_removes_files_of_chats_that_no_longer_exist(world):
    gone = str(uuid.uuid4())
    orphan, stray_old, stray_new = f"chat-{gone[:8]}-old.pdf", "chat-deadbeef-stray.pdf", "chat-cafebabe-new.pdf"
    d = world["dir"]
    for n in (orphan, stray_old, stray_new):
        (d / n).write_bytes(b"x")
    old = time.time() - 2 * 3600
    os.utime(d / stray_old, (old, old)); os.utime(d / orphan, (old, old))
    m = json.loads((d / "manifest.json").read_text()); m["files"].append(_entry(orphan, gone)); (d / "manifest.json").write_text(json.dumps(m))
    assert set(purge.sweep_orphans(dry_run=True)["orphans"]) == {orphan, stray_old}
    res = purge.sweep_orphans()
    assert res["removed"] == 2 and not (d / orphan).exists() and not (d / stray_old).exists()
    assert (d / stray_new).exists()                                                    # too new: it may be an upload still being registered
    assert (d / world["name"]).exists() and (d / "shared-release.pdf").exists()        # the live chat's file and the shared file are untouched
    assert orphan not in [e["file"] for e in json.loads((d / "manifest.json").read_text())["files"]]


def test_cache_is_bypassed_only_for_chats_with_private_documents(world):
    from investigator.graph.runner import Runner
    with db.connect() as c:
        assert Runner(lambda: db.connect(), lambda e, d: None, conversation_id=world["cid"])._has_private_documents(c)
        assert not Runner(lambda: db.connect(), lambda e, d: None, conversation_id=str(uuid.uuid4()))._has_private_documents(c)
        assert not Runner(lambda: db.connect(), lambda e, d: None)._has_private_documents(c)


def test_delete_endpoint_checks_the_caller_and_deletes(world):
    from fastapi.testclient import TestClient
    from investigator.api.deps import current_user
    from investigator.main import create_app
    app = create_app()
    app.dependency_overrides[current_user] = lambda: {"sub": str(uuid.uuid4())}
    assert TestClient(app).delete(f"/v1/conversations/{world['cid']}").status_code == 404           # not the owner
    assert TestClient(app).delete("/v1/conversations/not-a-uuid").status_code == 404
    app.dependency_overrides[current_user] = lambda: {"sub": world["uid"]}
    r = TestClient(app).delete(f"/v1/conversations/{world['cid']}")
    assert r.status_code == 200 and r.json()["files_removed"] == 1 and not (world["dir"] / world["name"]).exists()


def test_sweeper_never_deletes_the_upload_of_a_chat_created_while_it_runs(world, monkeypatch):
    """The manifest is read first and the chats afterwards, so a chat that already has an upload in the manifest is already in the database."""
    d, uid = world["dir"], world["uid"]
    real = purge.load_manifest
    made = {}

    def read_then_create_chat(root=None):
        m = real(root)
        with db.connect() as c:                                          # a user opens a chat and attaches a file right after the manifest was read
            cid = str(c.execute("insert into conversations (owner_id,title,kind) values (%s,'purge-race','investigator') returning id", (uid,)).fetchone()[0])
            c.commit()
        made["cid"] = cid
        name = f"chat-{cid[:8]}-fresh.pdf"
        (d / name).write_bytes(b"%PDF-1.4 x"); old = time.time() - 7200; os.utime(d / name, (old, old))
        mm = json.loads((d / "manifest.json").read_text()); mm["files"].append(_entry(name, cid)); (d / "manifest.json").write_text(json.dumps(mm))
        made["name"] = name
        return m
    monkeypatch.setattr(purge, "load_manifest", read_then_create_chat)
    try:
        purge.sweep_orphans()
        assert (d / made["name"]).exists()
    finally:
        monkeypatch.setattr(purge, "load_manifest", real)
        with db.connect() as c:
            c.execute("delete from conversations where id=%s", (made["cid"],)); c.commit()


def test_sweeper_keeps_young_files_even_when_their_chat_is_missing(world):
    gone = str(uuid.uuid4()); name = f"chat-{gone[:8]}-young.pdf"
    (world["dir"] / name).write_bytes(b"x")
    m = json.loads((world["dir"] / "manifest.json").read_text()); m["files"].append(_entry(name, gone)); (world["dir"] / "manifest.json").write_text(json.dumps(m))
    assert purge.sweep_orphans()["removed"] == 0 and (world["dir"] / name).exists()
