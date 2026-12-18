"""
Tests for satisfies_report's traceability mode: outcomes recorded per test,
and frontend claims taking their file's Vitest verdict.
"""

import io
import json
import shutil
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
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


def _vitest_file(name, status, *test_statuses):
    return {'name': name, 'status': status, 'assertionResults': [{'status': test_status} for test_status in test_statuses]}


class FrontendOutcomesTests(SimpleTestCase):
    """A Vitest JSON report gives each test file one verdict."""

    def _outcomes(self, report):
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='UTF-8') as handle:
            json.dump(report, handle)
        try:
            return frontend_outcomes(handle.name)
        finally:
            Path(handle.name).unlink()

    def test_file_verdicts_relative_to_the_repo(self):
        """Passed only when every test passed; files outside the repo are ignored."""
        base = Path(settings.BASE_DIR).resolve()
        report = {'testResults': [
            _vitest_file(str(base / 'frontend' / 'a.test.tsx'), 'passed', 'passed', 'passed'),
            _vitest_file(str(base / 'frontend' / 'b.test.ts'), 'failed', 'passed', 'failed'),
            _vitest_file('/elsewhere/c.test.ts', 'passed', 'passed'),
        ]}
        self.assertEqual(self._outcomes(report), {'frontend/a.test.tsx': 'passed', 'frontend/b.test.ts': 'failed'})

    def test_a_file_vitest_calls_passed_is_not_passing_evidence_if_a_test_did_not_run(self):
        """Vitest says "passed" for a file with skipped or todo tests; that is not a pass."""
        base = Path(settings.BASE_DIR).resolve()
        report = {'testResults': [
            _vitest_file(str(base / 'frontend' / 'skip.test.ts'), 'passed', 'passed', 'skipped'),
            _vitest_file(str(base / 'frontend' / 'todo.test.ts'), 'passed', 'passed', 'todo'),
            _vitest_file(str(base / 'frontend' / 'empty.test.ts'), 'passed'),
            _vitest_file(str(base / 'frontend' / 'mixed.test.ts'), 'passed', 'skipped', 'failed'),
        ]}
        self.assertEqual(self._outcomes(report), {
            'frontend/skip.test.ts': 'skipped',
            'frontend/todo.test.ts': 'skipped',
            'frontend/empty.test.ts': 'skipped',
            'frontend/mixed.test.ts': 'failed',
        })


_DJANGO_SUITE = 'main.management.commands.satisfies_report.run_django_suite'


class CommandTests(SimpleTestCase):
    """The command's files and exit status in traceability mode."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.output = self.tmp / 'claims.json'
        self.trace = self.tmp / 'trace.json'

    def _call(self):
        call_command('satisfies_report', output=str(self.output), traceability=str(self.trace), stdout=io.StringIO())

    def test_a_failing_suite_still_writes_both_files_then_fails(self):
        """The outcomes are kept, and the caller sees a non-zero exit."""
        with unittest.mock.patch(_DJANGO_SUITE, return_value=({}, False)):
            with self.assertRaises(CommandError):
                self._call()
        self.assertTrue(self.output.exists())
        self.assertIn('test_ids', json.loads(self.trace.read_text(encoding='UTF-8')))

    def test_a_passing_suite_succeeds(self):
        """No error when the suite was successful."""
        with unittest.mock.patch(_DJANGO_SUITE, return_value=({}, True)):
            self._call()
        self.assertTrue(self.trace.exists())

    def test_a_crashed_run_rewrites_neither_file(self):
        """A crash before the outcomes exist leaves the old pair together."""
        self.output.write_text('old claims', encoding='UTF-8')
        self.trace.write_text('old trace', encoding='UTF-8')
        with unittest.mock.patch(_DJANGO_SUITE, side_effect=RuntimeError('crash')):
            with self.assertRaises(RuntimeError):
                self._call()
        self.assertEqual(self.output.read_text(encoding='UTF-8'), 'old claims')
        self.assertEqual(self.trace.read_text(encoding='UTF-8'), 'old trace')
        self.assertEqual(sorted(path.name for path in self.tmp.iterdir()), ['claims.json', 'trace.json'])
