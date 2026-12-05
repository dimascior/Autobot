"""A launch's execution identity (work order 2026-12-01, phase 4; D-TF-80).

A launch runs some code against some data, on some configuration, and is
judged by some requirements. Each is identified on its own before the first
step and recorded in ``launch_identities`` (intelligence.db, created on
first use as the terminal ledger's table is):
- CODE: the checkout the code loads from, its commit and tree, the tracked
  files changed and the hash of that diff (``scan_supervisor.code_identity``);
- DATA ROOT: the root, its two databases and its content store, by path;
- CONFIGURATION: the files it was read from, with their hashes (the root's
  config.toml and config.local.toml, or the one effective file ``--config``
  names), the effective configuration's canonical hash, the routing
  section's hash, and each route's developer-instruction identity (D-TF-77's
  CONFIGURED). The canonical bytes go into the content store, so a scan
  re-reads them;
- REQUIREMENTS: the code checkout's requirement folder and the digest of its
  files, so requirement discovery follows the code, not the data root.

``--config FILE`` names a frozen effective configuration: all of it in one
JSON or TOML file. The root's own files are then not read, so a proof runs
on a configuration its record names exactly without touching the root.
"""

import hashlib
import json
import os
from pathlib import Path

try:
    import tomllib as _toml
except ModuleNotFoundError:     # Python before 3.11
    try:
        import tomli as _toml
    except ModuleNotFoundError:
        _toml = None

DDL = """CREATE TABLE IF NOT EXISTS launch_identities (
    launch_id TEXT PRIMARY KEY,
    started_utc TEXT NOT NULL,
    command TEXT,
    code TEXT NOT NULL,
    data TEXT NOT NULL,
    configuration TEXT NOT NULL,
    configuration_address TEXT,
    requirements TEXT NOT NULL,
    recorded_utc TEXT NOT NULL)"""

BASE, OVERLAY = "config.toml", "config.local.toml"
REQUIREMENTS = (".verification", "requirements")
_EFFECTIVE = {"path": None}


class ConfigFileError(ValueError):
    """A configuration file that cannot be read as one."""


def use_effective(path):
    """Name the frozen effective configuration this process runs on (or
    None for the root's own files)."""
    _EFFECTIVE["path"] = Path(path).resolve() if path else None


def effective_file():
    return _EFFECTIVE["path"]


def read_config_file(path):
    """One configuration file, JSON by its suffix, else TOML."""
    path = Path(path)
    try:
        if path.suffix.lower() == ".json":
            with open(str(path), "r", encoding="utf-8") as fh:
                value = json.load(fh)
        else:
            if _toml is None:
                raise ConfigFileError("no TOML reader for %s" % path)
            with open(str(path), "rb") as fh:
                value = _toml.load(fh)
    except (OSError, ValueError) as exc:
        raise ConfigFileError("cannot read %s: %s" % (path, exc))
    if not isinstance(value, dict):
        raise ConfigFileError("%s holds no table" % path)
    return value


def load(project_root):
    """The configuration a launch runs on: the frozen effective file when
    one is named, else the root's config.toml with config.local.toml
    merged one level deep, as the runtime has always read them."""
    if _EFFECTIVE["path"] is not None:
        return read_config_file(_EFFECTIVE["path"])
    root = Path(project_root)
    config = {}
    if _toml is None:
        return config
    if (root / BASE).is_file():
        config = read_config_file(root / BASE)
    if (root / OVERLAY).is_file():
        for section, values in read_config_file(root / OVERLAY).items():
            if isinstance(values, dict):
                config.setdefault(section, {}).update(values)
            else:
                config[section] = values
    return config


def canonical_bytes(value):
    """Canonical JSON (sorted keys, no spaces, UTF-8). A TOML date or time
    is written as its ISO text, so any configuration has canonical bytes."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), default=str).encode("utf-8")


def sha256_of(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _file_sha(path):
    path = Path(path)
    return sha256_of(path.read_bytes()) if path.is_file() else None


def configuration(project_root, config, routes):
    """``(identity, canonical bytes)`` of the configuration a launch runs
    on. ``routes`` is the routing policy's {route: {provider, sha256,
    characters}}."""
    if _EFFECTIVE["path"] is not None:
        sources = [{"role": "effective", "path": str(_EFFECTIVE["path"]),
                    "sha256": _file_sha(_EFFECTIVE["path"])}]
    else:
        root = Path(project_root)
        sources = [{"role": role, "path": str(root / name),
                    "sha256": _file_sha(root / name)}
                   for role, name in (("base", BASE), ("overlay", OVERLAY))]
    data = canonical_bytes(config)
    return {"sources": sources, "effective_sha256": sha256_of(data),
            "routing_sha256": sha256_of(canonical_bytes(
                config.get("routing") or {})),
            "routes": routes or {}}, data


def requirement_set(code_root):
    """The requirement files the code carries, each by its hash, and the
    digest of the set."""
    folder = Path(code_root).joinpath(*REQUIREMENTS)
    entries = []
    if folder.is_dir():
        for name in sorted(os.listdir(str(folder))):
            if name.endswith(".json"):
                entries.append([name, _file_sha(folder / name)])
    return {"folder": str(folder), "files": entries,
            "set_sha256": sha256_of(canonical_bytes(entries))}


def data_root(project_root, authority_db, intelligence_db, store_root):
    return {"root": str(Path(project_root).resolve()),
            "authority_db": str(authority_db),
            "intelligence_db": str(intelligence_db),
            "store_root": str(store_root)}


def _ensure(cur):
    cur.execute(DDL)


def record(plan, store, now, code, data, config_identity, config_bytes,
           requirements, command=None):
    """Record one launch's identity before its first step; returns it."""
    address = store.put(config_bytes) if store is not None else None
    launch_id = "ln_" + hashlib.sha256(canonical_bytes({
        "started": now, "code": [code.get("revision"), code.get("tree"),
                                 code.get("diff_sha256")],
        "configuration": config_identity["effective_sha256"],
        "data": data["root"]})).hexdigest()[:32]
    row = {"launch_id": launch_id, "started_utc": now, "command": command,
           "code": code, "data": data, "configuration": config_identity,
           "configuration_address": address, "requirements": requirements}
    with plan.transaction() as cur:
        _ensure(cur)
        cur.execute(
            "INSERT OR IGNORE INTO launch_identities (launch_id, started_utc,"
            " command, code, data, configuration, configuration_address,"
            " requirements, recorded_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (launch_id, now, command, json.dumps(code, sort_keys=True),
             json.dumps(data, sort_keys=True),
             json.dumps(config_identity, sort_keys=True), address,
             json.dumps(requirements, sort_keys=True), now))
    return row


def launches(plan):
    """Every recorded launch, oldest first, its identities parsed."""
    with plan.transaction() as cur:
        _ensure(cur)
    out = []
    for r in plan.conn.execute("SELECT * FROM launch_identities ORDER BY"
                               " started_utc, launch_id").fetchall():
        r = dict(r)
        for field in ("code", "data", "configuration", "requirements"):
            r[field] = json.loads(r[field])
        out.append(r)
    return out
