"""Run guarded, local-only updates for the Raspberry Pi systemd deployment."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
import subprocess
import sys
from threading import Event, Lock, Thread
from typing import Any, Callable, cast


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_UNSET = object()
AUTOMATIC_CHECK_INITIAL_DELAY_SECONDS = 60
DEFAULT_CHECK_INTERVAL_MINUTES = 15
MIN_CHECK_INTERVAL_MINUTES = 1
MAX_CHECK_INTERVAL_MINUTES = 1440


class SoftwareUpdater:
    """Inspect versions and fast-forward the public main branch on request."""

    def __init__(self, repository_root: Path = REPOSITORY_ROOT):
        self.root = repository_root
        self._lock = Lock()
        self._periodic_wakeup = Event()
        self._thread: Thread | None = None
        self._restart_callback: Callable[[], None] | None = None
        self.restart_requested = False
        self._status_path = self.root / "data" / "sullairlink-update-status.json"
        self._installed_path = self.root / "data" / "sullairlink-installed-commit"
        self._status: dict[str, Any] = self._load_status()
        self._restart_policy = self._read_restart_policy()
        self._installed_version = self._commit_info("HEAD")
        self._installed_at = self._read_installed_at()
        self._working_tree_dirty = self._is_working_tree_dirty()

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
        self._start_periodic_checks()

    def set_restart_callback(self, callback: Callable[[], None]) -> None:
        self._restart_callback = callback

    def _start_periodic_checks(self) -> None:
        if not self.supported:
            return
        Thread(
            target=self._periodic_check_loop,
            name="sullairlink-periodic-update-check",
            daemon=True,
        ).start()

    def _periodic_check_loop(self) -> None:
        delay = AUTOMATIC_CHECK_INITIAL_DELAY_SECONDS
        first_check = True
        while True:
            # Keep GitHub access off the web request and collector threads.
            if self._periodic_wakeup.wait(delay):
                self._periodic_wakeup.clear()
                if not first_check:
                    delay = self._check_interval_seconds()
                continue
            first_check = False
            try:
                self.start("check")
            except ValueError:
                return
            delay = self._check_interval_seconds()

    def _check_interval_seconds(self) -> int:
        with self._lock:
            minutes = self._status.get(
                "check_interval_minutes", DEFAULT_CHECK_INTERVAL_MINUTES
            )
        if isinstance(minutes, bool) or not isinstance(minutes, int):
            minutes = DEFAULT_CHECK_INTERVAL_MINUTES
        return minutes * 60

    def _git(self, args: list[str], *, timeout: int = 15) -> subprocess.CompletedProcess[str] | None:
        try:
            return subprocess.run(
                ["git", *args], cwd=self.root, capture_output=True,
                text=True, timeout=timeout, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

    def _commit_info(self, revision: str) -> dict[str, str] | None:
        result = self._git(
            ["show", "-s", "--format=%H%x00%s%x00%cI", revision]
        )
        if result is None or result.returncode != 0:
            return None
        parts = result.stdout.rstrip("\r\n").split("\x00", 2)
        if len(parts) != 3:
            return None
        commit, title, committed_at = parts
        return {"commit": commit[:7], "title": title, "date": committed_at}

    def _is_working_tree_dirty(self) -> bool:
        result = self._git(["status", "--porcelain"])
        return bool(result and result.returncode == 0 and result.stdout.strip())

    def _read_installed_at(self) -> str | None:
        """Read the Pi installation time for the currently checked-out commit."""

        if not self._installed_version:
            return None
        try:
            raw = self._installed_path.read_text(encoding="utf-8").strip()
        except OSError:
            return None

        try:
            parsed: object = json.loads(raw)
        except json.JSONDecodeError:
            parsed = None

        if isinstance(parsed, dict):
            record = cast(dict[str, Any], parsed)
            if record.get("commit") != self._installed_version["commit"]:
                return None
            installed_at = record.get("installed_at")
            return installed_at if isinstance(installed_at, str) else None

        # Older updater releases stored only the commit hash. The marker's
        # modification time was written after pip completed, so it is a usable
        # installation timestamp when it matches the running version.
        if raw == self._installed_version["commit"]:
            try:
                return datetime.fromtimestamp(
                    self._installed_path.stat().st_mtime
                ).astimezone().isoformat(timespec="seconds")
            except OSError:
                return None
        return None

    def _installed_version_payload(self) -> dict[str, str | None] | None:
        if not self._installed_version:
            return None
        return {**self._installed_version, "installed_at": self._installed_at}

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

    def _load_status(self) -> dict[str, Any]:
        try:
            parsed: object = json.loads(self._status_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                status = cast(dict[str, Any], parsed)
            else:
                status = None
            if status is not None and isinstance(status.get("state"), str):
                available = status.get("available_version")
                return {
                    "state": status.get("state", "idle"),
                    "stage": status.get("stage", ""),
                    "message": status.get("message", ""),
                    "detail": status.get("detail", ""),
                    "commit": status.get("commit", ""),
                    "available_version": available if isinstance(available, dict) else None,
                    "last_checked_at": status.get("last_checked_at"),
                    "auto_install_enabled": status.get("auto_install_enabled") is True,
                    "check_interval_minutes": self._validated_check_interval(
                        status.get("check_interval_minutes")
                    ),
                }
        except (OSError, json.JSONDecodeError):
            pass
        return {
            "state": "idle", "stage": "", "message": "", "detail": "",
            "commit": "", "available_version": None, "last_checked_at": None,
            "auto_install_enabled": False,
            "check_interval_minutes": DEFAULT_CHECK_INTERVAL_MINUTES,
        }

    @staticmethod
    def _validated_check_interval(value: object) -> int:
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or value < MIN_CHECK_INTERVAL_MINUTES
            or value > MAX_CHECK_INTERVAL_MINUTES
        ):
            return DEFAULT_CHECK_INTERVAL_MINUTES
        return value

    def _set_status(
        self,
        state: str,
        message: str,
        *,
        stage: str = "",
        detail: str = "",
        commit: str = "",
        available_version: dict[str, str] | None | object = _UNSET,
        last_checked_at: str | None | object = _UNSET,
    ) -> None:
        with self._lock:
            status: dict[str, Any] = {
                **self._status,
                "state": state,
                "stage": stage,
                "message": message,
                "detail": detail[-2000:],
                "commit": commit,
            }
            if available_version is not _UNSET:
                status["available_version"] = available_version
            if last_checked_at is not _UNSET:
                status["last_checked_at"] = last_checked_at
            self._status = status
            self._status_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = self._status_path.with_suffix(".tmp")
            temporary_path.write_text(json.dumps(status), encoding="utf-8")
            temporary_path.replace(self._status_path)

    def set_auto_install(self, enabled: bool) -> dict[str, object]:
        if not isinstance(enabled, bool):
            raise ValueError("auto_install_enabled must be boolean")
        if not self.supported:
            raise ValueError(self.unavailable_reason)
        with self._lock:
            status: dict[str, Any] = {**self._status, "auto_install_enabled": enabled}
            self._status = status
            self._status_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = self._status_path.with_suffix(".tmp")
            temporary_path.write_text(json.dumps(status), encoding="utf-8")
            temporary_path.replace(self._status_path)
        return self.snapshot()

    def set_check_interval_minutes(self, minutes: int) -> dict[str, object]:
        if isinstance(minutes, bool) or not isinstance(minutes, int):
            raise ValueError("check_interval_minutes must be a whole number")
        if not MIN_CHECK_INTERVAL_MINUTES <= minutes <= MAX_CHECK_INTERVAL_MINUTES:
            raise ValueError(
                f"check_interval_minutes must be between {MIN_CHECK_INTERVAL_MINUTES} "
                f"and {MAX_CHECK_INTERVAL_MINUTES}"
            )
        if not self.supported:
            raise ValueError(self.unavailable_reason)
        with self._lock:
            status: dict[str, Any] = {
                **self._status,
                "check_interval_minutes": minutes,
            }
            self._status = status
            self._status_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = self._status_path.with_suffix(".tmp")
            temporary_path.write_text(json.dumps(status), encoding="utf-8")
            temporary_path.replace(self._status_path)
            self._periodic_wakeup.set()
        return self.snapshot()

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                **self._status,
                "installed_version": self._installed_version_payload(),
                "working_tree_dirty": self._working_tree_dirty,
                "supported": self.supported,
                "reason": self.unavailable_reason,
            }

    def start(self, action: str = "check") -> dict[str, object]:
        if not self.supported:
            raise ValueError(self.unavailable_reason)
        if action not in {"check", "install"}:
            raise ValueError("Action must be 'check' or 'install'.")
        with self._lock:
            if self._thread and self._thread.is_alive():
                return {
                    **self._status,
                    "installed_version": self._installed_version_payload(),
                    "working_tree_dirty": self._working_tree_dirty,
                    "supported": self.supported,
                    "reason": self.unavailable_reason,
                }
            state = "checking" if action == "check" else "updating"
            message = "Checking GitHub for updates…" if action == "check" else "Preparing installation…"
            status: dict[str, Any] = {
                **self._status,
                "state": state,
                "stage": "GitHub" if action == "check" else "Checking local files…",
                "message": message,
                "detail": "",
                "commit": "",
                "available_version": None if action == "check" else self._status.get("available_version"),
            }
            self._status = status
            self._status_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = self._status_path.with_suffix(".tmp")
            temporary_path.write_text(json.dumps(self._status), encoding="utf-8")
            temporary_path.replace(self._status_path)
            self._thread = Thread(
                target=self._run_action,
                args=(action,),
                name="sullairlink-update",
                daemon=True,
            )
            self._thread.start()
            return {
                **self._status,
                "installed_version": self._installed_version_payload(),
                "working_tree_dirty": self._working_tree_dirty,
                "supported": self.supported,
                "reason": self.unavailable_reason,
            }

    def _command(self, args: list[str], *, stage: str, timeout: int, action: str) -> str:
        state = "checking" if action == "check" else "updating"
        self._set_status(state, stage, stage=stage)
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

    def _restore_failed_update(self, previous_commit: str, merged_commit: str) -> str | None:
        """Restore the clean pre-update checkout after a failed install step."""

        current = self._git(["rev-parse", "HEAD"])
        status = self._git(["status", "--porcelain"])
        if current is None or current.returncode != 0:
            return "Could not verify the checkout before recovery."
        if current.stdout.strip() != merged_commit:
            return "The checkout moved during recovery; it was left untouched."
        if status is None or status.returncode != 0 or status.stdout.strip():
            return "The working tree changed during recovery; it was left untouched."

        reset = self._git(["reset", "--hard", previous_commit], timeout=60)
        if reset is None or reset.returncode != 0:
            detail = "" if reset is None else (reset.stderr or reset.stdout).strip()
            return f"Could not restore the previous source revision. {detail}".strip()

        try:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "install", "."],
                cwd=self.root,
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"Previous source was restored, but its Python package could not be reinstalled: {error}"
        if result.returncode != 0:
            detail = "\n".join((result.stdout + "\n" + result.stderr).splitlines()[-12:]).strip()
            return f"Previous source was restored, but its Python package could not be reinstalled. {detail}".strip()
        return None

    def _run_action(self, action: str) -> None:
        previous_commit: str | None = None
        merged_commit: str | None = None
        previous_installed_version = self._installed_version
        previous_installed_at = self._installed_at
        try:
            if not (self.root / "pyproject.toml").is_file():
                raise RuntimeError("The SullairLink project folder could not be found.")
            branch = self._command(
                ["git", "branch", "--show-current"], stage="Checking project branch…",
                timeout=15, action=action,
            )
            if branch != "main":
                raise RuntimeError(f"Expected the main branch, but this folder is on '{branch}'.")
            dirty = self._command(
                ["git", "status", "--porcelain"], stage="Checking local files…",
                timeout=15, action=action,
            )
            if dirty:
                raise RuntimeError(
                    "Local project files have changed. Automatic update stopped to preserve them. "
                    "Ask for help before updating."
                )

            previous_commit = self._command(
                ["git", "rev-parse", "HEAD"], stage="Recording the current version…",
                timeout=15, action=action,
            )

            self._command(
                ["git", "fetch", "--quiet", "origin", "main"],
                stage="Checking GitHub for updates…", timeout=180, action=action,
            )
            counts = self._command(
                ["git", "rev-list", "--left-right", "--count", "HEAD...origin/main"],
                stage="Comparing versions…", timeout=15, action=action,
            )
            ahead, behind = (int(value) for value in counts.split())
            if ahead:
                raise RuntimeError(
                    "This Pi has local commits that are not on GitHub. Automatic update stopped "
                    "to avoid replacing them."
                )
            available_version = self._commit_info("origin/main")
            if not available_version:
                raise RuntimeError("Could not read the latest GitHub commit details.")
            last_checked_at = datetime.now().astimezone().isoformat(timespec="seconds")
            self._set_status(
                self._status["state"],
                self._status["message"],
                stage=self._status["stage"],
                detail=self._status["detail"],
                commit=self._status["commit"],
                last_checked_at=last_checked_at,
            )

            if action == "check":
                if behind:
                    self._set_status(
                        "available",
                        "An update is available. Review the version below, then install it when ready.",
                        available_version=available_version,
                        last_checked_at=last_checked_at,
                    )
                    if self._status.get("auto_install_enabled") is True:
                        self._run_action("install")
                else:
                    self._set_status(
                        "up_to_date",
                        "SullairLink is already up to date.",
                        commit=available_version["commit"],
                        available_version=available_version,
                        last_checked_at=last_checked_at,
                    )
                return

            if not behind:
                self._set_status(
                    "up_to_date",
                    "SullairLink is already up to date.",
                    commit=available_version["commit"],
                    available_version=available_version,
                    last_checked_at=last_checked_at,
                )
                return

            self._command(
                ["git", "cat-file", "-e", "origin/main:src/sullairlink/web/dist/index.html"],
                stage="Verifying dashboard files…", timeout=15, action=action,
            )

            self._command(
                ["git", "merge", "--ff-only", "origin/main"],
                stage="Downloading the latest SullairLink…", timeout=120, action=action,
            )
            merged_commit = self._command(
                ["git", "rev-parse", "HEAD"], stage="Recording the downloaded version…",
                timeout=15, action=action,
            )
            self._installed_version = self._commit_info("HEAD")
            self._installed_at = self._read_installed_at()
            self._command(
                [sys.executable, "-m", "pip", "install", "."],
                stage="Installing the Python update…", timeout=600, action=action,
            )
            if not (self.root / "src" / "sullairlink" / "web" / "dist" / "index.html").is_file():
                raise RuntimeError("The downloaded version is missing its built dashboard files.")

            self._installed_path.parent.mkdir(parents=True, exist_ok=True)
            marker_temp = self._installed_path.with_suffix(".tmp")
            self._installed_at = datetime.now().astimezone().isoformat(timespec="seconds")
            marker_temp.write_text(
                json.dumps({
                    "commit": available_version["commit"],
                    "installed_at": self._installed_at,
                }),
                encoding="utf-8",
            )
            marker_temp.replace(self._installed_path)
            self._set_status(
                "restarting",
                "Update installed. Restarting the dashboard now…",
                stage="Restarting SullairLink…",
                commit=available_version["commit"],
                available_version=available_version,
                last_checked_at=last_checked_at,
            )
            self.restart_requested = True
            if self._restart_callback:
                self._restart_callback()
        except Exception as error:
            recovery_error = None
            if previous_commit and merged_commit:
                recovery_error = self._restore_failed_update(previous_commit, merged_commit)
                if recovery_error is None:
                    self._installed_version = previous_installed_version
                    self._installed_at = previous_installed_at
            detail = str(error)
            if previous_commit and merged_commit:
                if recovery_error is None:
                    detail += "\nThe previous source and Python package were restored."
                else:
                    detail += f"\nAutomatic recovery issue: {recovery_error}"
            self._set_status(
                "error",
                "Could not check GitHub for updates." if action == "check" else "Update did not finish.",
                stage="Update stopped",
                detail=detail,
            )
