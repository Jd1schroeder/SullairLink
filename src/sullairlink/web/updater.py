"""Run guarded, local-only updates for the Raspberry Pi systemd deployment."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Lock, Thread
from typing import Callable


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


class SoftwareUpdater:
    """Fast-forward the public main branch, install it, then restart via systemd."""

    def __init__(self, repository_root: Path = REPOSITORY_ROOT):
        self.root = repository_root
        self._lock = Lock()
        self._thread: Thread | None = None
        self._restart_callback: Callable[[], None] | None = None
        self.restart_requested = False
        self._status_path = self.root / "data" / "sullairlink-update-status.json"
        self._installed_path = self.root / "data" / "sullairlink-installed-commit"
        self._status = self._load_status()
        self._restart_policy = self._read_restart_policy()

        if self._status["state"] == "restarting":
            self._set_status(
                "complete",
                "Update installed. SullairLink restarted successfully.",
            )
        elif self._status["state"] in {"checking", "updating"}:
            self._set_status(
                "error",
                "The previous update stopped before it finished. You can try again.",
            )

    def set_restart_callback(self, callback: Callable[[], None]) -> None:
        self._restart_callback = callback

    def _read_restart_policy(self) -> str:
        if not sys.platform.startswith("linux") or not os.environ.get("INVOCATION_ID"):
            return ""
        try:
            result = subprocess.run(
                ["systemctl", "show", "--property=Restart", "--value", "sullairlink.service"],
                cwd=self.root,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return result.stdout.strip() if result.returncode == 0 else ""

    @property
    def supported(self) -> bool:
        return not self.unavailable_reason

    @property
    def unavailable_reason(self) -> str:
        if not sys.platform.startswith("linux") or not os.environ.get("INVOCATION_ID"):
            return "Updates are available only from SullairLink's Raspberry Pi systemd service."
        if self._restart_policy not in {"on-failure", "always"}:
            return "The sullairlink.service must use Restart=on-failure or Restart=always."
        if not (self.root / ".git").exists():
            return "The Git checkout could not be found."
        return ""

    def _load_status(self) -> dict[str, str]:
        try:
            status = json.loads(self._status_path.read_text(encoding="utf-8"))
            if isinstance(status, dict) and isinstance(status.get("state"), str):
                return {
                    "state": status.get("state", "idle"),
                    "stage": status.get("stage", ""),
                    "message": status.get("message", ""),
                    "detail": status.get("detail", ""),
                    "commit": status.get("commit", ""),
                }
        except (OSError, json.JSONDecodeError):
            pass
        return {"state": "idle", "stage": "", "message": "", "detail": "", "commit": ""}

    def _set_status(
        self,
        state: str,
        message: str,
        *,
        stage: str = "",
        detail: str = "",
        commit: str = "",
    ) -> None:
        status = {
            "state": state,
            "stage": stage,
            "message": message,
            "detail": detail[-2000:],
            "commit": commit,
        }
        with self._lock:
            self._status = status
            self._status_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = self._status_path.with_suffix(".tmp")
            temporary_path.write_text(json.dumps(status), encoding="utf-8")
            temporary_path.replace(self._status_path)

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                **self._status,
                "supported": self.supported,
                "reason": self.unavailable_reason,
            }

    def start(self) -> dict[str, object]:
        if not self.supported:
            raise ValueError(self.unavailable_reason)
        with self._lock:
            if self._thread and self._thread.is_alive():
                return {
                    **self._status,
                    "supported": self.supported,
                    "reason": self.unavailable_reason,
                }
            self._status = {
                "state": "checking",
                "stage": "GitHub",
                "message": "Checking GitHub for updates…",
                "detail": "",
                "commit": "",
            }
            self._status_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = self._status_path.with_suffix(".tmp")
            temporary_path.write_text(json.dumps(self._status), encoding="utf-8")
            temporary_path.replace(self._status_path)
            self._thread = Thread(target=self._run_update, name="sullairlink-update", daemon=True)
            self._thread.start()
            return {
                **self._status,
                "supported": self.supported,
                "reason": self.unavailable_reason,
            }

    def _command(self, args: list[str], *, stage: str, timeout: int) -> str:
        self._set_status("updating", stage, stage=stage)
        try:
            result = subprocess.run(
                args,
                cwd=self.root,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(f"{stage} timed out. Leave the Pi powered on and try again.") from error
        except OSError as error:
            raise RuntimeError(f"Could not run {args[0]}: {error}") from error
        if result.returncode != 0:
            detail = "\n".join((result.stdout + "\n" + result.stderr).splitlines()[-12:]).strip()
            raise RuntimeError(f"{stage} failed (exit {result.returncode}).\n{detail}")
        return result.stdout.strip()

    def _run_update(self) -> None:
        try:
            if not (self.root / "pyproject.toml").is_file():
                raise RuntimeError("The SullairLink project folder could not be found.")
            branch = self._command(
                ["git", "branch", "--show-current"], stage="Checking project branch…", timeout=15
            )
            if branch != "main":
                raise RuntimeError(f"Expected the main branch, but this folder is on '{branch}'.")
            dirty = self._command(
                ["git", "status", "--porcelain"], stage="Checking local files…", timeout=15
            )
            if dirty:
                raise RuntimeError(
                    "Local project files have changed. Automatic update stopped to preserve them. "
                    "Ask for help before updating."
                )

            current_commit = self._command(
                ["git", "rev-parse", "HEAD"], stage="Checking current version…", timeout=15
            )
            self._command(
                ["git", "fetch", "--quiet", "origin", "main"],
                stage="Checking GitHub for updates…",
                timeout=180,
            )
            remote_commit = self._command(
                ["git", "rev-parse", "origin/main"], stage="Reading GitHub version…", timeout=15
            )
            counts = self._command(
                ["git", "rev-list", "--left-right", "--count", "HEAD...origin/main"],
                stage="Comparing versions…",
                timeout=15,
            )
            ahead, behind = (int(value) for value in counts.split())
            if ahead:
                raise RuntimeError(
                    "This Pi has local commits that are not on GitHub. Automatic update stopped "
                    "to avoid replacing them."
                )
            if behind:
                self._command(
                    ["git", "merge", "--ff-only", "origin/main"],
                    stage="Downloading the latest SullairLink…",
                    timeout=120,
                )
            current_commit = remote_commit

            installed_commit = ""
            try:
                installed_commit = self._installed_path.read_text(encoding="utf-8").strip()
            except OSError:
                pass
            if not behind and installed_commit == current_commit:
                self._set_status(
                    "up_to_date",
                    "SullairLink is already up to date.",
                    commit=current_commit[:12],
                )
                return

            self._command(
                [sys.executable, "-m", "pip", "install", "."],
                stage="Installing the Python update…",
                timeout=600,
            )
            if not (self.root / "src" / "sullairlink" / "web" / "dist" / "index.html").is_file():
                raise RuntimeError("The downloaded version is missing its built dashboard files.")

            self._installed_path.parent.mkdir(parents=True, exist_ok=True)
            marker_temp = self._installed_path.with_suffix(".tmp")
            marker_temp.write_text(current_commit, encoding="utf-8")
            marker_temp.replace(self._installed_path)
            self._set_status(
                "restarting",
                "Update installed. Restarting the dashboard now…",
                stage="Restarting SullairLink…",
                commit=current_commit[:12],
            )
            self.restart_requested = True
            if self._restart_callback:
                self._restart_callback()
        except Exception as error:
            self._set_status(
                "error",
                "Update did not finish.",
                stage="Update stopped",
                detail=str(error),
            )

