#!/usr/bin/env python3
"""Shared local-first helpers for optional Open Movie Machine JSON manifests.

These helpers are additive. They do not change the 12-column shot list parser,
AUDIO-BUS.csv, CUTS.csv, or RIG.csv contracts used by existing scripts.

Every path in a manifest must be relative and stay inside a chosen root.
No network access. Standard library only. Python 3.9+.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SAFE_ENV_KEYS = ("PATH", "HOME", "TMPDIR", "LANG")
SHOT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")

SCHEMA_PROJECT = "omm.project_manifest.v1"
SCHEMA_CANON = "omm.canon_registry.v1"
SCHEMA_SHOT_STATUS = "omm.shot_status.v1"
SCHEMA_QA_RECEIPT = "omm.qa_receipt.v1"
SCHEMA_HANDOFF = "omm.handoff_bundle.v1"
SCHEMA_PROFILES = "omm.render_profiles.v1"
SCHEMA_CONTINUITY = "omm.continuity_review.v1"
SCHEMA_TURNAROUND = "omm.turnaround_cameras.v1"
SCHEMA_CALL_BUDGET = "omm.call_budget.v1"

SHOT_STATUSES = (
    "planned",
    "in_progress",
    "needs_reshoot",
    "qa_pass",
    "locked",
    "superseded",
)
CANON_KINDS = ("character", "vessel", "set", "prop")
CONTINUITY_AXES = (
    "silhouette",
    "screen_direction",
    "set_architecture",
    "prop_persistence",
    "lighting_temperature",
)
AXIS_RESULTS = ("pass", "fail", "unreviewed")
MATURITY = ("verified", "experimental", "planned")


class ManifestError(ValueError):
    """Raised when a manifest is unreadable or fails a structural check."""


def safe_env() -> Dict[str, str]:
    env = {k: os.environ[k] for k in SAFE_ENV_KEYS if k in os.environ}
    env.setdefault("PATH", os.defpath)
    return env


def run(cmd: List[str], check: bool = True) -> subprocess.CompletedProcess:
    if not isinstance(cmd, list):
        raise TypeError("commands must be argument lists")
    return subprocess.run(
        cmd,
        check=check,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=safe_env(),
        shell=False,
    )


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ManifestError(f"File not found: {path.name}") from None
    except OSError as exc:
        raise ManifestError(f"Cannot read {path.name}: {exc}") from None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ManifestError(f"{path.name}: invalid JSON ({exc})") from None


def require_dict(data: Any, where: str) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise ManifestError(f"{where}: expected an object")
    return data


def require_list(data: Any, where: str) -> List[Any]:
    if not isinstance(data, list):
        raise ManifestError(f"{where}: expected a list")
    return data


def require_str(data: Any, where: str, *, allow_empty: bool = False) -> str:
    if not isinstance(data, str):
        raise ManifestError(f"{where}: expected a string")
    if not allow_empty and not data.strip():
        raise ManifestError(f"{where}: empty string")
    return data


def require_schema(data: Dict[str, Any], expected: str, where: str) -> None:
    got = data.get("schema")
    if got != expected:
        raise ManifestError(f"{where}: schema must be '{expected}' (got {got!r})")


def require_shot_id(value: str, where: str) -> str:
    if not SHOT_ID_RE.fullmatch(value):
        raise ManifestError(f"{where}: '{value}' is not a file-safe id")
    return value


def check_rel_path(rel: str, where: str) -> str:
    if not isinstance(rel, str) or not rel.strip():
        raise ManifestError(f"{where}: path must be a non-empty relative string")
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts or re.match(r"^[A-Za-z]:", rel) or rel.startswith("\\\\"):
        raise ManifestError(f"{where}: path '{rel}' must be relative and stay inside the project root")
    return rel.replace("\\", "/")


def resolve_inside(root: Path, rel: str, where: str) -> Path:
    check_rel_path(rel, where)
    full = (root / rel).resolve()
    root_r = root.resolve()
    if full != root_r and root_r not in full.parents:
        raise ManifestError(f"{where}: path '{rel}' escapes the project root")
    return full


def _opt_checksum(value: Any, where: str) -> Optional[str]:
    if value is None or value == "":
        return None
    s = require_str(value, where)
    if s.startswith("sha256:"):
        s = s[7:]
    if not HEX64_RE.fullmatch(s):
        raise ManifestError(f"{where}: checksum must be 64 hex characters (optional sha256: prefix)")
    return s.lower()


# ---------------------------------------------------------------- project

def validate_project(data: Any, *, where: str = "project") -> Dict[str, Any]:
    obj = require_dict(data, where)
    require_schema(obj, SCHEMA_PROJECT, where)
    require_str(obj.get("project_id"), f"{where}.project_id")
    require_shot_id(obj["project_id"], f"{where}.project_id")
    title = require_str(obj.get("title"), f"{where}.title")
    if len(title) > 120:
        raise ManifestError(f"{where}.title: keep titles short and generic")
    kind = require_str(obj.get("kind"), f"{where}.kind")
    if kind not in ("talking_avatar", "proof_slice", "short_film", "episodic", "feature"):
        raise ManifestError(f"{where}.kind: unknown kind '{kind}'")
    maturity = require_str(obj.get("maturity"), f"{where}.maturity")
    if maturity not in MATURITY:
        raise ManifestError(f"{where}.maturity: must be verified, experimental, or planned")
    fps = obj.get("fps")
    if not isinstance(fps, int) or fps < 1:
        raise ManifestError(f"{where}.fps: expected a positive integer")
    for key in ("shot_list", "audio_bus", "clips_dir", "audio_root"):
        if key in obj and obj[key]:
            check_rel_path(obj[key], f"{where}.{key}")
    for key in ("canon_registry", "visual_bible", "shot_status", "polish_pass", "handoff"):
        if key in obj and obj[key]:
            check_rel_path(obj[key], f"{where}.{key}")
    profile = obj.get("render_profile")
    if profile is not None:
        require_str(profile, f"{where}.render_profile")
    return obj


# ---------------------------------------------------------------- canon

def _validate_canon_entry(entry: Any, kind: str, where: str) -> None:
    obj = require_dict(entry, where)
    require_shot_id(require_str(obj.get("id"), f"{where}.id"), f"{where}.id")
    require_str(obj.get("name"), f"{where}.name")
    ver = obj.get("version")
    if not isinstance(ver, int) or ver < 1:
        raise ManifestError(f"{where}.version: expected integer >= 1")
    if obj.get("kind", kind) not in CANON_KINDS:
        raise ManifestError(f"{where}.kind: unknown kind")
    if obj.get("turnaround"):
        check_rel_path(obj["turnaround"], f"{where}.turnaround")
    _opt_checksum(obj.get("checksum"), f"{where}.checksum")
    if obj.get("status") not in (None, "draft", "locked", "superseded"):
        raise ManifestError(f"{where}.status: must be draft, locked, or superseded")
    if obj.get("superseded_archive"):
        check_rel_path(obj["superseded_archive"], f"{where}.superseded_archive")


def validate_canon(data: Any, *, where: str = "canon") -> Dict[str, Any]:
    obj = require_dict(data, where)
    require_schema(obj, SCHEMA_CANON, where)
    ver = obj.get("registry_version")
    if not isinstance(ver, int) or ver < 1:
        raise ManifestError(f"{where}.registry_version: expected integer >= 1")
    if obj.get("supersedes") not in (None,):
        if not isinstance(obj["supersedes"], int) or obj["supersedes"] < 1:
            raise ManifestError(f"{where}.supersedes: expected integer version or null")
    ids: List[str] = []
    for kind, key in (
        ("character", "characters"),
        ("vessel", "vessels"),
        ("set", "sets"),
        ("prop", "props"),
    ):
        items = require_list(obj.get(key, []), f"{where}.{key}")
        for i, item in enumerate(items):
            _validate_canon_entry(item, kind, f"{where}.{key}[{i}]")
            ids.append(item["id"])
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise ManifestError(f"{where}: duplicate canon ids: {', '.join(dupes)}")
    return obj


# ---------------------------------------------------------------- shot status

def validate_shot_status(data: Any, *, where: str = "shot_status") -> Dict[str, Any]:
    obj = require_dict(data, where)
    require_schema(obj, SCHEMA_SHOT_STATUS, where)
    require_shot_id(require_str(obj.get("sequence_id"), f"{where}.sequence_id"), f"{where}.sequence_id")
    shots = require_list(obj.get("shots"), f"{where}.shots")
    if not shots:
        raise ManifestError(f"{where}.shots: at least one shot is required")
    seen: List[str] = []
    for i, item in enumerate(shots):
        s = require_dict(item, f"{where}.shots[{i}]")
        sid = require_shot_id(require_str(s.get("shot_id"), f"{where}.shots[{i}].shot_id"),
                              f"{where}.shots[{i}].shot_id")
        if sid in seen:
            raise ManifestError(f"{where}: duplicate shot_id {sid}")
        seen.append(sid)
        st = require_str(s.get("status"), f"{where}.shots[{i}].status")
        if st not in SHOT_STATUSES:
            raise ManifestError(f"{where}.shots[{i}].status: unknown status '{st}'")
        if not isinstance(s.get("qa_pass"), bool):
            raise ManifestError(f"{where}.shots[{i}].qa_pass: expected boolean")
        rc = s.get("retry_count", 0)
        if not isinstance(rc, int) or rc < 0:
            raise ManifestError(f"{where}.shots[{i}].retry_count: expected integer >= 0")
        _opt_checksum(s.get("checksum"), f"{where}.shots[{i}].checksum")
        if s.get("clip"):
            check_rel_path(s["clip"], f"{where}.shots[{i}].clip")
        if st == "locked" and not s["qa_pass"]:
            raise ManifestError(f"{where}.shots[{i}]: locked shots must have qa_pass true")
    return obj


# ---------------------------------------------------------------- QA receipt

def validate_qa_receipt(data: Any, *, where: str = "qa_receipt") -> Dict[str, Any]:
    obj = require_dict(data, where)
    require_schema(obj, SCHEMA_QA_RECEIPT, where)
    require_str(obj.get("engine_version"), f"{where}.engine_version")
    if obj.get("output"):
        check_rel_path(obj["output"], f"{where}.output")
    _opt_checksum(obj.get("sha256"), f"{where}.sha256")
    checks = require_dict(obj.get("checks"), f"{where}.checks")
    for key, item in checks.items():
        c = require_dict(item, f"{where}.checks.{key}")
        if not isinstance(c.get("pass"), bool):
            raise ManifestError(f"{where}.checks.{key}.pass: expected boolean")
    if "overall_pass" in obj and not isinstance(obj["overall_pass"], bool):
        raise ManifestError(f"{where}.overall_pass: expected boolean")
    return obj


# ---------------------------------------------------------------- handoff

def validate_handoff(data: Any, *, where: str = "handoff") -> Dict[str, Any]:
    obj = require_dict(data, where)
    require_schema(obj, SCHEMA_HANDOFF, where)
    require_str(obj.get("bundle_id"), f"{where}.bundle_id")
    require_shot_id(obj["bundle_id"], f"{where}.bundle_id")
    require_str(obj.get("status_markdown"), f"{where}.status_markdown")
    check_rel_path(obj["status_markdown"], f"{where}.status_markdown")
    files = require_list(obj.get("files"), f"{where}.files")
    if not files:
        raise ManifestError(f"{where}.files: at least one file is required")
    for i, item in enumerate(files):
        f = require_dict(item, f"{where}.files[{i}]")
        check_rel_path(require_str(f.get("path"), f"{where}.files[{i}].path"), f"{where}.files[{i}].path")
        _opt_checksum(f.get("sha256"), f"{where}.files[{i}].sha256")
        role = f.get("role")
        if role is not None and role not in (
            "manifest", "report", "media", "canon", "bible", "qa", "other"
        ):
            raise ManifestError(f"{where}.files[{i}].role: unknown role '{role}'")
    return obj


# ---------------------------------------------------------------- render profiles

DEFAULT_PROFILE_ID = "broadcast_1080p24"

BUILTIN_PROFILES: Dict[str, Dict[str, Any]] = {
    DEFAULT_PROFILE_ID: {
        "width": 1920,
        "height": 1080,
        "fps": 24,
        "target_lufs": -14.0,
        "target_tp": -1.4,
        "limiter_mode": "normalize",
        "notes": "Default engine profile. Matches build_episode.py historical defaults.",
    },
    "iteration_720p24": {
        "width": 1280,
        "height": 720,
        "fps": 24,
        "target_lufs": -16.0,
        "target_tp": -1.8,
        "limiter_mode": "limit-only",
        "notes": "Fast iteration. Opt-in. Non-normalizing true-peak limiter.",
    },
}


def validate_profiles(data: Any, *, where: str = "profiles") -> Dict[str, Any]:
    obj = require_dict(data, where)
    require_schema(obj, SCHEMA_PROFILES, where)
    profiles = require_dict(obj.get("profiles"), f"{where}.profiles")
    if not profiles:
        raise ManifestError(f"{where}.profiles: at least one profile is required")
    for name, prof in profiles.items():
        require_shot_id(name, f"{where}.profiles key")
        p = require_dict(prof, f"{where}.profiles.{name}")
        for key in ("width", "height", "fps"):
            v = p.get(key)
            if not isinstance(v, int) or v < 1:
                raise ManifestError(f"{where}.profiles.{name}.{key}: expected positive integer")
        for key in ("target_lufs", "target_tp"):
            v = p.get(key)
            if not isinstance(v, (int, float)):
                raise ManifestError(f"{where}.profiles.{name}.{key}: expected a number")
        mode = p.get("limiter_mode", "normalize")
        if mode not in ("normalize", "limit-only"):
            raise ManifestError(f"{where}.profiles.{name}.limiter_mode: normalize or limit-only")
    return obj


def load_profiles_file(path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    if path is None:
        candidate = Path(__file__).resolve().parent.parent / "templates" / "RENDER-PROFILES.json"
        if not candidate.is_file():
            return {k: dict(v) for k, v in BUILTIN_PROFILES.items()}
        path = candidate
    data = validate_profiles(load_json(path), where=path.name)
    out: Dict[str, Dict[str, Any]] = {}
    for name, prof in data["profiles"].items():
        out[name] = dict(prof)
    return out


def apply_profile_to_namespace(args: Any, argv: Sequence[str], profiles: Optional[Dict[str, Dict[str, Any]]] = None) -> None:
    """Fill argparse defaults from --profile unless the user passed an explicit flag."""
    name = getattr(args, "profile", None)
    if not name:
        return
    table = profiles if profiles is not None else load_profiles_file(getattr(args, "profile_file", None))
    if name not in table:
        raise ManifestError(f"Unknown render profile '{name}'. Known: {', '.join(sorted(table))}")
    explicit = set()
    for a in argv:
        if a.startswith("--"):
            explicit.add(a.split("=", 1)[0])
    mapping = {
        "--width": "width",
        "--height": "height",
        "--fps": "fps",
        "--target-lufs": "target_lufs",
        "--target-tp": "target_tp",
        "--limiter-mode": "limiter_mode",
    }
    prof = table[name]
    for flag, attr in mapping.items():
        if flag in explicit:
            continue
        if attr in prof:
            setattr(args, attr, prof[attr])


# ---------------------------------------------------------------- continuity

def validate_continuity(data: Any, *, where: str = "continuity") -> Dict[str, Any]:
    obj = require_dict(data, where)
    require_schema(obj, SCHEMA_CONTINUITY, where)
    require_shot_id(require_str(obj.get("sequence_id"), f"{where}.sequence_id"), f"{where}.sequence_id")
    if not isinstance(obj.get("visual_bible_locked"), bool):
        raise ManifestError(f"{where}.visual_bible_locked: expected boolean")
    _opt_checksum(obj.get("visual_bible_checksum"), f"{where}.visual_bible_checksum")
    pairs = require_list(obj.get("pairs"), f"{where}.pairs")
    for i, item in enumerate(pairs):
        p = require_dict(item, f"{where}.pairs[{i}]")
        require_shot_id(require_str(p.get("from_shot"), f"{where}.pairs[{i}].from_shot"),
                        f"{where}.pairs[{i}].from_shot")
        require_shot_id(require_str(p.get("to_shot"), f"{where}.pairs[{i}].to_shot"),
                        f"{where}.pairs[{i}].to_shot")
        axes = require_dict(p.get("axes"), f"{where}.pairs[{i}].axes")
        for axis in CONTINUITY_AXES:
            if axis not in axes:
                raise ManifestError(f"{where}.pairs[{i}].axes: missing '{axis}'")
            if axes[axis] not in AXIS_RESULTS:
                raise ManifestError(f"{where}.pairs[{i}].axes.{axis}: pass, fail, or unreviewed")
    return obj


def continuity_failures(data: Dict[str, Any], *, require_bible_lock: bool = True) -> List[str]:
    fails: List[str] = []
    if require_bible_lock and not data.get("visual_bible_locked"):
        fails.append("Visual Bible is not locked; do not fan out parallel sequence lanes")
    for i, pair in enumerate(data.get("pairs") or []):
        label = f"{pair.get('from_shot')}->{pair.get('to_shot')}"
        axes = pair.get("axes") or {}
        for axis in CONTINUITY_AXES:
            result = axes.get(axis)
            if result == "unreviewed":
                fails.append(f"{label}: {axis} is unreviewed")
            elif result == "fail":
                fails.append(f"{label}: {axis} failed the continuity gate")
    return fails


# ---------------------------------------------------------------- turnaround cameras / call budget

def validate_turnaround(data: Any, *, where: str = "turnaround") -> Dict[str, Any]:
    obj = require_dict(data, where)
    require_schema(obj, SCHEMA_TURNAROUND, where)
    require_shot_id(require_str(obj.get("asset_id"), f"{where}.asset_id"), f"{where}.asset_id")
    cameras = require_list(obj.get("cameras"), f"{where}.cameras")
    if len(cameras) < 4:
        raise ManifestError(f"{where}.cameras: at least 4 named cameras are required for a locked turnaround")
    names: List[str] = []
    for i, cam in enumerate(cameras):
        c = require_dict(cam, f"{where}.cameras[{i}]")
        n = require_str(c.get("name"), f"{where}.cameras[{i}].name")
        names.append(n)
        for key in ("location", "rotation"):
            vec = require_list(c.get(key), f"{where}.cameras[{i}].{key}")
            if len(vec) != 3 or not all(isinstance(x, (int, float)) for x in vec):
                raise ManifestError(f"{where}.cameras[{i}].{key}: expected three numbers")
    if len(names) != len(set(names)):
        raise ManifestError(f"{where}.cameras: camera names must be unique")
    _opt_checksum(obj.get("blend_checksum"), f"{where}.blend_checksum")
    if obj.get("blend_file"):
        check_rel_path(obj["blend_file"], f"{where}.blend_file")
    return obj


def validate_call_budget(data: Any, *, where: str = "call_budget") -> Dict[str, Any]:
    obj = require_dict(data, where)
    require_schema(obj, SCHEMA_CALL_BUDGET, where)
    mx = obj.get("max_generation_calls")
    if not isinstance(mx, int) or mx < 1:
        raise ManifestError(f"{where}.max_generation_calls: expected integer >= 1")
    used = obj.get("used_generation_calls", 0)
    if not isinstance(used, int) or used < 0:
        raise ManifestError(f"{where}.used_generation_calls: expected integer >= 0")
    if used > mx:
        raise ManifestError(f"{where}: used_generation_calls ({used}) exceeds max_generation_calls ({mx})")
    return obj


VALIDATORS = {
    SCHEMA_PROJECT: validate_project,
    SCHEMA_CANON: validate_canon,
    SCHEMA_SHOT_STATUS: validate_shot_status,
    SCHEMA_QA_RECEIPT: validate_qa_receipt,
    SCHEMA_HANDOFF: validate_handoff,
    SCHEMA_PROFILES: validate_profiles,
    SCHEMA_CONTINUITY: validate_continuity,
    SCHEMA_TURNAROUND: validate_turnaround,
    SCHEMA_CALL_BUDGET: validate_call_budget,
}


def validate_any(data: Any, *, where: str = "manifest", schema: Optional[str] = None) -> Tuple[str, Dict[str, Any]]:
    obj = require_dict(data, where)
    sid = schema or obj.get("schema")
    if sid not in VALIDATORS:
        raise ManifestError(f"{where}: unknown schema {sid!r}")
    return sid, VALIDATORS[sid](obj, where=where)


def iter_json_files(root: Path) -> Iterable[Path]:
    for p in sorted(root.rglob("*.json")):
        if any(part.startswith(".") for part in p.parts):
            continue
        yield p
