"""Configuration persistence module for music-search.

Stores user preferences in XDG-compliant location:
~/.config/music-search/config.json
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


class Config:
    """Persistent configuration manager."""

    DEFAULT_CONFIG = {
        "download_path": "./downloads",
        "max_concurrent_downloads": "2",
    }

    def __init__(self, config_dir: Path | None = None) -> None:
        """Initialize config with optional custom config directory.

        Args:
            config_dir: Custom config directory. If None, uses XDG default.
        """
        if config_dir is None:
            # XDG Base Directory Specification
            xdg_config_home = os.environ.get("XDG_CONFIG_HOME")
            if xdg_config_home:
                config_dir = Path(xdg_config_home) / "music-search"
            else:
                config_dir = Path.home() / ".config" / "music-search"
        else:
            config_dir = Path(config_dir)

        self.config_dir = config_dir
        self.config_file = config_dir / "config.json"
        self._config: dict[str, Any] = {}
        self._load()

    def _load(self) -> None:
        """Load configuration from disk or create with defaults."""
        if self.config_file.exists():
            try:
                with open(self.config_file, "r", encoding="utf-8") as f:
                    self._config = json.load(f)
            except (json.JSONDecodeError, IOError):
                self._config = dict(self.DEFAULT_CONFIG)
        else:
            self._config = dict(self.DEFAULT_CONFIG)
            self._ensure_dir()
            self.save()

    def _ensure_dir(self) -> None:
        """Ensure config directory exists."""
        self.config_dir.mkdir(parents=True, exist_ok=True)

    def save(self) -> None:
        """Save current configuration to disk."""
        self._ensure_dir()
        with open(self.config_file, "w", encoding="utf-8") as f:
            json.dump(self._config, f, indent=2)

    def get(self, key: str, default: Any | None = None) -> Any:
        """Get configuration value.

        Args:
            key: Configuration key
            default: Default value if key not found

        Returns:
            Configuration value or default
        """
        return self._config.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """Set configuration value and save.

        Args:
            key: Configuration key
            value: Value to set
        """
        self._config[key] = value
        self.save()

    def list_all(self) -> dict[str, Any]:
        """Return all configuration values.

        Returns:
            Dictionary of all config key-value pairs
        """
        return dict(self._config)

    def __getitem__(self, key: str) -> Any:
        """Allow dict-style access: config['key']."""
        return self._config[key]

    def __setitem__(self, key: str, value: Any) -> None:
        """Allow dict-style assignment: config['key'] = value."""
        self.set(key, value)

    def __contains__(self, key: str) -> bool:
        """Allow 'in' operator: 'key' in config."""
        return key in self._config
