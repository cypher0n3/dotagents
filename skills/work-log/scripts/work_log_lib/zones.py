"""The root's time zone: IANA names, their CLDR BCP 47 codes, the host's zone, and timestamps.

Spec: docs/specs/work-log.md, Time Zone and Zone Codes.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date as Date, datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import yaml_lite
from .errors import WorkLogError

TABLE_PATH = Path(__file__).resolve().parents[2] / "assets" / "timezone-codes.yaml"
LOCALTIME = Path("/etc/localtime")
_ZONEINFO = "zoneinfo/"
CODE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class Codes:
    """The table of CLDR time zone codes: the CLDR release and a map from each IANA name to its code."""

    version: str
    zones: Mapping[str, str]
    path: Path

    def canonical(self, name: str) -> str:
        """Return name as the table spells it, matching case-insensitively, or raise WorkLogError."""
        if name in self.zones:
            return name
        matches = [zone for zone in self.zones if zone.casefold() == name.casefold()]
        if len(matches) == 1:
            return matches[0]
        raise WorkLogError(f"time zone {name!r} is not in {self.path} (CLDR {self.version}); use an IANA name such "
                           "as America/New_York, or refresh the table with refresh_timezone_codes.py")

    def code(self, name: str) -> str:
        """Return the lowercase code of an IANA name in the table, or raise WorkLogError."""
        return self.zones[self.canonical(name)]


def load_codes(path: Path = TABLE_PATH) -> Codes:
    """Read the code table at path; raise WorkLogError when it is missing or malformed."""
    try:
        data = yaml_lite.load(path)
    except (OSError, yaml_lite.YamlLiteError) as error:
        raise WorkLogError(f"cannot read the time zone code table {path}: {error}") from error
    zones = data.get("zones") if isinstance(data, dict) else None
    if not isinstance(zones, dict) or not isinstance(data.get("cldr_version"), str):
        raise WorkLogError(f"{path} must hold cldr_version and a zones map")
    for name, code in zones.items():
        check_code(str(name), str(code), path)
    return Codes(data["cldr_version"], {str(name): str(code) for name, code in zones.items()}, path)


def check_code(name: str, code: str, path: Path) -> None:
    """Raise WorkLogError unless code is lowercase letters and digits, the form a month folder suffix takes."""
    if not CODE.fullmatch(code):
        raise WorkLogError(f"{path}: {name} has an invalid code {code!r}; a code is lowercase letters and digits")


def zone_info(name: str) -> ZoneInfo:
    """Return the zone named name, or raise WorkLogError when it is not a known IANA zone."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as error:
        raise WorkLogError(f"unknown time zone {name!r}: use an IANA name such as America/New_York") from error


def known(name: str) -> bool:
    """Return whether name is a known IANA zone."""
    try:
        zone_info(name)
    except WorkLogError:
        return False
    return True


def host_zone(env: Mapping[str, str], localtime: Path | None = None) -> str | None:
    """Return the host's default zone: $TZ when it names a zone, else where /etc/localtime points, else None."""
    named = env.get("TZ", "").removeprefix(":")
    if named and not named.startswith("/") and known(named):
        return named
    try:
        target = str((localtime or LOCALTIME).resolve(strict=True))
    except OSError:
        return None
    if _ZONEINFO not in target:
        return None
    name = target.rsplit(_ZONEINFO, 1)[1]
    return name if known(name) else None


def timestamp(moment: datetime, zone: str) -> str:
    """Return moment in zone as YYYY-MM-DDTHH:MM:SS+HH:MM."""
    return moment.astimezone(zone_info(zone)).replace(microsecond=0).isoformat()


def utc_timestamp(moment: datetime) -> str:
    """Return moment in UTC as YYYY-MM-DDTHH:MM:SSZ."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def at_time(date: str, clock: str, zone: str) -> str:
    """Return date at the HH:MM clock time in zone as YYYY-MM-DDTHH:MM:SS+HH:MM."""
    return datetime.combine(Date.fromisoformat(date), time.fromisoformat(clock), zone_info(zone)).isoformat()


def today(moment: datetime, zone: str) -> str:
    """Return the date of moment in zone as YYYY-MM-DD."""
    return moment.astimezone(zone_info(zone)).date().isoformat()
