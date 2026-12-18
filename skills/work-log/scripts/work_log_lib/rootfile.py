"""The root file <root>/work-log.yaml: the root's one time zone, its creation, change, and repair.

Spec: docs/specs/work-log.md, Time Zone and Root File Repair.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from . import cli_tolerance, locked_file, yaml_lite
from .errors import WorkLogError
from .store import all_day_files
from .zones import Codes, known

ROOT_FILE = "work-log.yaml"
SET_HINT = "run work_log.py timezone NAME with an IANA name such as America/New_York"


@dataclass(frozen=True)
class Root:
    """A work log root folder, its code table, and where its notes go."""

    path: Path
    codes: Codes
    notes: TextIO

    @property
    def file(self) -> Path:
        """Return the root file's path."""
        return self.path / ROOT_FILE

    def zone(self, now: str, *, write: bool) -> str | None:
        """Return the root's zone, repairing a missing or unreadable root file; None when the root is new.

        A reader passes write=False: the repair is reported and the zone used, but nothing is written.
        """
        data = self._read()
        if data is not None:
            return self._checked(data["timezone"])
        if not self.file.exists() and not all_day_files(self.path):
            return None
        return self._repair(now, write)

    def create(self, zone: str, now: str) -> str:
        """Write the root file with zone unless another writer made it first; return the root's zone."""
        self._checked(zone)
        with self._locked():
            data = self._read()
            if data is not None:
                return self._checked(data["timezone"])
            self._write(zone, now)
        return zone

    def change(self, zone: str, now: str) -> None:
        """Set the root's zone under the lock, saving an unreadable root file to the temporary directory first."""
        self._checked(zone)
        with self._locked():
            data = self._read()
            if data is None:
                self._save_original()
            self._write(zone, now if data is None else data.get("created", now))

    def current(self) -> tuple[str | None, bool]:
        """Return the zone the root is in, and whether the root holds anything; nothing is written.

        The zone is the root file's, known or not, else the newest valid day file's, else None.
        """
        data = self._read()
        if data is not None:
            return data["timezone"], True
        if not self.file.exists() and not all_day_files(self.path):
            return None, False
        try:
            return self._zone_from_days()[0], True
        except WorkLogError:
            return None, True

    def _read(self) -> dict[str, Any] | None:
        """Return the root file's data, or None when it is missing or holds no readable zone."""
        try:
            data = yaml_lite.load(self.file)
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError, yaml_lite.YamlLiteError):
            return None
        if not isinstance(data, dict) or not isinstance(data.get("timezone"), str) or not data["timezone"]:
            return None
        return data

    def _checked(self, zone: str) -> str:
        if not known(zone):
            raise WorkLogError(f"{self.file}: unknown time zone {zone!r}; {SET_HINT}")
        self.codes.code(zone)
        return zone

    def _repair(self, now: str, write: bool) -> str:
        """Recreate the root file from the day files, unless another writer has written it since it was read."""
        if not write:
            return self._readable_zone() or self._recreate(now, write=False)
        with self._locked():
            return self._readable_zone() or self._recreate(now, write=True)

    def _readable_zone(self) -> str | None:
        data = self._read()
        return None if data is None else self._checked(data["timezone"])

    def _recreate(self, now: str, write: bool) -> str:
        zone, source = self._zone_from_days()
        if write:
            self._save_original()
            self._write(zone, now)
        cli_tolerance.note_fix(self.notes, f"{'recreated' if write else 'would recreate'} {self.file} with timezone "
                                           f"{zone} from {source}")
        return zone

    def _zone_from_days(self) -> tuple[str, Path]:
        for path in all_day_files(self.path):
            try:
                data = yaml_lite.load(path)
            except (OSError, UnicodeDecodeError, yaml_lite.YamlLiteError):
                continue
            zone = data.get("meta", {}).get("timezone") if isinstance(data, dict) else None
            if isinstance(zone, str) and known(zone) and zone in self.codes.zones:
                return zone, path
        raise WorkLogError(f"{self.file} is missing or unreadable and no day file holds a valid time zone; "
                           f"{SET_HINT}")

    def _save_original(self) -> None:
        """Copy an unreadable root file to the temporary directory before it is replaced."""
        if not self.file.exists():
            return
        handle, copy = tempfile.mkstemp(prefix="work_log-", suffix="-" + ROOT_FILE)
        os.close(handle)
        shutil.copyfile(self.file, copy)
        cli_tolerance.note_fix(self.notes, f"saved the original {self.file} as {copy}; the temporary directory "
                                           "may be cleared, so move the copy to keep it")

    def _locked(self) -> Any:
        try:
            self.path.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise WorkLogError(f"Cannot create {self.path}: {error}") from error
        return locked_file.locked(self.file)

    def _write(self, zone: str, created: str) -> None:
        try:
            locked_file.write_text_atomic(self.file, yaml_lite.dumps({"timezone": zone, "created": created}))
        except OSError as error:
            raise WorkLogError(f"Cannot write {self.file}: {error}") from error
