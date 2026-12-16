"""Settings for the Odysseus desktop app, stored in %APPDATA%\\OdysseusCompanion."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path


def app_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    d = Path(base) / "OdysseusCompanion"
    d.mkdir(parents=True, exist_ok=True)
    return d


def log_dir() -> Path:
    d = app_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class Config:
    # Where Odysseus is installed (the folder that holds app.py and venv\).
    odysseus_dir: str = r"D:\odysseus"
    port: int = 7000
    # Start Odysseus when this app opens, and open this app at Windows sign-in.
    start_server_on_launch: bool = True
    autostart_at_signin: bool = False
    # Phone access over Tailscale. When on, Odysseus listens on all addresses
    # and tells paired phones to use this machine's Tailscale address.
    phone_access: bool = False
    tailscale_ip: str = ""
    # Custom relay (Cloudflare Worker) for phone access from anywhere.
    relay_enabled: bool = False
    relay_url: str = ""            # e.g. https://odie-relay.<you>.workers.dev
    # Updates
    test_port: int = 7100
    staging_dir: str = ""          # empty = "<odysseus_dir>-update-test"
    nightly_test: bool = True
    auto_apply_passing: bool = False
    skipped_commit: str = ""
    last_good_commit: str = ""     # recorded before every apply, for rollback
    extra: dict = field(default_factory=dict)

    @property
    def staging_path(self) -> Path:
        if self.staging_dir:
            return Path(self.staging_dir)
        live = Path(self.odysseus_dir)
        return live.parent / (live.name + "-update-test")

    @property
    def bind_host(self) -> str:
        return "0.0.0.0" if self.phone_access else "127.0.0.1"

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


CONFIG_FILE = "config.json"


def load() -> Config:
    path = app_dir() / CONFIG_FILE
    cfg = Config()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for k, v in data.items():
                if hasattr(cfg, k):
                    setattr(cfg, k, v)
        except (OSError, ValueError):
            pass
    return cfg


def save(cfg: Config) -> None:
    path = app_dir() / CONFIG_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(cfg), indent=2), encoding="utf-8")
    tmp.replace(path)
