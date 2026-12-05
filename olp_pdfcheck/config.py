"""Configuration: the project profile and the language files.

Both are JSON.  The *profile* holds what belongs to the document project
(destination types, layout thresholds, severities); a *language file* holds
everything that depends on the language of one PDF (printed label words,
the translator-note marker, ...).  No language-dependent word is written in
the code: it always comes from a language file.

Keys whose name starts with ``_`` (for example ``"_comment"``) are ignored,
so the files can carry comments.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

PACKAGE_DIR = Path(__file__).resolve().parent
TOOL_DIR = PACKAGE_DIR.parent


def _bundled_dir(name: str) -> Path:
    """``profiles`` or ``languages``: next to the package in the source folder, inside it once installed."""
    beside = TOOL_DIR / name
    return beside if beside.is_dir() else PACKAGE_DIR / name


PROFILES_DIR = _bundled_dir("profiles")
LANGUAGES_DIR = _bundled_dir("languages")
DEFAULT_PROFILE = PROFILES_DIR / "openlogic.json"


def _bundled_file(path: Path, directory: Path) -> Path:
    """A bare name such as ``pt-BR`` (no folder, file not found) names a bundled file."""
    if path.exists() or len(path.parts) != 1:
        return path
    for candidate in (directory / path.name, directory / (path.name + ".json")):
        if candidate.is_file():
            return candidate
    return path


class ConfigError(ValueError):
    """Raised for a missing or invalid configuration file."""


# ---------------------------------------------------------------------------
# schema
# ---------------------------------------------------------------------------

#: Profile keys, their expected JSON types and default values.
PROFILE_SCHEMA: Dict[str, tuple] = {
    "name": (str, "custom"),
    "ignored_dest_kinds": (list, []),
    "item_dest_kind": (str, "Item"),
    "equation_dest_kind": (str, "equation"),
    "footnote_dest_kind": (str, "Hfootnote"),
    "citation_dest_kind": (str, "cite"),
    "page_dest_kind": (str, "page"),
    "paragraph_dest_kinds": (dict, {}),
    "kind_styles": (dict, {}),
    "path_kinds": (dict, {}),
    "label_free_kinds": (list, []),
    "font_classes": (list, []),
    "layout": (dict, {}),
    "paragraphs": (dict, {}),
    "alignment": (dict, {}),
    "raw_markup_patterns": (list, []),
    "unresolved_reference_patterns": (list, []),
    "monospace_font_patterns": (list, []),
    "severity": (dict, {}),
    "thresholds": (dict, {}),
    "checks_disabled": (list, []),
}

#: Language-file keys, their expected JSON types and default values.
LANGUAGE_SCHEMA: Dict[str, tuple] = {
    "code": (str, None),
    "name": (str, ""),
    "labels": (dict, {}),
    "words": (dict, {}),
    "translator_note_markers": (list, []),
    "footer_labels": (list, []),
    "residue_words": (list, []),
    "repeated_words_allowed": (list, []),
    "numbers": (dict, {}),
    "abbreviations": (list, []),
    "inflection": (dict, {}),
}

#: Valid values of ``kind_styles``.
KIND_STYLES = {"part", "chapter", "section", "title", "env", "proof", "float"}


def _strip_comments(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip_comments(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, list):
        return [_strip_comments(v) for v in value]
    return value


def _load_json(path: Path, what: str) -> Dict[str, Any]:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"{what} not found: {path}")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except ValueError as exc:
        raise ConfigError(f"{what} {path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{what} {path} must contain a JSON object")
    return _strip_comments(data)


def _validate(data: Dict[str, Any], schema: Dict[str, tuple], what: str, path: Path) -> Dict[str, Any]:
    errors: List[str] = []
    out: Dict[str, Any] = {}
    for key, (typ, default) in schema.items():
        if key not in data:
            if default is None:
                errors.append(f"missing required key '{key}'")
            else:
                out[key] = json.loads(json.dumps(default))
            continue
        if not isinstance(data[key], typ):
            errors.append(f"key '{key}' must be a {typ.__name__}")
            continue
        out[key] = data[key]
    unknown = sorted(set(data) - set(schema))
    if unknown:
        errors.append("unknown keys: " + ", ".join(unknown))
    if errors:
        raise ConfigError(f"Invalid {what} {path}: " + "; ".join(errors))
    return out


def load_profile(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load and validate a project profile (default: the Open Logic profile).

    ``path`` may also be the bare name of a bundled profile (``openlogic``).
    """
    path = _bundled_file(Path(path), PROFILES_DIR) if path else DEFAULT_PROFILE
    profile = _validate(_load_json(path, "profile"), PROFILE_SCHEMA, "profile", path)
    bad = {k: v for k, v in profile["kind_styles"].items() if v not in KIND_STYLES}
    if bad:
        raise ConfigError(f"Invalid profile {path}: unknown kind_styles values {bad}; valid: {sorted(KIND_STYLES)}")
    for entry in profile["font_classes"]:
        if not (isinstance(entry, list) and len(entry) == 2 and entry[1] in ("text", "math", "other")):
            raise ConfigError(f"Invalid profile {path}: font_classes entries must be [regex, text|math|other]")
    return profile


def load_language(path: Path) -> Dict[str, Any]:
    """Load and validate a language file.

    ``path`` may also be the bare name of a bundled language file
    (``en``, ``pt-BR``): what ``--lang`` and ``--src-lang`` accept when the
    tool is installed and the ``languages`` folder is not at hand.
    """
    path = _bundled_file(Path(path), LANGUAGES_DIR)
    lang = _validate(_load_json(path, "language file"), LANGUAGE_SCHEMA, "language file", path)
    for kind, words in lang["labels"].items():
        if not (isinstance(words, list) and all(isinstance(w, str) for w in words)):
            raise ConfigError(f"Invalid language file {path}: labels['{kind}'] must be a list of strings")
    for key, words in lang["words"].items():
        if not (isinstance(words, list) and all(isinstance(w, str) for w in words)):
            raise ConfigError(f"Invalid language file {path}: words['{key}'] must be a list of strings")
    lang["_path"] = path.name
    return lang


def empty_language(code: str = "und") -> Dict[str, Any]:
    """Return a language configuration with no words (used when none is given)."""
    lang = {key: json.loads(json.dumps(default)) for key, (typ, default) in LANGUAGE_SCHEMA.items() if default is not None}
    lang["code"] = code
    lang["_path"] = ""
    return lang


def label_kinds(lang: Dict[str, Any], label: Optional[str]) -> List[str]:
    """Return the anchor kinds whose printed words include ``label`` (case-insensitive)."""
    if not label:
        return []
    key = label.casefold()
    return sorted(kind for kind, words in lang["labels"].items() if any(w.casefold() == key for w in words))


def threshold(profile: Dict[str, Any], name: str, default: Any) -> Any:
    """Return a numeric threshold from the profile, with a default."""
    return profile.get("thresholds", {}).get(name, default)


def severity(profile: Dict[str, Any], finding_type: str, default: str = "medium") -> str:
    """Return the default severity of a finding type."""
    return profile.get("severity", {}).get(finding_type, default)
