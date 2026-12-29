"""The one entry point steward uses to split frontmatter off a ``*.md`` file.

The vendored :func:`steward._vendor.spec_meta.split_frontmatter` (DO NOT EDIT,
pinned to spec-runner) treats only ``yaml.YAMLError`` as "the block does not
parse". PyYAML's SafeLoader constructors, however, raise plain Python
exceptions for a scalar whose syntax is fine but whose value cannot be
converted — ``created: 2026-99-99`` (``ValueError: month must be in 1..12``),
``!!int abc`` (``ValueError``), ``!!bool maybe`` (``KeyError``),
``!!timestamp nope`` (``AttributeError``), ``!!int ''`` (``IndexError``).
Those escaped every steward command as a traceback (DFY-60).

This wrapper gives such a block the same outcome as broken YAML syntax:
``(None, text)``. Every steward reader goes through it, so each caller's
existing "frontmatter does not parse" contour (a ``GC-META`` finding, a config
error, ``CHARTER-MALFORMED``, a strict waiver error) applies unchanged.
"""

from __future__ import annotations

from steward._vendor.spec_meta import split_frontmatter as _vendored_split_frontmatter

__all__ = ["split_frontmatter"]


def split_frontmatter(text: str) -> tuple[dict | None, str]:
    """Split a leading YAML block from the body, as the vendored parser does.

    Returns ``(meta_dict, body)``, or ``(None, text)`` when there is no
    frontmatter or when its block cannot be loaded — broken syntax *and* a
    value YAML cannot convert alike.
    """
    try:
        return _vendored_split_frontmatter(text)
    except Exception:  # noqa: BLE001 — only yaml.safe_load can raise in there
        # Apart from yaml.safe_load the vendored function does plain string
        # slicing, which cannot raise; so whatever escaped is a constructor
        # failure on a value, i.e. the block did not load.
        return None, text
