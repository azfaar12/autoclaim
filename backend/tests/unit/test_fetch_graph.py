"""The knowledge-graph downloader: resumes, stops when a site refuses, keeps files whole and never sends a vehicle's serial number."""
import json, zipfile

import httpx
import pytest

from investigator.ingest import fetch_graph as g


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(g.Store, "_wait", lambda self, url: None)
    monkeypatch.setattr(g.time, "sleep", lambda s: None)
    return g.Store(tmp_path)


def serve(store, handler):
    calls = []
    store.http = httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(r) or handler(r)))
    return calls


def test_a_file_already_there_is_not_downloaded_again(store, tmp_path):
    calls = serve(store, lambda r: httpx.Response(200, content=b"%PDF-1"))
    assert store.get("a/x.pdf", "https://h/x", g.is_pdf) == store.get("a/x.pdf", "https://h/x", g.is_pdf) == b"%PDF-1"
    store.save()
    assert len(calls) == 1 and g.Store(tmp_path).has("a/x.pdf")
    assert json.loads((tmp_path / "manifest.json").read_text())["a/x.pdf"]["bytes"] == 6


def test_a_site_that_refuses_is_left_alone(store):
    calls = serve(store, lambda r: httpx.Response(403))
    for i in range(8):
        assert store.get(f"{i}.json", f"https://h/{i}") is None
    assert len(calls) == 3 and len(store.failed) == 8


def test_an_error_page_is_not_kept_as_the_file(store):
    serve(store, lambda r: httpx.Response(200, content=b"<html>sorry"))
    assert store.get("x.pdf", "https://h/x", g.is_pdf) is None and not store.has("x.pdf") and not list(store.root.glob("*.pdf*"))


def test_a_file_over_the_limit_is_not_kept(store, monkeypatch):
    monkeypatch.setattr(g, "MAX_BYTES", 10)
    serve(store, lambda r: httpx.Response(200, content=b"x" * 50))
    assert store.get("big", "https://h/big") is None and "TooBig" in store.failed[0]["error"]


def test_only_one_vin_per_kind_of_vehicle_is_sent_and_without_its_serial_number(store):
    def row(make, vin):
        p = [""] * 21
        p[3], p[4], p[5], p[14] = make, "EXPLORER", "2021", vin
        return "\t".join(p)
    (store.root / "complaints").mkdir()
    with zipfile.ZipFile(store.root / "complaints/2020-2024.zip", "w") as z:
        z.writestr("c.txt", "\n".join([row("FORD", "1FM5K8GC8MGA12345"), row("FORD", "1FM5K8GC1MGB99999"), row("HONDA", "1HGCM82633A004352")]))
    store.files["complaints/2020-2024.zip"] = {}
    calls = serve(store, lambda r: httpx.Response(200, content=b"{}"))
    g.vin_decodes(store)
    assert len(calls) == 1
    body = calls[0].content.decode()
    assert "1FM5K8GC" in body and "12345" not in body and "99999" not in body and "1HGCM" not in body
