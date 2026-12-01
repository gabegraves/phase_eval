"""Short-lived, signed data permission. The producer still needs its separate launch grant."""
from __future__ import annotations

import stat
import subprocess
from datetime import datetime, timedelta
from typing import Literal

from pydantic import AwareDatetime, Field

from .model import Digest, Record, canonical_bytes

NAMESPACE = 'phaseeval-training-approval'


class ReceiptRequest(Record):
    decision_sha256: Digest


class ReceiptPayload(Record):
    schema_version: Literal['phaseeval.training-approval-receipt.v1'] = 'phaseeval.training-approval-receipt.v1'
    issued_at_utc: AwareDatetime
    expires_at_utc: AwareDatetime
    decision: dict


class SignedReceipt(Record):
    payload: ReceiptPayload
    signature: str = Field(max_length=4096)


def sign(store, decision: dict, now: datetime) -> SignedReceipt:
    key = store.root / 'private' / 'training-approval-key'
    if not key.exists():
        raise FileNotFoundError('The operator has not configured a training-approval signing key')
    info = key.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or not key.resolve().is_relative_to(store.root.resolve()):
        raise ValueError('The training-approval signing key must be a private regular file in this store')
    payload = ReceiptPayload(issued_at_utc=now, expires_at_utc=now + timedelta(minutes=5), decision=decision)
    # ponytail: offline receipts have a five-minute validity window. Immediate revocation on
    # an offline rig needs an authenticated online check; never extend this window silently.
    try:
        result = subprocess.run(['ssh-keygen', '-Y', 'sign', '-f', str(key), '-n', NAMESPACE],
            input=canonical_bytes(payload), capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError('The OpenSSH signing service is unavailable') from exc
    if result.returncode:
        raise ValueError('OpenSSH could not sign the training approval')
    return SignedReceipt(payload=payload, signature=result.stdout.decode('ascii'))
