"""Config for the local `eura-harness` MCP. Runs on Wahab's / Marcus's machine.

Values come from environment (or a .env next to the repo root). Nothing here is
committed — each dev keeps their own.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv() -> None:
    """Best-effort .env load so Claude Desktop doesn't need env wiring."""
    for candidate in (REPO_ROOT / ".env.harness", REPO_ROOT / "harness" / ".env", REPO_ROOT / ".env"):
        if candidate.exists():
            try:
                from dotenv import load_dotenv

                load_dotenv(candidate, override=False)
            except ImportError:
                for line in candidate.read_text().splitlines():
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            break


_load_dotenv()


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Config:
    instance_id: str
    region: str
    ssh_key: str
    ssh_user: str
    ssh_host: str
    drive_folder_id: str | None
    remote_repo: str
    remote_venv: str
    ssh_binary: str

    @staticmethod
    def load() -> "Config":
        missing = [k for k in ("EURA_EC2_INSTANCE_ID", "EURA_EC2_SSH_KEY") if not os.getenv(k)]
        if missing:
            raise ConfigError(
                f"missing required env: {', '.join(missing)}. "
                "See harness/remote_mcp/README.md for the .env template."
            )
        return Config(
            instance_id=os.environ["EURA_EC2_INSTANCE_ID"],
            region=os.getenv("EURA_EC2_REGION", "us-east-1"),
            ssh_key=os.path.expanduser(os.environ["EURA_EC2_SSH_KEY"]),
            ssh_user=os.getenv("EURA_EC2_USER", "ubuntu"),
            # Host is discovered from EC2 at call time when not pinned, because a
            # non-Elastic public IP changes on every stop/start.
            ssh_host=os.getenv("EURA_EC2_HOST", ""),
            drive_folder_id=os.getenv("EURA_HARNESS_DRIVE_FOLDER_ID"),
            remote_repo=os.getenv("EURA_REMOTE_REPO", "~/eura-repo"),
            remote_venv=os.getenv("EURA_REMOTE_VENV", "~/eura-venv"),
            # Which ssh to shell out to. Empty = resolve from PATH, which is the
            # trap this exists for: a Git Bash shell puts MSYS ssh
            # (C:\Program Files\Git\usr\bin) ahead of Windows OpenSSH, but that
            # directory is NOT on the persisted PATH that Claude Desktop inherits
            # from Explorer. So a developer testing in a terminal and the MCP
            # running under Claude Desktop execute DIFFERENT ssh binaries, and a
            # fix verified in one can fail in the other.
            ssh_binary=os.getenv("EURA_SSH_BINARY", ""),
        )
