"""Tests for v1.7.1 P2 updater local SHA-256 artifact cache reuse."""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest

import hex_helper.cloud.updater as updater_mod
from hex_helper.cloud.updater import UpdateInfo, download_and_verify_update


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_info(
    *,
    download_url: str,
    payload: bytes,
    file_size: int | None = None,
    latest_version: str = "1.7.1",
) -> UpdateInfo:
    return UpdateInfo(
        current_version="1.7.0",
        latest_version=latest_version,
        update_available=True,
        force_update=False,
        min_supported_version="1.5.8",
        download_url=download_url,
        sha256=_sha256(payload),
        file_size=len(payload) if file_size is None else file_size,
        changelog="v1.7.1 cache test",
    )


def test_updater_reuses_valid_cached_artifact_with_zero_http_requests(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = b"PK\x03\x04valid-cos-patch-payload" * 128
    url = "https://cdn.example.com/releases/1.7.1/HexHelper_v1.7.1_win64_patch.zip"
    info = _make_info(download_url=url, payload=payload)

    cached_file = tmp_path / "HexHelper_v1.7.1_win64_patch.zip"
    cached_file.write_bytes(payload)

    def _forbid_http(*_a, **_kw):
        raise AssertionError("HTTP client must not be opened on valid SHA-256 cache hit")

    monkeypatch.setattr(updater_mod, "_new_zero_proxy_client", _forbid_http)

    progress_events: list[tuple[int, int]] = []
    result = download_and_verify_update(
        info,
        tmp_path,
        progress_cb=lambda cur, tot: progress_events.append((cur, tot)),
    )

    assert result == cached_file.resolve()
    assert progress_events == [(len(payload), len(payload))]


def test_updater_redownloads_when_cached_sha256_is_corrupted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    valid_payload = b"PK\x03\x04clean-payload-bytes"
    corrupt_payload = b"PK\x03\x04dirty-payload-bytes"
    assert len(valid_payload) == len(corrupt_payload)

    url = "https://cdn.example.com/releases/1.7.1/HexHelper_v1.7.1_win64_patch.zip"
    info = _make_info(download_url=url, payload=valid_payload)

    cached_file = tmp_path / "HexHelper_v1.7.1_win64_patch.zip"
    cached_file.write_bytes(corrupt_payload)

    calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert str(request.url) == url
        return httpx.Response(
            200,
            content=valid_payload,
            headers={"Content-Length": str(len(valid_payload))},
        )

    transport = httpx.MockTransport(_handler)
    monkeypatch.setattr(
        updater_mod,
        "_new_zero_proxy_client",
        lambda timeout_s, **_kw: httpx.Client(transport=transport, timeout=timeout_s),
    )

    result = download_and_verify_update(info, tmp_path)
    assert calls == 1
    assert result == cached_file.resolve()
    assert cached_file.read_bytes() == valid_payload


def test_updater_redownloads_when_cached_size_mismatches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    valid_payload = b"PK\x03\x04full-valid-update-zip-content"
    url = "https://cdn.example.com/releases/1.7.1/HexHelper_v1.7.1_win64_portable.zip"
    info = _make_info(download_url=url, payload=valid_payload)

    cached_file = tmp_path / "HexHelper_v1.7.1_win64_portable.zip"
    cached_file.write_bytes(b"PK\x03\x04truncated")

    calls = 0

    def _handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            content=valid_payload,
            headers={"Content-Length": str(len(valid_payload))},
        )

    transport = httpx.MockTransport(_handler)
    monkeypatch.setattr(
        updater_mod,
        "_new_zero_proxy_client",
        lambda timeout_s, **_kw: httpx.Client(transport=transport, timeout=timeout_s),
    )

    result = download_and_verify_update(info, tmp_path)
    assert calls == 1
    assert result == cached_file.resolve()
    assert cached_file.read_bytes() == valid_payload


def test_updater_extensionless_endpoint_gracefully_misses_cache_and_downloads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    valid_payload = b"PK\x03\x04server-streamed-archive"
    base_url = "https://api.example.com"
    info = _make_info(
        download_url="/v1/updates/download/1.7.1",
        payload=valid_payload,
    )

    # Even if final Content-Disposition filename already exists in dest_dir, extensionless URL
    # falls back to HexHelper_v1.7.1_update.zip pre_name, misses cache gracefully, and downloads.
    existing_disp_file = tmp_path / "HexHelper_v1.7.1_win64_portable.zip"
    existing_disp_file.write_bytes(valid_payload)

    calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert str(request.url) == "https://api.example.com/v1/updates/download/1.7.1"
        return httpx.Response(
            200,
            content=valid_payload,
            headers={
                "Content-Length": str(len(valid_payload)),
                "Content-Disposition": 'attachment; filename="HexHelper_v1.7.1_win64_portable.zip"',
            },
        )

    transport = httpx.MockTransport(_handler)
    monkeypatch.setattr(
        updater_mod,
        "_new_zero_proxy_client",
        lambda timeout_s, **_kw: httpx.Client(transport=transport, timeout=timeout_s),
    )

    result = download_and_verify_update(info, tmp_path, base_url=base_url)
    assert calls == 1
    assert result == existing_disp_file.resolve()
    assert result.read_bytes() == valid_payload
