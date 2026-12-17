"""
Tests for satisfies_report's traceability mode: outcomes recorded per test,
and frontend claims taking their file's Vitest verdict.
"""

import io
import json
import tempfile
import unittest
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from main.management.commands.satisfies_report import OutcomeRecordingResult, build_traceability, frontend_outcomes, outcomes_from_result


def _inner_case():
    """
    Dummy cases run through OutcomeRecordingResult. Built inside a function
    so test discovery cannot collect them: they fail on purpose.
    """

    class Inner(unittest.TestCase):
        """One case per outcome."""

        def test_pass(self):
            """Passes."""

        def test_fail(self):
            """Fails."""
            self.fail('no')

        def test_error(self):
            """Errors."""
            raise RuntimeError('boom')

        @unittest.skip('not here')
        def test_skip(self):
            """Skipped."""

        @unittest.expectedFailure
        def test_xfail(self):
            """Fails as expected."""
            self.fail('known')

        @unittest.expectedFailure
        def test_xpass(self):
            """Passes despite the marker."""

        def test_subtest_fail(self):
            """One failing subTest fails the test."""
            for value in (1, 2):
                with self.subTest(value=value):
                    self.assertEqual(value, 1)

    return Inner


_INNER_NAMES = ['test_pass', 'test_fail', 'test_error', 'test_skip', 'test_xfail', 'test_xpass', 'test_subtest_fail']


def _run_inner():
    inner = _inner_case()
    suite = unittest.TestSuite(inner(name) for name in _INNER_NAMES)
    result = OutcomeRecordingResult(io.StringIO(), descriptions=False, verbosity=0)
    suite.run(result)
    return outcomes_from_result(result)


class OutcomesFromResultTests(SimpleTestCase):
    """Every unittest outcome maps to the CAP vocabulary."""

    def test_each_outcome_is_recorded_as_itself(self):
        """passed/failed/skipped/xfailed/xpassed, errors counted as failed."""
        outcomes = {test_id.rsplit('.', 1)[1]: outcome for test_id, outcome in _run_inner().items()}
        self.assertEqual(outcomes, {
            'test_pass': 'passed',
            'test_fail': 'failed',
            'test_error': 'failed',
            'test_skip': 'skipped',
            'test_xfail': 'xfailed',
            'test_xpass': 'xpassed',
            'test_subtest_fail': 'failed',
        })

    def test_a_test_that_never_ran_is_absent(self):
        """Absent, so the caller records not-run rather than passed."""
        result = OutcomeRecordingResult(io.StringIO(), descriptions=False, verbosity=0)
        self.assertEqual(outcomes_from_result(result), {})


class BuildTraceabilityTests(SimpleTestCase):
    """Claims plus outcomes become the CAP interchange map."""

    def test_django_and_frontend_claims_take_their_outcomes(self):
        """A Django claim by test id; a frontend claim by its file."""
        entries = [
            {'tc_id': 'TC-WEB-001', 'source': 'django', 'test': 'main.tests.test_views.ViewTests.test_login'},
            {'tc_id': 'TC-WEB-006', 'source': 'jest', 'test': 'frontend/stale.test.tsx:12'},
            {'tc_id': 'TC-WEB-002', 'source': 'django', 'test': 'main.tests.test_views.ViewTests.test_missing'},
        ]
        test_ids = build_traceability(
            entries,
            {'main.tests.test_views.ViewTests.test_login': 'passed'},
            {'frontend/stale.test.tsx': 'failed'})
        self.assertEqual(test_ids, {
            'TC-WEB-001': [{'nodeid': 'main.tests.test_views.ViewTests.test_login', 'outcome': 'passed'}],
            'TC-WEB-002': [{'nodeid': 'main.tests.test_views.ViewTests.test_missing', 'outcome': 'not-run'}],
            'TC-WEB-006': [{'nodeid': 'frontend/stale.test.tsx:12', 'outcome': 'failed'}],
        })


class FrontendOutcomesTests(SimpleTestCase):
    """A Vitest JSON report gives each test file one verdict."""

    def test_file_verdicts_relative_to_the_repo(self):
        """Passed only when the file passed; files outside the repo are ignored."""
        base = Path(settings.BASE_DIR).resolve()
        report = {'testResults': [
            {'name': str(base / 'frontend' / 'a.test.tsx'), 'status': 'passed'},
            {'name': str(base / 'frontend' / 'b.test.ts'), 'status': 'failed'},
            {'name': '/elsewhere/c.test.ts', 'status': 'passed'},
        ]}
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='UTF-8') as handle:
            json.dump(report, handle)
        try:
            self.assertEqual(frontend_outcomes(handle.name),
                             {'frontend/a.test.tsx': 'passed', 'frontend/b.test.ts': 'failed'})
        finally:
            Path(handle.name).unlink()
