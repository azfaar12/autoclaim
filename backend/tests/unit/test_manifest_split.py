import json
from investigator.ingest import manifest as mf


def _e(name, conv=None):
    e = {"file": name, "url": None, "bytes": 1, "sha256": "x" * 64, "pages": 1}
    if conv:
        e["upload"] = {"conversation_id": conv}
    return e


def test_chat_documents_are_kept_out_of_the_tracked_manifest(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"verified_utc": "t", "files": [_e("shared.pdf")], "unretrieved": []}))
    m = mf.load_manifest(tmp_path)
    m["files"].append(_e("chat-aaaaaaaa-private.pdf", "aaaaaaaa-0000-0000-0000-000000000000"))
    mf.save_manifest(m, tmp_path)
    shared = json.loads((tmp_path / "manifest.json").read_text())
    assert [e["file"] for e in shared["files"]] == ["shared.pdf"] and shared["verified_utc"] == "t" and "unretrieved" in shared
    assert "private" not in (tmp_path / "manifest.json").read_text()
    assert [e["file"] for e in json.loads((tmp_path / mf.UPLOADS).read_text())["files"]] == ["chat-aaaaaaaa-private.pdf"]
    assert [e["file"] for e in mf.load_manifest(tmp_path)["files"]] == ["shared.pdf", "chat-aaaaaaaa-private.pdf"]       # both are visible to the importer


def test_an_old_manifest_with_chat_entries_is_split_on_the_next_save(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"files": [_e("shared.pdf"), _e("chat-bbbbbbbb-x.pdf", "bbbbbbbb-0000-0000-0000-000000000000")]}))
    mf.save_manifest(mf.load_manifest(tmp_path), tmp_path)
    assert "chat-bbbbbbbb" not in (tmp_path / "manifest.json").read_text() and "chat-bbbbbbbb" in (tmp_path / mf.UPLOADS).read_text()


def test_no_uploads_file_is_created_when_there_are_no_chat_documents(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"files": [_e("shared.pdf")]}))
    mf.save_manifest(mf.load_manifest(tmp_path), tmp_path)
    assert not (tmp_path / mf.UPLOADS).exists()


def test_import_status_is_only_visible_to_the_uploader():
    from investigator.ingest import upload as up
    up.OWNERS["chat-cccccccc-a.pdf"] = "user-1"; up.JOBS["chat-cccccccc-a.pdf"] = {"status": "failed", "file": "chat-cccccccc-a.pdf", "message": "secret detail"}
    try:
        assert up.job_status("chat-cccccccc-a.pdf", "user-1")["status"] == "failed"
        other = up.job_status("chat-cccccccc-a.pdf", "user-2")
        assert other["status"] == "unknown" and "secret" not in str(other)
        assert other["message"] == up.job_status("never-uploaded.pdf", "user-2")["message"]          # indistinguishable from a file that does not exist
    finally:
        up.OWNERS.pop("chat-cccccccc-a.pdf", None); up.JOBS.pop("chat-cccccccc-a.pdf", None)
