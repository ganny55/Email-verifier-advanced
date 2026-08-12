"""
Loads the plain-text rule lists referenced in config/rules.yaml
(disposable domains, role prefixes, generic/test/placeholder patterns,
name hints). Cached in-process; call `reload_all()` to pick up edits to
the underlying files without restarting (e.g. after a scheduled
disposable-domain-list update job).
"""
from __future__ import annotations

from pathlib import Path
from threading import RLock

from app.config import get_rules, resolve_data_path

_lock = RLock()
_cache: dict[str, frozenset[str]] = {}


def _load_lines(path: Path) -> frozenset[str]:
    if not path.exists():
        return frozenset()
    with open(path, "r", encoding="utf-8") as f:
        return frozenset(
            line.strip().lower()
            for line in f
            if line.strip() and not line.strip().startswith("#")
        )


def _get(cache_key: str, rules_key: str) -> frozenset[str]:
    with _lock:
        if cache_key not in _cache:
            rules = get_rules()
            rel = rules["paths"][rules_key]
            _cache[cache_key] = _load_lines(resolve_data_path(rel))
        return _cache[cache_key]


def disposable_domains() -> frozenset[str]:
    return _get("disposable_domains", "disposable_domains")


def role_prefixes() -> frozenset[str]:
    return _get("role_prefixes", "role_prefixes")


def generic_prefixes() -> frozenset[str]:
    return _get("generic_prefixes", "generic_prefixes")


def test_prefixes() -> frozenset[str]:
    return _get("test_prefixes", "test_prefixes")


def placeholder_patterns() -> frozenset[str]:
    return _get("placeholder_patterns", "placeholder_patterns")


def first_name_hints() -> frozenset[str]:
    return _get("first_name_hints", "first_name_hints")


def surname_hints() -> frozenset[str]:
    return _get("surname_hints", "surname_hints")


def reload_all() -> None:
    with _lock:
        _cache.clear()


def add_disposable_domain(domain: str) -> None:
    """Append a domain to the local disposable list (supports the
    'continuously maintainable' requirement — external-list sync jobs
    call this)."""
    rules = get_rules()
    path = resolve_data_path(rules["paths"]["disposable_domains"])
    domain = domain.strip().lower()
    existing = _load_lines(path)
    if domain and domain not in existing:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"\n{domain}")
        reload_all()
