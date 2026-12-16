import pytest
from investigator.ingest import upload as up


def test_safe_name_strips_paths_and_odd_characters():
    assert up._safe_name("../../etc/My Report (final).PDF") == "My-Report-final.pdf"
    assert "/" not in up._safe_name("a/b\\c.pdf") and ".." not in up._safe_name("..\\..\\x.pdf")


@pytest.mark.parametrize("data,name", [(b"hello", "x.pdf"), (b"%PDF-1.4", "x.exe"), (b"plain text", "x.html"), (b"MZ\x90", "x.pdf")])
def test_content_and_type_are_checked(data, name):
    with pytest.raises(up.UploadError):
        up.sniff(data, name)


def test_valid_inputs_accepted_and_limits_enforced():
    assert up.sniff(b"%PDF-1.7 rest", "a.pdf") == "pdf" and up.sniff(b"<html><body>x</body></html>", "a.HTM") == "html"
    with pytest.raises(up.UploadError):
        up.add_document(b"%PDF" + b"0" * (up.MAX_BYTES + 1), "big.pdf", "ford", "other", run_import=False)
    with pytest.raises(up.UploadError):
        up.add_document(b"%PDF-1.4", "a.pdf", "tesla", "other", run_import=False)
    with pytest.raises(up.UploadError):
        up.add_document(b"%PDF-1.4", "a.pdf", "ford", "other", "last year", run_import=False)
    with pytest.raises(up.UploadError):
        up.add_document(b"%PDF-1.4", "a.pdf", "ford", "other", None, "2999-01-01", run_import=False)
