"""Offline readiness checks for complete, incomplete and unsafe OpenProject starts."""

import json
import unittest
from contextlib import nullcontext
from unittest.mock import Mock

from smater_ops.openproject import (
    SeedRepair, SeedState, check_project, mcp_reader, snapshot_reader,
)


NAME = "DER Program Backlog Review"
DEMO = {"id": 1, "name": "Demo project"}
SCRUM = {"id": 2, "name": "Scrum project"}
DER = {"id": 3, "name": NAME, "identifier": "der-backlog-review", "active": True}
PRISTINE = "a" * 64


def page(*rows, **fields):
    return {"success": True, "projects": list(rows), "count": len(rows),
            "total": len(rows), **fields}


def repair(populate, **fields):
    state = dict(isolated=True, failed_before_writes=True, sha256=PRISTINE)
    state.update(fields)
    return SeedRepair(PRISTINE, lambda: nullcontext(SeedState(**state)), populate)


class TestProjectReadiness(unittest.TestCase):
    def test_healthy_but_unseeded_run_28(self):
        read = snapshot_reader(page(SCRUM, DEMO))
        result = check_project(read, NAME, attempts=1)
        self.assertFalse(result.ready)
        self.assertEqual(result.status, "missing")
        self.assertIsNone(result.project_id)

    def test_run_27_nested_mcp_and_pagination(self):
        first = page(DEMO, SCRUM, total=3, has_more=True, next_offset=2)
        last = page(DER, total=3, has_more=False, next_offset=None)
        call = Mock(side_effect=[
            {"status": "PASS", "result": {"structuredContent": first}},
            {"content": [{"type": "text", "text": json.dumps(last)}]},
        ])
        result = check_project(mcp_reader(call), NAME)
        self.assertTrue(result.ready)
        self.assertEqual((result.project_id, result.pages), (3, 2))
        self.assertEqual(call.call_args.args, ("openproject_mcp_list_projects",
                                              {"request": {"offset": 2, "page_size": 100}}))

    def test_api_v3_and_selector(self):
        pages = [{"_embedded": {"elements": [r]}, "offset": i, "total": 2, "count": 1}
                 for i, r in enumerate([DEMO, DER], 1)]
        self.assertEqual(check_project(snapshot_reader(pages), DER["identifier"]).project_id, 3)

    def test_missing_while_seeding_is_retried_before_repair(self):
        read = Mock(side_effect=[TimeoutError(), page(DEMO), page(DEMO, DER)])
        sleep = Mock()
        action = Mock()
        result = check_project(read, NAME, sleep=sleep, repair=repair(action), authorize_restore=True)
        self.assertTrue(result.ready)
        self.assertEqual((result.attempts, sleep.call_count), (3, 2))
        action.assert_not_called()

    def test_failed_mcp_transport_cannot_claim_readiness_or_leak_error(self):
        call = Mock(return_value={"status":"FAIL", "result":{"isError": True,
                    "content":[{"text":"secret detail"}], "structuredContent": page(DER)}})
        result = check_project(mcp_reader(call), NAME)
        self.assertFalse(result.ready)
        self.assertNotIn("secret", repr(result))
        self.assertEqual(call.call_count, 1)

    def test_transient_returned_by_mcp_retries_but_auth_does_not(self):
        for message, expected in [("Remote end closed connection without response", 2),
                                   ("OpenProject unreachable or auth failed", 1),
                                   ("HTTP 401 Unauthorized", 1), ("HTTP 503 busy", 2)]:
            with self.subTest(message=message):
                call = Mock(side_effect=[{"result":{"structuredContent":{
                    "success": False, "projects": [], "error": message}}}, page(DER)])
                report = check_project(mcp_reader(call), NAME, sleep=Mock())
                self.assertEqual(call.call_count, expected)
                self.assertEqual(report.ready, expected == 2)

    def test_truncated_or_duplicate_capture_cannot_establish_readiness(self):
        for fixture in (dict(page(DER), truncated=True), dict(page(DER), compacted=True),
                        [page(DER), page(DER)], [page(DER, total=2), page(DEMO, total=3)]):
            self.assertFalse(check_project(snapshot_reader(fixture), NAME).ready)

    def test_untyped_reader_failure_never_restores(self):
        action = Mock()
        read = Mock(side_effect=RuntimeError("secret detail"))
        report = check_project(read, NAME, repair=repair(action), authorize_restore=True)
        self.assertFalse(report.ready)
        self.assertNotIn("secret", repr(report))
        action.assert_not_called()

    def test_bad_pagination_is_never_a_complete_scan(self):
        for data in (page(DER, total=2, has_more=False), page(DER, total=2, next_offset=1),
                     page(DER, count=2), page(DER, total=2, next_offset=3),
                     [page(DEMO, total=2), page(DEMO, total=2)],
                     page(DER, total=True), page(DER, success=False),
                     page(DER, has_more=True, total=2)):
            with self.subTest(data=data):
                report = check_project(snapshot_reader(data), NAME)
                self.assertFalse(report.ready)
                self.assertNotEqual(report.status, "missing")

    def test_ambiguous_or_inactive_project(self):
        duplicate = [page(DER, total=2), page(dict(DER, id=4), total=2)]
        self.assertEqual(check_project(snapshot_reader(duplicate), NAME).status, "ambiguous")
        inactive = page(dict(DER, active=False))
        self.assertEqual(check_project(snapshot_reader(inactive), NAME).status, "inactive")

    def test_no_restore_without_explicit_authorization_and_clean_state(self):
        for authorize, flags in [(False, {}), (True, {"sha256": "b"*64}),
                                 (True, {"isolated": False}), (True, {"failed_before_writes": False})]:
            with self.subTest(flags=flags):
                action = Mock()
                result = check_project(snapshot_reader(page(DEMO)), NAME, attempts=1,
                                       repair=repair(action, **flags), authorize_restore=authorize)
                self.assertFalse(result.ready)
                self.assertFalse(result.restore_attempted)
                action.assert_not_called()

    def test_recheck_after_lock_prevents_duplicate_seed(self):
        action = Mock()
        read = Mock(side_effect=[page(DEMO), page(DEMO, DER)])
        report = check_project(read, NAME, attempts=1, repair=repair(action), authorize_restore=True)
        self.assertTrue(report.ready)
        action.assert_not_called()

    def test_only_one_official_populate_and_verify(self):
        read = Mock(side_effect=[page(DEMO), page(DEMO), page(DEMO, DER)])
        action = Mock(return_value=True)
        result = check_project(read, NAME, attempts=1, repair=repair(action), authorize_restore=True)
        self.assertTrue(result.ready)
        self.assertTrue(result.restore_attempted)
        action.assert_called_once_with()

    def test_uncertain_populate_is_never_replayed(self):
        for action in [Mock(side_effect=TimeoutError()), Mock(return_value=False), Mock(return_value=True)]:
            plan = repair(action)
            for _ in range(2):
                result = check_project(snapshot_reader(page(DEMO)), NAME, attempts=1,
                                       repair=plan, authorize_restore=True)
                self.assertFalse(result.ready)
            action.assert_called_once_with()

    def test_limits(self):
        for kwargs in [dict(max_pages=0), dict(attempts=-1), dict(delay=-1), dict(attempts=100000)]:
            with self.assertRaises(ValueError):
                check_project(snapshot_reader(page()), NAME, **kwargs)
        report = check_project(snapshot_reader(page(DEMO,total=2)), NAME, max_pages=1)
        self.assertFalse(report.ready)
        self.assertEqual(report.pages, 1)
