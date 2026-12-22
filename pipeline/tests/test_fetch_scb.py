"""Tests for the Sweden (SCB) PxWeb fetch.

The fetch is local-first: metadata and chunk responses already on disk are reused,
and the network is only touched for what is missing. These tests cover the cache
paths, the chunking (no network at all -- the HTTP calls are stubbed), and the
guards that turn an error response into a clear failure.
"""

import json
from unittest import mock

import pytest
from requests.exceptions import RequestException

from pipeline.fetch_scb import (
    BOY_CODE,
    CHUNK_SIZE,
    CONTENT_DIMENSION,
    COUNT_CODE,
    GIRL_CODE,
    NAME_DIMENSION,
    SCB_TABLE_URL,
    SEX_DIMENSION,
    YEAR_DIMENSION,
    build_query,
    chunk_names,
    chunk_path,
    download_metadata,
    download_scb_dataset,
    load_cached_chunks,
    load_name_codes,
    metadata_path,
)

YEARS = ["1998", "2022"]


def _metadata(names, years=YEARS):
    return {
        "variables": [
            {"code": NAME_DIMENSION, "values": names},
            {"code": SEX_DIMENSION, "values": [GIRL_CODE, BOY_CODE]},
            {"code": COUNT_CODE, "values": ["000004F5"]},
            {"code": YEAR_DIMENSION, "values": years},
        ]
    }


def _payload(names, years=YEARS):
    """A minimal json-stat2 body shaped like SCB's chunk response."""
    return {
        "id": [NAME_DIMENSION, SEX_DIMENSION, COUNT_CODE, YEAR_DIMENSION],
        "size": [len(names), 2, 1, len(years)],
        "value": [None] * (len(names) * 2 * len(years)),
        "dimension": {
            NAME_DIMENSION: {"category": {"index": {n: i for i, n in enumerate(names)}}},
            SEX_DIMENSION: {"category": {"index": {BOY_CODE: 0, GIRL_CODE: 1}}},
            COUNT_CODE: {"category": {"index": {"000004F5": 0}}},
            YEAR_DIMENSION: {"category": {"index": {y: i for i, y in enumerate(years)}}},
        },
    }


def _response(payload=None, content_type="application/json"):
    r = mock.Mock()
    r.status_code = 200
    r.headers = {"Content-Type": content_type}
    r.content = b"{}"
    r.json = mock.Mock(return_value=payload if payload is not None else {})
    r.raise_for_status = mock.Mock()
    return r


def _names(count):
    return [f"Name{i:05d}" for i in range(count)]


def _write_metadata(tmp_path, names, years=YEARS):
    metadata_path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    metadata_path(tmp_path).write_text(json.dumps(_metadata(names, years)))


class TestLocalCache:
    def test_name_codes_absent_without_metadata(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_name_codes(tmp_path)

    def test_name_codes_read_from_metadata(self, tmp_path):
        _write_metadata(tmp_path, ["Oskar", "Gustaf"])
        assert load_name_codes(tmp_path) == ["Oskar", "Gustaf"]

    def test_cached_chunks_in_order(self, tmp_path):
        directory = chunk_path(0, tmp_path).parent
        directory.mkdir(parents=True)
        (directory / "chunk-010.json").write_text("{}")
        (directory / "chunk-002.json").write_text("{}")
        (directory / "metadata.json").write_text("{}")
        assert [p.name for p in load_cached_chunks(tmp_path)] == [
            "chunk-002.json",
            "chunk-010.json",
        ]


class TestChunking:
    def test_2500_names_give_three_chunks_of_at_most_1000(self):
        chunks = chunk_names(_names(2500))
        assert len(chunks) == 3
        assert [len(c) for c in chunks] == [1000, 1000, 500]
        assert CHUNK_SIZE == 1000

    def test_chunk_bodies_have_at_most_1000_names(self):
        chunks = chunk_names(_names(2500))
        for chunk in chunks:
            query = build_query(chunk, YEARS)
            selections = {s["code"]: s["selection"]["values"] for s in query["query"]}
            assert len(selections[NAME_DIMENSION]) <= 1000
            assert selections[SEX_DIMENSION] == [BOY_CODE, GIRL_CODE]
            assert selections[CONTENT_DIMENSION] == [COUNT_CODE]
            assert selections[YEAR_DIMENSION] == YEARS
            assert query["response"] == {"format": "json-stat2"}

    def test_download_posts_one_request_per_chunk(self, tmp_path):
        names = _names(2500)
        _write_metadata(tmp_path, names)
        posts = []

        def fake_post(url, json=None, **kwargs):
            posts.append(json)
            return _response(_payload(names[: len(json["query"][0]["selection"]["values"])]))

        with mock.patch("pipeline.fetch_scb.requests.post", side_effect=fake_post) as post, \
             mock.patch("pipeline.fetch_scb.requests.get") as get:
            result = download_scb_dataset(output_dir=tmp_path, sleep=lambda s: None)

        assert get.call_count == 0  # metadata was already on disk
        assert post.call_count == 3
        assert post.call_args_list[0][0][0] == SCB_TABLE_URL
        assert [len(p["query"][0]["selection"]["values"]) for p in posts] == [1000, 1000, 500]
        assert [p.name for p in result] == [
            "chunk-000.json", "chunk-001.json", "chunk-002.json",
        ]
        assert all(len(p["query"][0]["selection"]["values"]) <= 1000 for p in posts)
        for p in result:
            assert p.exists()

    def test_cached_chunks_are_skipped(self, tmp_path):
        names = _names(1500)
        _write_metadata(tmp_path, names)
        # Chunk 0 is already on disk.
        chunk_path(0, tmp_path).write_text(json.dumps(_payload(names[:1000])))

        with mock.patch("pipeline.fetch_scb.requests.post", side_effect=fake_post_ok(names[1000:])) as post:
            result = download_scb_dataset(output_dir=tmp_path, sleep=lambda s: None)

        assert post.call_count == 1  # only chunk 1
        assert [p.name for p in result] == ["chunk-000.json", "chunk-001.json"]

    def test_calls_are_spaced(self, tmp_path):
        _write_metadata(tmp_path, _names(1500))
        slept = []
        with mock.patch("pipeline.fetch_scb.requests.post", side_effect=fake_post_ok(_names(1500))):
            download_scb_dataset(output_dir=tmp_path, sleep=slept.append)
        # One pause between the two chunk requests.
        assert len(slept) == 1 and slept[0] > 0


def fake_post_ok(names):
    def fake_post(url, json=None, **kwargs):
        return _response(_payload([n for n in names][: len(json["query"][0]["selection"]["values"])]))
    return fake_post


class TestDownloadGuards:
    def test_metadata_reused_without_network(self, tmp_path):
        existing = metadata_path(tmp_path)
        existing.parent.mkdir(parents=True)
        existing.write_text("cached")

        with mock.patch("pipeline.fetch_scb.requests.get") as get:
            result = download_metadata(output_dir=tmp_path)

        get.assert_not_called()
        assert result == existing
        assert existing.read_text() == "cached"

    def test_metadata_is_validated_and_saved(self, tmp_path):
        with mock.patch("pipeline.fetch_scb.requests.get", return_value=_response(_metadata(["Oskar"]))):
            download_metadata(output_dir=tmp_path)
        assert load_name_codes(tmp_path) == ["Oskar"]

    def test_wrong_table_is_rejected(self, tmp_path):
        with mock.patch(
            "pipeline.fetch_scb.requests.get",
            return_value=_response({"variables": [{"code": "Other", "values": ["x"]}]}),
        ):
            with pytest.raises(ValueError, match="Tilltalsnamn"):
                download_metadata(output_dir=tmp_path)
        assert not metadata_path(tmp_path).exists()

    def test_400_on_a_chunk_explains_the_cause(self, tmp_path):
        _write_metadata(tmp_path, ["Oskar"])
        bad = _response()
        bad.status_code = 400
        bad.text = "Bad Request"
        with mock.patch("pipeline.fetch_scb.requests.post", return_value=bad):
            with pytest.raises(RequestException, match="unknown name"):
                download_scb_dataset(output_dir=tmp_path, sleep=lambda s: None)

    def test_non_json_stat2_body_is_rejected(self, tmp_path):
        _write_metadata(tmp_path, ["Oskar"])
        with mock.patch("pipeline.fetch_scb.requests.post", return_value=_response({"foo": 1})):
            with pytest.raises(RequestException, match="json-stat2"):
                download_scb_dataset(output_dir=tmp_path, sleep=lambda s: None)
        assert not chunk_path(0, tmp_path).exists()