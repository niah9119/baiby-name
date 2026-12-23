"""Tests for the Sweden (SCB) PxWeb fetch. SCB is replaced by a fake that answers for the
names it is asked for; no network."""

import json
from unittest import mock

import pytest
from requests.exceptions import RequestException

from pipeline import fetch_scb
from pipeline.fetch_scb import chunk_path, download_scb_dataset, load_dataset, metadata_path
from tests.scb_fixtures import scb_metadata, scb_payload


class FakeScb:
    def __init__(self, names):
        self.names = names
        self.asked = []      # the names of every POST
        self.pauses = []
        self.answer = scb_payload
        self.status = 200

    def _response(self, body):
        return mock.Mock(status_code=self.status, json=lambda: body)

    def get(self, url, **kwargs):
        assert url == fetch_scb.SCB_TABLE_URL
        return self._response(scb_metadata(self.names))

    def post(self, url, json, **kwargs):
        assert url == fetch_scb.SCB_TABLE_URL
        selection = {q["code"]: q["selection"] for q in json["query"]}
        assert all(s["filter"] == "item" for s in selection.values())
        assert selection["Kon"]["values"] == ["1", "2"]
        assert selection["ContentsCode"]["values"] == ["000004F5"]
        assert selection["Tid"]["values"] == ["1998", "2022"]
        assert json["response"] == {"format": "json-stat2"}
        names = selection["Tilltalsnamn"]["values"]
        self.asked.append(names)
        return self._response(self.answer(names))

    def download(self, directory, **kwargs):
        self.asked.clear()
        download_scb_dataset(directory, sleep=self.pauses.append, **kwargs)


@pytest.fixture
def scb(monkeypatch):
    fake = FakeScb([f"Name{i:05d}" for i in range(2500)])
    monkeypatch.setattr(fetch_scb.requests, "Session", lambda: fake)
    return fake


def test_2500_names_are_fetched_in_three_requests(scb, tmp_path):
    scb.download(tmp_path)

    assert [len(names) for names in scb.asked] == [1000, 1000, 500]
    assert sum(scb.asked, []) == scb.names
    assert len(scb.pauses) == 3 and min(scb.pauses) >= 1
    assert len(load_dataset(tmp_path)) == 3


def test_a_complete_cache_is_reused(scb, tmp_path):
    scb.download(tmp_path)
    scb.download(tmp_path)
    assert scb.asked == []


def test_force_downloads_everything_again(scb, tmp_path):
    scb.download(tmp_path)
    scb.download(tmp_path, force=True)
    assert len(scb.asked) == 3


@pytest.mark.parametrize("content", [None, "", '{"id": ["Till', "{}", json.dumps(scb_payload(["Other"]))],
                         ids=["missing", "empty", "truncated", "no data", "other names"])
def test_a_bad_chunk_is_refused_and_downloaded_again(scb, tmp_path, content):
    scb.download(tmp_path)
    if content is None:
        chunk_path(1, tmp_path).unlink()
    else:
        chunk_path(1, tmp_path).write_text(content)

    with pytest.raises(ValueError, match=r"chunks \[1\]"):
        load_dataset(tmp_path)
    scb.download(tmp_path)

    assert scb.asked == [scb.names[1000:2000]]
    assert len(load_dataset(tmp_path)) == 3


def test_a_truncated_metadata_file_is_downloaded_again(scb, tmp_path):
    scb.download(tmp_path)
    metadata_path(tmp_path).write_text('{"variables": [')
    scb.download(tmp_path)
    assert len(load_dataset(tmp_path)) == 3


def test_a_chunk_left_over_from_a_longer_name_list_is_ignored(scb, tmp_path):
    scb.download(tmp_path)
    scb.names = scb.names[:2000]
    scb.download(tmp_path, force=True)
    assert chunk_path(2, tmp_path).exists()
    assert len(load_dataset(tmp_path)) == 2


def test_nothing_downloaded_yet(tmp_path):
    with pytest.raises(ValueError, match="fetch_scb"):
        load_dataset(tmp_path)


def test_an_answer_for_other_names_is_not_cached(scb, tmp_path):
    scb.answer = lambda names: scb_payload(names[:-1])
    with pytest.raises(RequestException, match="names requested"):
        scb.download(tmp_path)
    assert not chunk_path(0, tmp_path).exists()


def test_a_400_explains_the_cause(scb, tmp_path):
    scb.download(tmp_path)
    chunk_path(0, tmp_path).unlink()
    scb.status = 400
    with pytest.raises(RequestException, match="unknown name"):
        scb.download(tmp_path)


def test_another_table_is_rejected(scb, tmp_path, monkeypatch):
    monkeypatch.setattr(scb, "names", [])
    with pytest.raises(ValueError, match="Tilltalsnamn"):
        scb.download(tmp_path)
    assert not metadata_path(tmp_path).exists()


def test_an_unreachable_ipv6_address_does_not_stall_the_fetch():
    connect, _read = fetch_scb.TIMEOUT
    assert connect <= 10
