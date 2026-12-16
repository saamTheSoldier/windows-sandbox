"""Configuration loading for windows-sandbox."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(os.environ.get("WINVM_HOME", Path(__file__).resolve().parents[2]))
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "sandbox.toml"


@dataclass(frozen=True)
class Config:
    raw: dict = field(repr=False)
    root: Path = PROJECT_ROOT

    # VM
    @property
    def vm_name(self) -> str:
        return os.environ.get("WINVM_NAME", self.raw["vm"]["name"])

    @property
    def uri(self) -> str:
        return os.environ.get("WINVM_URI", self.raw["vm"]["uri"])

    @property
    def vm(self) -> dict:
        return self.raw["vm"]

    @property
    def net(self) -> dict:
        return self.raw["network"]

    @property
    def guest(self) -> dict:
        return self.raw["guest"]

    @property
    def transfer(self) -> dict:
        return self.raw["transfer"]

    @property
    def secrets(self) -> dict:
        return self.raw["secrets"]

    @property
    def pool_path(self) -> Path:
        return Path(self.raw["vm"]["pool_path"])

    @property
    def upload_dir(self) -> Path:
        return (self.root / self.transfer["upload_dir"]).resolve()

    @property
    def download_dir(self) -> Path:
        return (self.root / self.transfer["download_dir"]).resolve()

    @property
    def screenshot_dir(self) -> Path:
        return (self.root / "artifacts" / "screenshots").resolve()

    @property
    def log_dir(self) -> Path:
        return (self.root / "logs").resolve()

    @property
    def backup_dir(self) -> Path:
        return self.pool_path / "backups"

    @property
    def ssh_key(self) -> Path:
        return Path(os.path.expanduser(self.secrets["ssh_key"]))


class ConfigMissingError(FileNotFoundError):
    """The configuration file does not exist."""


def load(path: str | os.PathLike | None = None) -> Config:
    p = Path(path or os.environ.get("WINVM_CONFIG", DEFAULT_CONFIG))
    if not p.is_file():
        hint = (f"create it from the example: cd {PROJECT_ROOT} && cp config/sandbox.example.toml "
                "config/sandbox.toml, then edit it" if p == DEFAULT_CONFIG else "check --config or WINVM_CONFIG")
        raise ConfigMissingError(f"configuration file {p} not found; {hint}")
    with p.open("rb") as f:
        return Config(raw=tomllib.load(f))
