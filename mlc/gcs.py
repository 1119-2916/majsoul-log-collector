"""GCS helpers for the mlc pipeline.

Layout (see docs/PLAN.md):
    gs://<bucket>/meta/{uuid}.json         listing-level metadata (one per game)
    gs://<bucket>/raw/{uuid}.bin           Epsilon-ready protobuf (Wrapper{ResGameRecord})
    gs://<bucket>/epsilon/{uuid}.json.gz   Epsilon result document (format 7, gzipped)
    gs://<bucket>/decisions/{uuid}.jsonl   lite tier: Epsilon per-decision raw dump
    gs://<bucket>/deep/{uuid}_{step}.json  deep tier: LLM Agent output

Bucket and project id come from config.load() (gcs_bucket / gcp_project),
or env overrides MLC_GCS_BUCKET / MLC_GCP_PROJECT.

Authentication uses Application Default Credentials: on muse, point
GOOGLE_APPLICATION_CREDENTIALS at the muse service account JSON key
(secrets/gcp-sa.json). The analyzer VM picks up the attached service
account automatically.
"""
import json
import os
from pathlib import Path
from typing import Iterator, Optional

from google.cloud import storage

from mlc import config as config_mod


_client: Optional[storage.Client] = None
_bucket: Optional[storage.Bucket] = None


def _settings():
    cfg = config_mod.load()
    project = os.environ.get("MLC_GCP_PROJECT") or cfg.get("gcp_project")
    bucket = os.environ.get("MLC_GCS_BUCKET") or cfg.get("gcs_bucket")
    if not bucket:
        raise RuntimeError(
            "GCS bucket name not configured (set gcs_bucket in config.json "
            "or MLC_GCS_BUCKET)")
    return project, bucket


def _get_client() -> storage.Client:
    global _client
    if _client is None:
        project, _ = _settings()
        _client = storage.Client(project=project)
    return _client


def bucket() -> storage.Bucket:
    global _bucket
    if _bucket is None:
        _, name = _settings()
        _bucket = _get_client().bucket(name)
    return _bucket


# ---------------------------------------------------------------- paths
def meta_path(uuid: str) -> str:
    return f"meta/{uuid}.json"


def raw_path(uuid: str) -> str:
    return f"raw/{uuid}.bin"


def epsilon_path(uuid: str) -> str:
    return f"epsilon/{uuid}.json.gz"


def decisions_path(uuid: str) -> str:
    return f"decisions/{uuid}.jsonl"


def deep_path(uuid: str, step_index: int) -> str:
    return f"deep/{uuid}_{step_index:04d}.json"


# ---------------------------------------------------------- existence
def exists(path: str) -> bool:
    return bucket().blob(path).exists()


# ----------------------------------------------------------- uploads
def upload_meta(uuid: str, record: dict) -> None:
    """Upload one game's listing-level metadata as gs://.../meta/{uuid}.json.

    The record is written with sort_keys=True so re-running against the
    same data is a no-op (matching object content leaves the bucket
    unchanged)."""
    blob = bucket().blob(meta_path(uuid))
    blob.upload_from_string(
        json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        content_type="application/json",
    )


def upload_raw_file(uuid: str, local_path: Path) -> None:
    """Upload a local .bin file as gs://.../raw/{uuid}.bin."""
    blob = bucket().blob(raw_path(uuid))
    blob.upload_from_filename(str(local_path),
                              content_type="application/octet-stream")


def upload_raw_bytes(uuid: str, data: bytes) -> None:
    """Upload raw bytes as gs://.../raw/{uuid}.bin (used by live fetch)."""
    blob = bucket().blob(raw_path(uuid))
    blob.upload_from_string(data, content_type="application/octet-stream")


def upload_bytes(path: str, data: bytes, content_type: str = "application/octet-stream",
                 content_encoding: Optional[str] = None) -> None:
    """Generic bytes upload at an arbitrary path inside the bucket."""
    blob = bucket().blob(path)
    if content_encoding:
        blob.content_encoding = content_encoding
    blob.upload_from_string(data, content_type=content_type)


# ---------------------------------------------------------- downloads
def download_bytes(path: str) -> bytes:
    """Download an object's full content as bytes."""
    return bucket().blob(path).download_as_bytes()


# ------------------------------------------------------------ listing
def list_prefix(prefix: str) -> Iterator[str]:
    """Yield blob names under a prefix (full name including the prefix)."""
    for blob in _get_client().list_blobs(bucket(), prefix=prefix):
        yield blob.name
