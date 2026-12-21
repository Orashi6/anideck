from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict


class I18n:
    """Lightweight JSON-backed localization manager for Uzbek (uz) and Russian (ru)."""

    def __init__(self, locales_dir: Path, default_lang: str = "uz") -> None:
        self.locales_dir = locales_dir
        self.default_lang = default_lang
        self._data: Dict[str, Dict[str, Any]] = {}
        self.reload()

    def reload(self) -> None:
        self._data.clear()
        for code in ("uz", "ru"):
            path = self.locales_dir / f"{code}.json"
            if not path.exists():
                raise FileNotFoundError(f"Locale file missing: {path}")
            self._data[code] = json.loads(path.read_text(encoding="utf-8"))

    def t(self, key: str, lang: str = "uz", **kwargs: Any) -> str:
        lang = lang if lang in self._data else self.default_lang
        value = self._resolve(self._data[lang], key)
        if value is None and lang != self.default_lang:
            value = self._resolve(self._data[self.default_lang], key)
        if value is None:
            return key
        if not kwargs:
            return str(value)
        try:
            return str(value).format(**kwargs)
        except (KeyError, ValueError):
            return str(value)

    @staticmethod
    def _resolve(tree: Dict[str, Any], key: str) -> Any:
        node: Any = tree
        for part in key.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return None
        return node
