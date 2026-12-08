from pathlib import Path


def test_session_names_wrap_instead_of_truncating():
    page = (
        Path(__file__).resolve().parent.parent
        / "webui-src/src/pages/chat/index.tsx"
    ).read_text(encoding="utf-8")
    assert page.count("whitespace-normal! break-words") == 2
    assert page.count("h-auto! min-h-8 items-start") == 2
    assert '<span className="truncate">' not in page
