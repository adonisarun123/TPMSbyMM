"""Job queue and file storage, each with an AWS implementation and an in-memory one for tests."""

import json
import threading
import uuid
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

import boto3

from mmpms.config import get_settings


def _local_credentials(endpoint_url: str | None) -> dict[str, str]:
    """Local stand-ins (ElasticMQ, S3Mock) accept any credentials; real AWS uses the task role."""
    return {"aws_access_key_id": "local", "aws_secret_access_key": "local"} if endpoint_url else {}


@dataclass
class QueueMessage:
    receipt: str
    body: dict[str, Any]


class JobQueue(Protocol):
    def send(self, body: dict[str, Any]) -> None: ...
    def receive(self, max_messages: int = 10, wait_seconds: int = 20) -> list[QueueMessage]: ...
    def delete(self, message: QueueMessage) -> None: ...


class InMemoryQueue:
    def __init__(self) -> None:
        self._items: deque[dict[str, Any]] = deque()
        self._lock = threading.Lock()

    def send(self, body: dict[str, Any]) -> None:
        with self._lock:
            self._items.append(json.loads(json.dumps(body)))

    def receive(self, max_messages: int = 10, wait_seconds: int = 0) -> list[QueueMessage]:
        with self._lock:
            out = []
            while self._items and len(out) < max_messages:
                out.append(QueueMessage(str(uuid.uuid4()), self._items.popleft()))
            return out

    def delete(self, message: QueueMessage) -> None:
        return None

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def __len__(self) -> int:
        return len(self._items)


class SqsQueue:
    def __init__(self, url: str) -> None:
        s = get_settings()
        self._url = url
        self._client = boto3.client("sqs", region_name=s.aws_region, endpoint_url=s.aws_endpoint_url_sqs,
                                    **_local_credentials(s.aws_endpoint_url_sqs))

    def send(self, body: dict[str, Any]) -> None:
        self._client.send_message(QueueUrl=self._url, MessageBody=json.dumps(body))

    def receive(self, max_messages: int = 10, wait_seconds: int = 20) -> list[QueueMessage]:
        response = self._client.receive_message(
            QueueUrl=self._url, MaxNumberOfMessages=max_messages, WaitTimeSeconds=wait_seconds
        )
        return [QueueMessage(m["ReceiptHandle"], json.loads(m["Body"])) for m in response.get("Messages", [])]

    def delete(self, message: QueueMessage) -> None:
        self._client.delete_message(QueueUrl=self._url, ReceiptHandle=message.receipt)


@lru_cache
def get_queue() -> JobQueue:
    s = get_settings()
    if s.queue_backend == "memory":
        return InMemoryQueue()
    return SqsQueue(s.jobs_queue_url)


class BlobStore(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> str | None: ...
    def get(self, key: str, version_id: str | None = None) -> bytes: ...
    def presigned_get(self, key: str, seconds: int) -> str: ...


class InMemoryBlobStore:
    def __init__(self) -> None:
        self.objects: dict[str, list[bytes]] = {}

    def put(self, key: str, data: bytes, content_type: str) -> str | None:
        versions = self.objects.setdefault(key, [])
        versions.append(data)
        return str(len(versions))

    def get(self, key: str, version_id: str | None = None) -> bytes:
        versions = self.objects[key]
        return versions[int(version_id) - 1] if version_id else versions[-1]

    def presigned_get(self, key: str, seconds: int) -> str:
        if key not in self.objects:
            raise KeyError(key)
        return f"memory://{key}?expires_in={seconds}"


class S3BlobStore:
    def __init__(self, bucket: str) -> None:
        s = get_settings()
        self._bucket = bucket
        self._client = boto3.client("s3", region_name=s.aws_region, endpoint_url=s.aws_endpoint_url_s3,
                                    **_local_credentials(s.aws_endpoint_url_s3))

    def put(self, key: str, data: bytes, content_type: str) -> str | None:
        # Retention comes from the bucket's default Object Lock rule, set in Terraform.
        response = self._client.put_object(
            Bucket=self._bucket, Key=key, Body=data, ContentType=content_type, ChecksumAlgorithm="SHA256"
        )
        return response.get("VersionId")

    def get(self, key: str, version_id: str | None = None) -> bytes:
        kwargs: dict[str, Any] = {"Bucket": self._bucket, "Key": key}
        if version_id:
            kwargs["VersionId"] = version_id
        return self._client.get_object(**kwargs)["Body"].read()

    def presigned_get(self, key: str, seconds: int) -> str:
        # Signed with the api's role, which alone can decrypt recordings. Played inline, never cached.
        return self._client.generate_presigned_url("get_object", ExpiresIn=seconds, Params={
            "Bucket": self._bucket, "Key": key,
            "ResponseContentDisposition": "inline", "ResponseCacheControl": "no-store",
        })


@lru_cache
def get_recording_store() -> BlobStore:
    s = get_settings()
    if s.queue_backend == "memory":
        return InMemoryBlobStore()
    return S3BlobStore(s.recordings_bucket)


@lru_cache
def get_audit_store() -> BlobStore:
    s = get_settings()
    if s.queue_backend == "memory":
        return InMemoryBlobStore()
    return S3BlobStore(s.audit_bucket)
