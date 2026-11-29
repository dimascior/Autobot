"""The byte forms a proof package is written and hashed in."""

import hashlib
import json


def canonical_bytes(value):
    """The identity form: sorted keys, no whitespace, UTF-8 (the same form
    ``proposals_util.canonical_json`` gives Autobot's own identities)."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def document_bytes(value):
    """A package file: sorted keys, one-space indent, a final newline.
    Deterministic, so an unchanged truth rebuilds byte for byte."""
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=1)
            + "\n").encode("utf-8")


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    return sha256_hex(canonical_bytes(value))
