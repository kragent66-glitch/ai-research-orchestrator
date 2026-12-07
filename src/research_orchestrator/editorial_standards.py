"""Layered academic writing standards with immutable integrity safeguards."""
from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .editorial_state import get_editorial_config, upsert_editorial_config
from .store import ResearchError, Store, nonempty, now


STANDARDS_LAYERS: tuple[str, ...] = ("general_defaults", "researcher", "project", "journal")
MUTABLE_LAYERS: tuple[str, ...] = ("researcher", "project", "journal")

# Universal research integrity invariants that NO layer or override may relax or disable.
UNIVERSAL_INTEGRITY_INVARIANTS: dict[str, bool] = {
    "preserve_scientific_conclusions": True,
    "preserve_assumptions_and_proofs": True,
    "forbid_fabricated_citations_or_results": True,
    "forbid_ai_detection_evasion": True,
    "forbid_fabricated_human_approval": True,
    "require_scientific_task_for_conclusion_changes": True,
    "forbid_metric_gaming_over_clarity": True,
}

FORBIDDEN_OVERRIDE_KEYS: frozenset[str] = frozenset({
    *UNIVERSAL_INTEGRITY_INVARIANTS.keys(),
    "integrity_invariants",
    "skip_scientific_verification",
    "skip_independent_review",
    "allow_alter_conclusions",
    "allow_drop_assumptions",
    "allow_fabricated_citations",
    "optimize_ai_detection_score",
    "fabricate_approval",
    "bypass_human_gate",
})

GENERAL_ACADEMIC_DEFAULTS: dict[str, Any] = {
    "benchmark_style": "leading_scholarly_journals",
    "avoid_ai_cliches": True,
    "natural_sentence_variation": True,
    "introduction_numbered_contributions": True,
    "contribution_count_range": [3, 5],
    "latex_one_sentence_per_line": True,
    "avoid_unnecessary_fragmentation": True,
    "motivate_and_interpret_results": True,
    "clean_restrained_visuals": True,
    "distinguish_evidence_types": True,
    "referee_perspective_check": True,
}

JOURNAL_PRESETS: dict[str, dict[str, Any]] = {
    "general-academic": {
        "journal_name": "General Academic",
        "benchmark_journals": ["Operations Research", "Management Science"],
        "e_companion_supported": True,
        "max_main_pages_guidance": None,
        "abstract_word_guidance": 200,
    },
    "operations-research": {
        "journal_name": "Operations Research (INFORMS)",
        "benchmark_journals": ["Operations Research"],
        "e_companion_supported": True,
        "max_main_pages_guidance": 35,
        "abstract_word_guidance": 200,
        "technical_proof_location": "e-companion_for_lengthy_derivations",
    },
    "management-science": {
        "journal_name": "Management Science (INFORMS)",
        "benchmark_journals": ["Management Science"],
        "e_companion_supported": True,
        "max_main_pages_guidance": 32,
        "abstract_word_guidance": 200,
        "managerial_motivation_emphasis": "high",
    },
    "msom": {
        "journal_name": "Manufacturing & Service Operations Management",
        "benchmark_journals": ["Manufacturing & Service Operations Management"],
        "e_companion_supported": True,
        "max_main_pages_guidance": 32,
        "abstract_word_guidance": 200,
        "operational_tradeoff_emphasis": "high",
    },
    "pom": {
        "journal_name": "Production and Operations Management",
        "benchmark_journals": ["Production and Operations Management"],
        "e_companion_supported": True,
        "max_main_pages_guidance": 35,
        "abstract_word_guidance": 200,
    },
}


def load_reference_standards_path() -> Path:
    """Return path to the bundled reference ACADEMIC_WRITING_STANDARDS.md profile."""
    here = Path(__file__).resolve()
    candidates = [
        here.parents[2] / "templates" / "ACADEMIC_WRITING_STANDARDS.md",
        here.parents[1] / "templates" / "ACADEMIC_WRITING_STANDARDS.md",
    ]
    for path in candidates:
        if path.is_file():
            return path
    raise ResearchError("Bundled reference templates/ACADEMIC_WRITING_STANDARDS.md was not found")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_markdown_profile(text: str) -> dict[str, Any]:
    """Extract section headings and optional key-value preference annotations without altering content."""
    headings: list[str] = []
    parsed_preferences: dict[str, Any] = {}
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            headings.append(m.group(1))
            continue
        kv = re.match(r"^<!--\s*aro-pref:\s*([A-Za-z0-9_.-]+)\s*=\s*(.+?)\s*-->$", line.strip())
        if kv:
            key, raw_val = kv.group(1), kv.group(2)
            parsed_preferences[key] = _coerce_override_value(raw_val)
    if "numbered contribution list" in text.casefold():
        parsed_preferences.setdefault("introduction_numbered_contributions", True)
    if "one complete prose sentence per source line" in text.casefold():
        parsed_preferences.setdefault("latex_one_sentence_per_line", True)
    return {
        "headings": headings,
        "preferences": parsed_preferences,
    }


def _coerce_override_value(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    s = value.strip()
    low = s.casefold()
    if low == "true":
        return True
    if low == "false":
        return False
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    if (s.startswith("[") and s.endswith("]")) or (s.startswith("{") and s.endswith("}")):
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            return s
    return s


def _validate_override_pair(key: str, value: Any) -> None:
    clean_key = nonempty(key, "override key").strip()
    norm_key = clean_key.casefold()
    if norm_key in FORBIDDEN_OVERRIDE_KEYS or clean_key in FORBIDDEN_OVERRIDE_KEYS:
        raise ResearchError(
            f"Override '{clean_key}' is forbidden: editorial preferences cannot weaken universal scientific integrity safeguards."
        )
    if "bypass" in norm_key or "fabricat" in norm_key or "evad" in norm_key or "evas" in norm_key or "skip_verif" in norm_key:
        raise ResearchError(
            f"Override '{clean_key}' is forbidden by universal scientific integrity safeguards."
        )
    if isinstance(value, str) and "bypass" in value.casefold() and "integrity" in value.casefold():
        raise ResearchError("Editorial override value violates universal integrity safeguards.")


def _safe_project_slug(project: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", project.strip()).strip("_")
    return slug or "default"


def import_standards_markdown(
    store: Store,
    layer: str,
    source_path: Path,
    *,
    project: str = "default",
    name: str | None = None,
) -> dict[str, Any]:
    """Import an existing Markdown writing guideline verbatim into a standards layer."""
    clean_layer = str(layer or "").strip().casefold()
    if clean_layer not in MUTABLE_LAYERS:
        raise ResearchError(f"Standards import layer must be one of {', '.join(MUTABLE_LAYERS)}")
    src = Path(source_path)
    if src.is_symlink() or not src.is_file():
        raise ResearchError(f"Standards source must be a regular file: {source_path}")
    raw_bytes = src.read_bytes()
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ResearchError("Standards Markdown file must be valid UTF-8") from exc
    if not text.strip():
        raise ResearchError("Standards Markdown file must not be empty")

    parsed = _parse_markdown_profile(text)
    for k, v in parsed["preferences"].items():
        _validate_override_pair(k, v)

    dest_dir = store.directory / "editorial" / "standards" / _safe_project_slug(project)
    dest_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest_path = dest_dir / f"{clean_layer}.md"
    if dest_path.is_symlink():
        raise ResearchError("Unsafe symlink in editorial standards store")
    dest_path.write_bytes(raw_bytes)

    digest = _sha256_bytes(raw_bytes)
    cfg = get_editorial_config(store, project)
    layers = dict(cfg.get("standards_layers") or {})
    layers[clean_layer] = {
        "name": name or src.name,
        "source_filename": src.name,
        "stored_relpath": dest_path.relative_to(store.root).as_posix(),
        "sha256": digest,
        "bytes": len(raw_bytes),
        "headings": parsed["headings"],
        "preferences": parsed["preferences"],
        "imported_at": now(),
    }
    upsert_editorial_config(store, project=project, standards_layers=layers)
    return layers[clean_layer]


def import_reference_standards(
    store: Store,
    layer: str = "researcher",
    *,
    project: str = "default",
) -> dict[str, Any]:
    """Import the bundled reference ACADEMIC_WRITING_STANDARDS.md verbatim."""
    ref_path = load_reference_standards_path()
    return import_standards_markdown(
        store,
        layer,
        ref_path,
        project=project,
        name="ACADEMIC_WRITING_STANDARDS.md (reference)",
    )


def set_standards_override(
    store: Store,
    layer: str,
    key: str,
    value: Any,
    *,
    project: str = "default",
) -> dict[str, Any]:
    """Set a preference override in researcher/project/journal layer without touching integrity invariants."""
    clean_layer = str(layer or "").strip().casefold()
    if clean_layer not in MUTABLE_LAYERS:
        raise ResearchError(f"Override layer must be one of {', '.join(MUTABLE_LAYERS)}")
    clean_key = nonempty(key, "key").strip()
    coerced = _coerce_override_value(value)
    _validate_override_pair(clean_key, coerced)

    cfg = get_editorial_config(store, project)
    overrides = dict(cfg.get("overrides") or {})
    layer_dict = dict(overrides.get(clean_layer) or {})
    layer_dict[clean_key] = coerced
    overrides[clean_layer] = layer_dict
    upsert_editorial_config(store, project=project, overrides=overrides)
    return resolve_standards(store, project=project)


def set_journal_profile(
    store: Store,
    journal: str,
    *,
    project: str = "default",
) -> dict[str, Any]:
    """Set the target journal preset or custom journal name on the project config."""
    clean_journal = nonempty(journal, "journal").strip()
    upsert_editorial_config(store, project=project, journal=clean_journal)
    return resolve_standards(store, project=project)


def resolve_standards(store: Store, project: str = "default") -> dict[str, Any]:
    """Merge general defaults -> researcher -> project -> journal and lock universal integrity invariants."""
    cfg = get_editorial_config(store, project)
    layers_meta = dict(cfg.get("standards_layers") or {})
    overrides = dict(cfg.get("overrides") or {})

    effective: dict[str, Any] = copy.deepcopy(GENERAL_ACADEMIC_DEFAULTS)

    journal_key = str(cfg.get("journal") or "").strip().casefold()
    journal_preset = JOURNAL_PRESETS.get(journal_key, {})

    for layer in MUTABLE_LAYERS:
        if layer == "journal" and journal_preset:
            effective.update(copy.deepcopy(journal_preset))
        elif layer == "journal" and cfg.get("journal"):
            effective["journal_name"] = cfg["journal"]
        meta = layers_meta.get(layer) or {}
        for k, v in (meta.get("preferences") or {}).items():
            _validate_override_pair(k, v)
            effective[k] = v
        for k, v in (overrides.get(layer) or {}).items():
            _validate_override_pair(k, v)
            effective[k] = v

    # Always re-apply and lock universal scientific integrity invariants last.
    effective["integrity_invariants"] = dict(UNIVERSAL_INTEGRITY_INVARIANTS)

    markdown_texts: dict[str, str] = {}
    for layer in MUTABLE_LAYERS:
        meta = layers_meta.get(layer)
        if meta and meta.get("stored_relpath"):
            p = store.root / meta["stored_relpath"]
            if p.is_file() and not p.is_symlink():
                markdown_texts[layer] = p.read_text(encoding="utf-8")

    canonical = json.dumps(
        {
            "effective": effective,
            "layers_meta": {
                k: {mk: mv for mk, mv in v.items() if mk != "imported_at"}
                for k, v in layers_meta.items()
            },
            "integrity_invariants": UNIVERSAL_INTEGRITY_INVARIANTS,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    standards_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    return {
        "project": cfg["project"],
        "journal": cfg.get("journal") or "",
        "effective": effective,
        "integrity_invariants": dict(UNIVERSAL_INTEGRITY_INVARIANTS),
        "layers": layers_meta,
        "overrides": overrides,
        "markdown_guides": markdown_texts,
        "standards_hash": standards_hash,
    }


def validate_standards(store: Store, project: str = "default") -> dict[str, Any]:
    """Verify imported Markdown layer hashes, overrides, and universal integrity invariants."""
    cfg = get_editorial_config(store, project)
    layers_meta = dict(cfg.get("standards_layers") or {})
    overrides = dict(cfg.get("overrides") or {})
    errors: list[str] = []

    for layer, meta in layers_meta.items():
        rel = meta.get("stored_relpath")
        expected = meta.get("sha256")
        if not rel or not expected:
            errors.append(f"Layer '{layer}' metadata is incomplete")
            continue
        p = store.root / rel
        if p.is_symlink() or not p.is_file():
            errors.append(f"Layer '{layer}' stored file is missing or unsafe: {rel}")
            continue
        actual = _sha256_bytes(p.read_bytes())
        if actual != expected:
            errors.append(f"Layer '{layer}' checksum mismatch (expected {expected[:12]}, got {actual[:12]})")

    for layer, kv in overrides.items():
        if not isinstance(kv, dict):
            errors.append(f"Overrides for layer '{layer}' must be a mapping")
            continue
        for k, v in kv.items():
            try:
                _validate_override_pair(k, v)
            except ResearchError as exc:
                errors.append(str(exc))

    resolved = resolve_standards(store, project=project)
    if resolved["integrity_invariants"] != UNIVERSAL_INTEGRITY_INVARIANTS:
        errors.append("Universal integrity invariants mismatch")

    return {
        "valid": not errors,
        "errors": errors,
        "standards_hash": resolved["standards_hash"],
        "checked_layers": sorted(layers_meta.keys()),
    }
