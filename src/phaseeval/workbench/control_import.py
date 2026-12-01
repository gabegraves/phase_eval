"""Put known-truth review controls (generated scans with real agent attempts) into a review queue.

The expected label of each control stays in a custody folder outside the store. The importer reads
it there, binds each row to the snapshot that the import made, writes the bound file into the same
custody folder, and records only its sha256 in the store (control_reviews.commit). The queue then
gets the controls at random positions after the blind entries (`place`).

Each control attempt enters the store the way the 38 Astra attempts did (`import_attempt`): the
submitted GSAS-II project through importers.external.from_gpx, with the recorded agent, harness
version, agent time and tool calls.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import stat
import unicodedata
from pathlib import Path
from typing import Any

from . import control_reviews
from .importers import external
from .model import RecordedAgent, RecordedToolCall

EXPECTED_SCHEMA = "known-truth-expected.v2"
VERDICTS = frozenset({"would_sign", "would_not_sign"})
CLASSES = frozenset({"right_answer", "missing_phase", "wrong_phase", "false_trace"})


class CustodyError(ValueError):
    """An expected-label file is not in a closed custody folder, or it does not match the import."""


def check_custody(path: Path, store_root: Path) -> Path:
    """The expected-label path must be a regular file of mode 600 in a folder of mode 700 named
    `custody` (or inside one), outside the review store."""
    path = path.resolve(strict=True)
    if path.is_relative_to(store_root.resolve()):
        raise CustodyError("Keep expected labels outside the review store")
    if "custody" not in path.parent.parts:
        raise CustodyError("Expected labels belong in a custody folder")
    if not stat.S_ISREG(path.stat().st_mode) or stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise CustodyError("The expected-label file must have mode 600")
    if stat.S_IMODE(path.parent.stat().st_mode) & 0o077:
        raise CustodyError("The custody folder must have mode 700")
    return path


def write_private(path: Path, data: bytes) -> None:
    """Publish `data` at `path` (mode 600) atomically and only once: write a private temporary file in
    the same folder, then link it to the final name. A failure leaves no partial file."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(tmp, path)  # fails if the name exists; never replaces a file
    finally:
        tmp.unlink(missing_ok=True)


def _bare_name(name: str) -> str:
    if not name or name in (".", "..") or "/" in name or "\\" in name or name.startswith("."):
        raise CustodyError("The output must be a plain file name in the custody folder")
    return name


def bind_expected(source: Path, store_root: Path, snapshots: dict[str, str], out_name: str) -> tuple[Path, str]:
    """Bind each custody row (`attempt_key`, `verdict`, `expected_class`, ...) to the snapshot that
    the import made for that attempt. Writes `out_name` beside `source` (mode 600) and returns its
    path and sha256. Prints and returns no label value."""
    source = check_custody(source, store_root)
    rows = json.loads(source.read_bytes())
    if rows.get("schema_version") != EXPECTED_SCHEMA:
        raise CustodyError(f"Expected-label schema must be {EXPECTED_SCHEMA}")
    cases = rows["cases"]
    keys = [r["attempt_key"] for r in cases]
    if len(set(keys)) != len(keys) or set(keys) != set(snapshots):
        raise CustodyError("The expected labels and the imported attempts are not the same set")
    for r in cases:
        if r["verdict"] not in VERDICTS or r["expected_class"] not in CLASSES:
            raise CustodyError("An expected-label row has an unknown verdict or class")
    bound = {**rows, "cases": [{**r, "snapshot": snapshots[r["attempt_key"]]} for r in sorted(cases, key=lambda r: r["attempt_key"])]}
    raw = (json.dumps(bound, sort_keys=True, indent=2) + "\n").encode()
    out = source.parent / _bare_name(out_name)
    if out.exists() or out.is_symlink():
        out = check_custody(out, store_root)  # mode 600, folder 700, outside the store, no symlink escape
        if out.parent != source.parent or out.read_bytes() != raw:
            raise CustodyError("A different bound expected-label file already exists")
    else:
        write_private(out, raw)
    return out, hashlib.sha256(raw).hexdigest()


def commit(labels, bound: Path, reviewer: str) -> str:
    """Record the sha256 of the bound custody file and the control snapshots in the store, before
    any control enters a queue. Returns the sha256."""
    bound = check_custody(bound, labels._root)
    raw = bound.read_bytes()
    snapshots = tuple(r["snapshot"] for r in json.loads(raw)["cases"])
    sha = hashlib.sha256(raw).hexdigest()
    control_reviews.commit(labels, control_reviews.ControlCohort(
        expected_labels_sha256=sha, reviewer=reviewer, snapshots=snapshots))
    return sha


def place(checked: list[str], blind: list[str], controls: list[str], seed: int) -> list[str]:
    """Queue order (SPEC D7): the blind entries first, in their order; then the checked entries in
    their present order with each control at a uniformly random position among them. The seed fixes
    both the positions and the order of the controls."""
    if set(controls) & (set(checked) | set(blind)) or set(checked) & set(blind):
        raise ValueError("A snapshot is in more than one group")
    rng = random.Random(seed)
    order = list(controls)
    rng.shuffle(order)
    total = len(checked) + len(order)
    slots = set(rng.sample(range(total), len(order)))
    rest, extra, out = iter(checked), iter(order), list(blind)
    out += [next(extra) if i in slots else next(rest) for i in range(total)]
    return out


def queue_controls(store, labels, entries: list[dict], blind: list[str], reviewer: str, seed: int,
                   record_path: Path, write_queue, owner=None) -> list[str]:
    """Queue the committed controls and place them (SPEC D7), in this order:
    1. validate each entry (committed cohort, agent answer, its root and attempt, an agent label: D11)
       and the record destination (custody folder of mode 700, outside the store);
    2. save the placement record (seed, groups, order) once, or reuse an identical saved record;
    3. grant and assign each control;
    4. publish the queue once (`write_queue(order)`; `write_queue(None)` returns the present queue).
    A failure before step 4 leaves no control in the queue. A retry with the same groups reuses the
    saved record and its order."""
    from . import agent_labels  # local: agent_labels imports control_reviews
    from .cli import OWNER as CLI_OWNER
    owner = owner or CLI_OWNER
    from phaseeval.api.auth import CaseOperation

    committed = control_reviews.snapshots(labels)
    controls = [e["snapshot"] for e in entries]
    if len(set(controls)) != len(controls) or set(controls) - committed:
        raise ValueError("A control is not in the committed cohort, or occurs twice")
    for e in entries:
        found = labels._snapshot(e["snapshot"])
        if found.kind != "agent_answer" or found.root != e["root"] or found.origin != e["attempt"]:
            raise ValueError("A control entry does not match its snapshot, root and attempt")
    missing = [d for d in controls if not agent_labels.grades(labels, d)]
    if missing:
        raise ValueError(f"{len(missing)} control(s) have no agent label; import the AI grades first")
    dest = record_path.resolve()
    if dest.is_relative_to(Path(labels._root).resolve()) or dest.is_relative_to(Path(store.root).resolve()):
        raise CustodyError("Keep the placement record outside the review store")
    if "custody" not in dest.parent.parts or stat.S_IMODE(dest.parent.stat().st_mode) & 0o077:
        raise CustodyError("The placement record belongs in a custody folder of mode 700")
    current = write_queue(None)
    checked = [d for d in current if d not in set(controls) | set(blind)]
    if dest.exists():
        saved = json.loads(check_custody_file(dest).read_bytes())
        if (saved["blind"], saved["checked"], saved["controls"]) != (blind, checked, controls):
            raise CustodyError("A placement record for other groups already exists")
        order = saved["order"]
    else:
        order = place(checked, blind, controls, seed)
        write_private(dest, (json.dumps({"seed": seed, "blind": blind, "checked": checked, "controls": controls,
                                         "order": order}, indent=1) + "\n").encode())
    for e in entries:
        store.grant(owner, e["root"], reviewer, (CaseOperation.INSPECT, CaseOperation.ACTION))
        latest = labels.latest_assignment(e["root"])
        raters = tuple(dict.fromkeys((*(latest.raters if latest else ()), reviewer)))
        cohort = tuple(dict.fromkeys((*(latest.snapshots if latest else ()), e["snapshot"])))
        if latest is None or (latest.raters, latest.snapshots) != (raters, cohort):
            labels.assign(owner, e["root"], raters, cohort)
    if write_queue(None) != order:
        write_queue(order)
    return order


def check_custody_file(path: Path) -> Path:
    """A saved custody file: regular, mode 600, in a folder of mode 700."""
    if not stat.S_ISREG(path.stat().st_mode) or stat.S_IMODE(path.stat().st_mode) & 0o077 \
            or stat.S_IMODE(path.parent.stat().st_mode) & 0o077:
        raise CustodyError("A custody file must have mode 600 in a folder of mode 700")
    return path


# Fixture identity (Sol rounds 2 and 3, N2 and M2): a control's published bytes, served texts and
# rendered text must not hold its fixture task id, a part of the fixture path or one of these markers.
# Two detection forms. Task ids, fixture path parts and the long markers use the identity form
# (Unicode NFKC, casefold, no format characters, only letters and digits), so "TRQ**5001**",
# "trq\u200b5001", "TRQ 5001" and "fixture_root" all match. The short markers use the label form of
# reviewer_context.detection_form (no letter-digit joining), because the identity form joins ordinary
# text such as "chisq-new 1.171e+18" into "...new1171e..." and would match "w117" (seen in 1 of the 28
# checked attempts). Encoded forms that the page does not decode (base64, compressed bytes) are outside
# this check.
IDENTITY_MARKERS = ("custody", "fixture-root", "known truth", "known-truth")
SHORT_MARKERS = ("TRQ5", "w117")
# Distinctive parts of the fixture and input paths, each checked on its own (generic parts such as
# "home" or "training" would match ordinary text and are not used).
FIXTURE_PATH_PARTS = ("w117-controls-v2", "fixture-root", "custody", "run-inputs", "w117c-controls-v2-page",
                      "human-half-20261124")


class IdentityError(ValueError):
    """An identity marker is in a control's prospective published or rendered content."""


def identity_form(data: bytes | str) -> str:
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch for ch in text if ch.isalnum() and unicodedata.category(ch) != "Cf")


def _needle_forms(needles: list[str]) -> list[str]:
    return sorted({f for f in (identity_form(w) for w in (*needles, *IDENTITY_MARKERS, *FIXTURE_PATH_PARTS)) if f})


def identity_hits(items: dict[str, bytes], needles: list[str], raw: dict[str, bytes] | None = None) -> list[str]:
    """The names of the items whose identity form holds a needle, a marker or a fixture path part.
    `raw` items (binary files such as a GSAS-II project) are checked for the plain needles only,
    case-insensitively; their readable text is checked through `items` (the isolated reader's output).
    No value is returned."""
    from .reviewer_context import detection_form

    forms = _needle_forms(needles)
    short = [detection_form(m) for m in SHORT_MARKERS]

    def text(data):
        return data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    hits = {name for name, data in items.items()
            if any(f in identity_form(data) for f in forms) or any(m in detection_form(text(data)) for m in short)}
    plain = [w.lower().encode() for w in (*needles, *IDENTITY_MARKERS, *SHORT_MARKERS) if w]
    hits |= {name for name, data in (raw or {}).items() if any(w in data.lower() for w in plain)}
    return sorted(hits)


def preflight(items: dict[str, bytes], needles: list[str], raw: dict[str, bytes] | None = None) -> None:
    """Refuse a control packet before anything is written when any item holds an identity marker.
    A scan with a hit is refused like any other item (decision after Sol round 3: no review copy)."""
    places = identity_hits(items, needles, raw)
    if places:
        raise IdentityError(f"identity markers found; nothing was published. Places: {places}")


def _summary(arguments: Any) -> str:
    if isinstance(arguments, dict) and isinstance(arguments.get("command"), str):
        return arguments["command"][:500]
    return json.dumps(arguments, sort_keys=True, separators=(",", ":"))[:500]


def import_attempt(store, importer_principal, root: str, case, pattern_bytes: bytes, analysis, project: bytes,
                   meta: dict[str, Any]) -> str:
    """One harness-r2 attempt into the store, as the 38 Astra attempts were imported. `meta` holds
    model, harness_version, agent_seconds, tool_calls and phase_map (project phase name -> candidate
    id). Returns the attempt digest of the imported child."""
    if hashlib.sha256(project).hexdigest() != analysis.source_sha256:
        raise ValueError("The project bytes are not the analysed project")
    names = {p.name for p in analysis.phases}
    phase_map = {name: meta["phase_map"][name] for name in names if name in meta["phase_map"]}
    action, imported, blobs = external.from_gpx(analysis, project, case, pattern_bytes, phase_map)
    canonical = lambda value: json.dumps(value, sort_keys=True, separators=(",", ":")).encode()  # noqa: E731
    imported = imported.model_copy(update={
        "agent": RecordedAgent(model_id=meta["model"], model_version=None, harness="detrix-bash",
                               harness_version=meta["harness_version"]),
        "wall_seconds": meta["agent_seconds"],
        "trajectory": tuple(RecordedToolCall(index=i, tool=c["tool"] or "unknown",
                                             arguments_sha256=hashlib.sha256(canonical(c["arguments"])).hexdigest(),
                                             summary=_summary(c["arguments"]))
                            for i, c in enumerate(meta["tool_calls"]))})
    return store.import_run(importer_principal, root, action, imported, blobs)
