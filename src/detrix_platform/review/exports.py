"""Private rater pseudonyms and identity substitution for permissioned exports."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any


class RaterPseudonyms:
    """R33: rater ids are pseudonymous in every export file. The salt and the identity map live
    only under the private store root (0700 directory, 0600 files), never in a dataset dir."""

    def __init__(self, private_dir: Path) -> None:
        self.dir = private_dir
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.dir, 0o700)
        salt = self.dir / "rater-pseudonym-salt"
        if not salt.exists():
            fd = os.open(salt, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as handle:
                handle.write(secrets.token_hex(32))
        self._salt = salt.read_text().strip().encode()
        self.identities: dict[str, str] = {}

    def __call__(self, principal_id: str) -> str:
        name = "r-" + hmac.new(self._salt, principal_id.encode(), hashlib.sha256).hexdigest()[:12]
        self.identities[name] = principal_id
        return name

    def write_map(self) -> Path:
        path = self.dir / "rater-identity-map.json"
        data = json.dumps(dict(sorted(self.identities.items())), indent=2) + "\n"
        tmp = self.dir / f".rater-identity-map.{secrets.token_hex(4)}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(data)
        os.replace(tmp, path)
        return path


def swap_ids(value: Any, ids: frozenset[str], pseudonym: Callable[[str], str]) -> Any:
    if isinstance(value, dict):
        return {
            key: pseudonym(item) if key == "principal_id" and item in ids else swap_ids(item, ids, pseudonym)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [swap_ids(item, ids, pseudonym) for item in value]
    return value
