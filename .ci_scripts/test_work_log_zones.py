#!/usr/bin/env python3
"""Offline tests for the work log's time zone: codes, the root file, zone changes, reading across zones, and repair."""

from __future__ import annotations

import contextlib
import importlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from work_log_test_support import DAY, NOW, SCRIPTS, WorkLogTestCase, yaml_lite, zones
from scratch_env import make_temp_dir

errors = importlib.import_module("work_log_lib.errors")
refresh = importlib.import_module("refresh_timezone_codes")

XML = """<?xml version="1.0" encoding="UTF-8" ?>
<!DOCTYPE ldmlBCP47 SYSTEM "../../common/dtd/ldmlBCP47.dtd">
<ldmlBCP47>
    <keyword>
        <key name="tz" description="Time zone key" alias="timezone">
            <type name="usnyc" description="New York" alias="America/New_York US/Eastern"/>
            <type name="frpar" description="Paris &amp; more" alias="Europe/Paris"/>
            <type name="aqams" description="Gone" deprecated="true" preferred="aqmcm"/>
        </key>
    </keyword>
</ldmlBCP47>
"""
DTD = '<!ATTLIST version cldrVersion CDATA #FIXED "49" >\n'


class CodeTests(unittest.TestCase):
    def test_the_shipped_table_maps_names_and_aliases(self) -> None:
        codes = zones.load_codes()
        self.assertTrue(codes.version)
        self.assertEqual(codes.code("America/New_York"), "usnyc")
        self.assertEqual(codes.code("US/Eastern"), "usnyc")
        self.assertEqual(codes.code("america/new_york"), "usnyc")
        with self.assertRaisesRegex(errors.WorkLogError, "Mars/Olympus"):
            codes.code("Mars/Olympus")

    def test_timestamps_carry_the_zones_offset_through_daylight_saving(self) -> None:
        self.assertEqual(zones.timestamp(NOW, "America/New_York"), "2026-12-17T09:30:00-05:00")
        summer = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(zones.timestamp(summer, "America/New_York"), "2026-07-01T08:00:00-04:00")

    def test_host_zone_reads_tz_then_localtime(self) -> None:
        with contextlib.ExitStack() as stack:
            base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            target = base / "usr" / "share" / "zoneinfo" / "Europe" / "Paris"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"")
            link = base / "localtime"
            link.symlink_to(target)
            self.assertEqual(zones.host_zone({"TZ": ":America/New_York"}, link), "America/New_York")
            self.assertEqual(zones.host_zone({"TZ": "Not/AZone"}, link), "Europe/Paris")
            self.assertEqual(zones.host_zone({}, link), "Europe/Paris")
            self.assertIsNone(zones.host_zone({}, base / "missing"))
            self.assertIsNone(zones.host_zone({}, target.parent))

    def test_a_zone_lookup_os_error_is_an_unknown_zone(self) -> None:
        # Python 3.13's tzdata fallback opens a directory key such as "Europe" and raises IsADirectoryError.
        with mock.patch.object(zones, "ZoneInfo", side_effect=IsADirectoryError(21, "Is a directory")):
            self.assertFalse(zones.known("Europe"))
            with self.assertRaises(zones.WorkLogError):
                zones.zone_info("Europe")


class RefreshTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = make_temp_dir(self)
        self.xml = self.base / "common" / "bcp47" / "timezone.xml"
        self.xml.parent.mkdir(parents=True)
        self.xml.write_text(XML, encoding="utf-8")
        (self.base / "common" / "dtd").mkdir()
        (self.base / "common" / "dtd" / "ldmlBCP47.dtd").write_text(DTD, encoding="utf-8")
        self.table = self.base / "timezone-codes.yaml"

    def run_refresh(self, *argv: str) -> tuple[int, str]:
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = refresh.main([*argv], table=self.table)
        return code, err.getvalue()

    def test_the_table_is_built_from_names_and_aliases_with_the_dtds_version(self) -> None:
        self.assertEqual(self.run_refresh(str(self.xml)), (0, ""))
        self.assertEqual(yaml_lite.load(self.table), {"cldr_version": "49", "zones": {
            "America/New_York": "usnyc", "Europe/Paris": "frpar", "US/Eastern": "usnyc"}})
        codes = zones.load_codes(self.table)
        self.assertEqual(codes.code("Europe/Paris"), "frpar")

    def test_a_version_element_wins_and_a_missing_version_is_an_error(self) -> None:
        self.xml.write_text(XML.replace("<ldmlBCP47>", '<ldmlBCP47>\n<cldrVersion version="50"/>'), encoding="utf-8")
        self.run_refresh(str(self.xml))
        self.assertEqual(yaml_lite.load(self.table)["cldr_version"], "50")
        self.xml.write_text(XML, encoding="utf-8")
        (self.base / "common" / "dtd" / "ldmlBCP47.dtd").unlink()
        code, err = self.run_refresh(str(self.xml))
        self.assertEqual(code, 1)
        self.assertIn("cannot find the CLDR version", err)

    def test_conflicting_or_empty_input_is_an_error(self) -> None:
        self.xml.write_text(XML.replace('alias="Europe/Paris"', 'alias="Europe/Paris US/Eastern"'), encoding="utf-8")
        self.assertIn("two codes", self.run_refresh(str(self.xml))[1])
        self.xml.write_text("<ldmlBCP47/>", encoding="utf-8")
        self.assertIn("no time zone types", self.run_refresh(str(self.xml))[1])
        self.assertIn("cannot read", self.run_refresh(str(self.base / "missing.xml"))[1])
        self.assertFalse(self.table.exists())

    def test_codes_must_be_lowercase_letters_and_digits(self) -> None:
        for bad in ("us-nyc", "../up", "us/nyc", ""):
            with self.subTest(code=bad):
                self.xml.write_text(XML.replace('name="frpar"', f'name="{bad}"'), encoding="utf-8")
                code, err = self.run_refresh(str(self.xml))
                self.assertEqual(code, 1)
                self.assertIn("invalid code", err)
                self.assertFalse(self.table.exists())
                self.table.write_text(f'cldr_version: "49"\nzones:\n  Europe/Paris: "{bad}"\n', encoding="utf-8")
                with self.assertRaisesRegex(errors.WorkLogError, "invalid code"):
                    zones.load_codes(self.table)
                self.table.unlink()

    def test_the_shipped_table_matches_the_script_entry(self) -> None:
        self.assertEqual(refresh.zones.TABLE_PATH, SCRIPTS.parent / "assets" / "timezone-codes.yaml")


class TimezoneCommandTests(WorkLogTestCase):
    def test_print_shows_the_root_and_host_zones(self) -> None:
        result = self.ok("timezone")
        self.assertEqual((result["timezone"], result["host_timezone"]), (None, "America/New_York"))
        self.assertFalse(self.root.exists())
        self.add()
        self.assertEqual(self.ok("timezone")["timezone"], "America/New_York")

    def test_a_new_root_takes_a_zone_without_force(self) -> None:
        result = self.ok("timezone", "europe/paris")
        self.assertEqual((result["old_timezone"], result["timezone"]), (None, "Europe/Paris"))
        self.assertEqual(self.add()["file"], str(self.root / "2026-12-frpar" / f"{DAY}.yaml"))

    def test_a_change_needs_force_and_moves_no_file(self) -> None:
        self.add()
        err = self.fails("timezone", "Europe/Paris", message="needs --force")
        self.assertIn("Corrected command: work_log.py timezone Europe/Paris --root", err)
        self.assertEqual(self.ok("timezone", "America/New_York")["timezone"], "America/New_York")
        result = self.ok("timezone", "Europe/Paris", "--force")
        self.assertEqual((result["old_timezone"], result["timezone"]), ("America/New_York", "Europe/Paris"))
        self.assertTrue((self.root / "2026-12-usnyc" / f"{DAY}.yaml").is_file())
        self.assertEqual(yaml_lite.load(self.root / "work-log.yaml")["created"], "2026-12-17T09:30:00-05:00")

    def test_unknown_zones_are_refused(self) -> None:
        self.fails("timezone", "Mars/Olympus", "--force", message="Mars/Olympus")
        self.root.mkdir()
        (self.root / "work-log.yaml").write_text("timezone: Mars/Olympus\n", encoding="utf-8")
        self.fails("add", "x", "--kind", "note", message="unknown time zone 'Mars/Olympus'")
        self.ok("timezone", "America/New_York", "--force")
        self.add()


class AcrossZonesTests(WorkLogTestCase):
    """Paris is six hours ahead of New York, so at 09:30 New York both are on 2026-12-17."""

    def setUp(self) -> None:
        super().setUp()
        self.add("Before")
        self.ok("timezone", "Europe/Paris", "--force")
        self.later = NOW + timedelta(minutes=10)
        self.add("After", now=self.later)

    def test_a_change_starts_a_new_folder_and_a_second_file_for_the_date(self) -> None:
        paris = self.day_file(folder="2026-12-frpar")
        self.assertEqual(paris["meta"]["timezone"], "Europe/Paris")
        self.assertEqual(paris["entries"][0]["created"], "2026-12-17T15:40:00+01:00")
        self.assertEqual(self.day_file()["meta"]["timezone"], "America/New_York")

    def test_list_reads_both_files_in_created_order_with_full_citations(self) -> None:
        result = self.ok("list", now=self.later)
        self.assertEqual(len(result["files"]), 2)
        self.assertEqual([(entry["citation"], entry["timezone"]) for entry in result["entries"]],
                         [(f"{DAY}@usnyc:1", "America/New_York"), (f"{DAY}@frpar:1", "Europe/Paris")])

    def test_an_ambiguous_citation_lists_the_full_forms(self) -> None:
        self.fails("show", f"{DAY}:1", message=f"{DAY}@usnyc:1, {DAY}@frpar:1")
        self.assertEqual(self.ok("show", f"{DAY}@usnyc:1")["entry"]["title"], "Before")

    def test_append_to_an_old_zone_entry_keeps_its_file_and_uses_the_roots_offset(self) -> None:
        self.ok("append", f"{DAY}@usnyc:1", "--text", "Later.", "--agent", "coder", now=self.later)
        self.assertEqual(self.day_file()["entries"][0]["appends"][0]["at"], "2026-12-17T15:40:00+01:00")

    def test_delete_log_of_a_shared_date_needs_the_full_form(self) -> None:
        code, _, err = self.run_cli("delete", "--log", "--force", now=self.later)
        self.assertEqual(code, 1)
        self.assertIn(f"{DAY}@usnyc", err)
        self.ok("delete", "--log", "--date", f"{DAY}@usnyc", "--force", now=self.later)
        self.assertFalse((self.root / "2026-12-usnyc" / f"{DAY}.yaml").exists())

    def test_a_file_in_the_wrong_folder_is_refused(self) -> None:
        (self.root / "2026-12-frpar" / f"{DAY}.yaml").rename(self.root / "2026-12-usnyc" / "x.yaml")
        (self.root / "2026-12-usnyc" / "x.yaml").rename(self.root / "2026-12-usnyc" / "2026-12-18.yaml")
        self.fails("list", "--date", "2026-12-18", message="meta.id 2026-12-17 does not match")


class RootRepairTests(WorkLogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.add()
        self.root_file = self.root / "work-log.yaml"

    def test_a_missing_root_file_is_recreated_from_the_newest_day_file(self) -> None:
        self.root_file.unlink()
        with mock.patch.dict(os.environ, {"TZ": "Europe/Paris"}):
            code, _, err = self.run_cli("list")
            self.assertEqual(code, 0, err)
            self.assertIn("would recreate", err)
            self.assertFalse(self.root_file.exists())
            code, out, err = self.run_cli("add", "Two", "--kind", "note", "--agent", "coder")
        self.assertEqual(code, 0, err)
        day = self.root / "2026-12-usnyc" / f"{DAY}.yaml"
        self.assertIn(f"Note: recreated {self.root_file} with timezone America/New_York from {day}", err)
        self.assertEqual(yaml_lite.load(self.root_file)["timezone"], "America/New_York")
        self.assertIn("2026-12-usnyc", out)

    def test_an_unreadable_root_file_is_copied_then_recreated(self) -> None:
        self.root_file.write_text("timezone: [unclosed\n", encoding="utf-8")
        code, _, err = self.run_cli("add", "Two", "--kind", "note", "--agent", "coder")
        self.assertEqual(code, 0, err)
        self.assertIn("saved the original", err)
        self.assertEqual(yaml_lite.load(self.root_file)["timezone"], "America/New_York")

    def test_no_valid_zone_in_any_day_file_is_an_error(self) -> None:
        self.root_file.unlink()
        day = self.root / "2026-12-usnyc" / f"{DAY}.yaml"
        day.write_text(day.read_text(encoding="utf-8").replace("America/New_York", "Mars/Olympus"),
                       encoding="utf-8")
        self.fails("add", "Two", "--kind", "note", message="no day file holds a valid time zone")


class RepairableRootZoneChangeTests(WorkLogTestCase):
    """A root whose root file is missing or unreadable still has a zone, so changing it needs --force."""

    def setUp(self) -> None:
        super().setUp()
        self.add()
        self.root_file = self.root / "work-log.yaml"

    def check_change(self) -> str:
        self.fails("timezone", "Europe/Paris", message="needs --force")
        code, out, err = self.run_cli("timezone", "Europe/Paris", "--force")
        self.assertEqual(code, 0, err)
        result = yaml_lite.loads(out)
        self.assertEqual((result["old_timezone"], result["timezone"]), ("America/New_York", "Europe/Paris"))
        self.assertEqual(yaml_lite.load(self.root_file)["timezone"], "Europe/Paris")
        return err

    def test_a_missing_root_file(self) -> None:
        self.root_file.unlink()
        self.check_change()

    def test_a_corrupt_root_file_is_saved_before_it_is_replaced(self) -> None:
        self.root_file.write_text("timezone: [unclosed\n", encoding="utf-8")
        err = self.check_change()
        self.assertIn("saved the original", err)
        copy = Path(err.split("saved the original ")[1].split(" as ")[1].split(";")[0])
        self.assertEqual(copy.read_text(encoding="utf-8"), "timezone: [unclosed\n")
        self.assertEqual(copy.parent.parts[-2:], ("agent-tool-repair", "work_log"))
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)

    def test_day_files_without_a_valid_zone_still_need_force(self) -> None:
        self.root_file.unlink()
        day = self.root / "2026-12-usnyc" / f"{DAY}.yaml"
        day.write_text(day.read_text(encoding="utf-8").replace("America/New_York", "Mars/Olympus"), encoding="utf-8")
        self.fails("timezone", "Europe/Paris", message="needs --force")
        self.assertIsNone(self.ok("timezone", "Europe/Paris", "--force")["old_timezone"])


class SubprocessTests(WorkLogTestCase):
    def test_the_entry_point_runs_as_a_script(self) -> None:
        result = subprocess.run([sys.executable, str(SCRIPTS / "work_log.py"), "timezone", "--root", str(self.root)],
                                env={**os.environ, "TZ": "UTC"}, capture_output=True, text=True, check=False,
                                timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("host_timezone: UTC", result.stdout)


if __name__ == "__main__":
    unittest.main()
