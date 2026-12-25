"""The page for checking a review sample, over real HTTP."""

import json
import threading

import pytest
import requests

from pipeline.review_sample_page import make_server


@pytest.fixture
def page(tmp_path):
    """A running page: its address and the sample file behind it."""
    path = tmp_path / "sample.json"
    entries = [
        {"name": n, "text": f"{n} är", "source_url": "https://x", "sources": [], "verdict": None, "note": None}
        for n in ("Elsa", "Björn")
    ]
    path.write_text(json.dumps(entries), encoding="utf-8")
    server = make_server(path, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", path
    server.shutdown()
    server.server_close()


def answer(url, name, verdict, note=None, **kwargs):
    return requests.post(f"{url}/answer", json={"name": name, "verdict": verdict, "note": note}, **kwargs)


def test_an_answer_changes_only_that_names_verdict_and_note(page):
    url, path = page
    before = requests.get(f"{url}/sample").json()

    assert answer(url, "Björn", "wrong", ' Not "Latin" ').ok

    assert json.loads(path.read_text("utf-8")) == [
        before[0],
        {**before[1], "verdict": "wrong", "note": 'Not "Latin"'},
    ]
    assert answer(url, "Björn", None).ok
    assert json.loads(path.read_text("utf-8")) == before


def test_edits_made_in_an_editor_meanwhile_are_kept(page):
    url, path = page
    edited = json.loads(path.read_text("utf-8"))
    edited[0]["verdict"] = "correct"
    path.write_text(json.dumps(edited), encoding="utf-8")

    answer(url, "Björn", "wrong")

    assert [r["verdict"] for r in json.loads(path.read_text("utf-8"))] == ["correct", "wrong"]


@pytest.mark.parametrize("name, verdict", [("Elsa", "maybe"), ("Nobody", "wrong")])
def test_a_bad_answer_is_refused_and_changes_nothing(page, name, verdict):
    url, path = page
    before = path.read_bytes()

    assert answer(url, name, verdict).status_code == 400
    assert path.read_bytes() == before


def test_the_page_works_through_a_forwarded_port(page):
    url, path = page
    headers = {"Host": "localhost:9000", "Origin": "http://localhost:9000"}

    assert answer(url, "Elsa", "correct", headers=headers).ok
    assert json.loads(path.read_text("utf-8"))[0]["verdict"] == "correct"


@pytest.mark.parametrize(
    "headers",
    [{"Origin": "https://evil.example"}, {"Origin": "http://localhost:9000"}, {"Host": "evil.example"}],
)
def test_other_websites_cannot_read_or_change_the_sample(page, headers):
    url, path = page
    before = path.read_bytes()

    assert answer(url, "Elsa", "correct", headers=headers).status_code == 403
    assert requests.get(f"{url}/sample", headers=headers).status_code == 403
    assert path.read_bytes() == before
