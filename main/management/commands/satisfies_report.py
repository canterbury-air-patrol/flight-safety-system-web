"""
TEST-06: generate a TC-WEB-* traceability report merging @satisfies-tagged
Django tests with `// satisfies: TC-WEB-XXX` comments in the frontend Vitest
suite. The CAP master-plan audit merges this with the Tier-2/Tier-3 collectors
to show which tier the evidence for each TC-WEB-* ID came from.

With --traceability PATH it also runs the Django suite and writes the CAP
interchange format, {"generated", "test_ids": {TC: [{nodeid, outcome}]}},
with each tagged test's real outcome. The claims-only report says which
tests *claim* an ID; only the outcomes say whether the evidence holds, and
the CAP merged coverage report (test-plan tools/coverage_report.py) needs
them. Frontend claims take their file's verdict from a Vitest JSON report
(--vitest-json), or are recorded as not-run without one.
"""

import datetime
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.test.runner import DiscoverRunner

# Matches "// satisfies: TC-WEB-021" or "// satisfies: TC-WEB-020, TC-WEB-021"
FRONTEND_SATISFIES_RE = re.compile(r'satisfies:\s*([\w,\s-]+)')


def _iter_suite(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _iter_suite(item)
        else:
            yield item


class OutcomeRecordingResult(unittest.TextTestResult):
    """A TextTestResult that also records successes, which unittest does not keep."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.successes = []

    def addSuccess(self, test):  # pylint: disable=invalid-name
        super().addSuccess(test)
        self.successes.append(test)


class OutcomeRecordingRunner(DiscoverRunner):
    """DiscoverRunner whose result keeps every test's outcome."""

    def get_resultclass(self):
        return OutcomeRecordingResult


def _test_id(test):
    """The id of a test, or of the test a subTest belongs to."""
    return getattr(test, 'test_case', test).id()


def outcomes_from_result(result):
    """
    Map test id -> CAP outcome from a finished OutcomeRecordingResult.

    A test that appears in no list never ran (an error in setUpClass, say)
    and is left out, so the caller records it as not-run rather than passed.
    A failure in any subTest fails the whole test.
    """
    outcomes = {_test_id(test): 'passed' for test in result.successes}
    outcomes.update({_test_id(test): 'skipped' for test, _reason in result.skipped})
    outcomes.update({_test_id(test): 'xfailed' for test, _tb in result.expectedFailures})
    outcomes.update({_test_id(test): 'xpassed' for test in result.unexpectedSuccesses})
    for test, _tb in result.failures + result.errors:
        outcomes[_test_id(test)] = 'failed'
    return outcomes


def run_django_suite():
    """Run the whole Django suite and return ({test id: outcome}, whether it was successful)."""
    runner = OutcomeRecordingRunner(verbosity=0, interactive=False)
    suite = runner.build_suite()
    runner.setup_test_environment()
    old_config = runner.setup_databases()
    try:
        result = runner.run_suite(suite)
    finally:
        runner.teardown_databases(old_config)
        runner.teardown_test_environment()
    return outcomes_from_result(result), result.wasSuccessful()


def frontend_outcomes(vitest_json):
    """
    Map repo-relative test file -> outcome from a Vitest JSON report.

    The `// satisfies:` comments name a file and line, not a test, so a
    frontend claim takes its whole file's verdict: passed only if every
    test in the file passed. Vitest calls a file "passed" even when some of
    its tests were skipped or todo, so the verdict comes from the tests.
    """
    report = json.loads(Path(vitest_json).read_text(encoding='UTF-8'))
    base = Path(settings.BASE_DIR).resolve()
    outcomes = {}
    for file_result in report.get('testResults', []):
        path = Path(file_result['name']).resolve()
        try:
            relative = str(path.relative_to(base))
        except ValueError:
            continue
        outcomes[relative] = _file_verdict(file_result)
    return outcomes


def _file_verdict(file_result):
    """failed if anything failed, skipped if any test did not run, else passed."""
    statuses = {test.get('status') for test in file_result.get('assertionResults', [])}
    if file_result.get('status') != 'passed' or 'failed' in statuses:
        return 'failed'
    if statuses != {'passed'}:
        return 'skipped'
    return 'passed'


def _write_atomically(path, text):
    """Write via a temporary file renamed into place, so no reader sees half a file."""
    path = Path(path)
    with tempfile.NamedTemporaryFile('w', encoding='UTF-8', dir=path.parent, prefix=f'.{path.name}.', delete=False) as handle:
        handle.write(text)
    os.replace(handle.name, path)


def build_traceability(entries, django_outcomes, file_outcomes):
    """Turn claim entries plus outcomes into the CAP {tc_id: [{nodeid, outcome}]} map."""
    test_ids = {}
    for entry in entries:
        if entry['source'] == 'django':
            # entry['test'] is module.Class.method, which is unittest's id().
            outcome = django_outcomes.get(entry['test'], 'not-run')
        else:
            outcome = file_outcomes.get(entry['test'].rsplit(':', 1)[0], 'not-run')
        test_ids.setdefault(entry['tc_id'], []).append({'nodeid': entry['test'], 'outcome': outcome})
    return dict(sorted(test_ids.items()))


def collect_django_entries():
    """Discover Django tests and pull out every @satisfies-tagged method."""
    suite = DiscoverRunner().build_suite()
    entries = []
    for test in _iter_suite(suite):
        # pylint: disable=protected-access
        method_name = test._testMethodName
        method = getattr(test, method_name, None)
        tc_ids = getattr(method, 'satisfies_tc_ids', None)
        if not tc_ids:
            continue
        test_id = f'{test.__class__.__module__}.{test.__class__.__qualname__}.{method_name}'
        for tc_id in tc_ids:
            entries.append({'tc_id': tc_id, 'source': 'django', 'test': test_id})
    return entries


def collect_frontend_entries():
    """Scan frontend/*.test.ts(x) for the `// satisfies: TC-WEB-XXX` comment convention."""
    entries = []
    frontend_dir = Path(settings.BASE_DIR) / 'frontend'
    for path in sorted(frontend_dir.glob('*.test.ts*')):
        relative = path.relative_to(settings.BASE_DIR)
        for lineno, line in enumerate(path.read_text(encoding='UTF-8').splitlines(), start=1):
            match = FRONTEND_SATISFIES_RE.search(line)
            if not match:
                continue
            for tc_id in (part.strip() for part in match.group(1).split(',')):
                if tc_id:
                    entries.append({'tc_id': tc_id, 'source': 'jest', 'test': f'{relative}:{lineno}'})
    return entries


class Command(BaseCommand):
    """Generate the TC-WEB-* traceability report (TEST-06) from @satisfies-tagged tests."""

    help = 'Generate the TC-WEB-* traceability report (TEST-06) from @satisfies-tagged tests.'

    def add_arguments(self, parser):
        parser.add_argument('--output', default='satisfies-report.json', help='Path to write the JSON report to.')
        parser.add_argument('--traceability', help='Also run the Django suite and write the CAP traceability artifact here.')
        parser.add_argument('--vitest-json', help='Vitest JSON report (vitest run --reporter=json) for frontend outcomes.')

    def handle(self, *args, **options):
        entries = collect_django_entries() + collect_frontend_entries()
        entries.sort(key=lambda e: (e['tc_id'], e['source'], e['test']))

        by_tc_id = {}
        for entry in entries:
            by_tc_id.setdefault(entry['tc_id'], []).append(entry)

        report = {
            'generated_by': 'manage.py satisfies_report',
            'tc_ids_covered': sorted(by_tc_id),
            'entries': entries,
        }

        # Build everything before writing anything, so a crash part-way cannot
        # leave a fresh claims report beside an older run's outcomes.
        payload = None
        suite_ok = True
        if options['traceability']:
            file_outcomes = frontend_outcomes(options['vitest_json']) if options['vitest_json'] else {}
            django_outcomes, suite_ok = run_django_suite()
            test_ids = build_traceability(entries, django_outcomes, file_outcomes)
            payload = {'generated': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'test_ids': test_ids}

        output_path = Path(options['output'])
        _write_atomically(output_path, json.dumps(report, indent=2) + '\n')
        self.stdout.write(self.style.SUCCESS(f'{len(entries)} satisfies entries across {len(by_tc_id)} TC-WEB-* IDs -> {output_path}'))

        if payload is not None:
            trace_path = Path(options['traceability'])
            _write_atomically(trace_path, json.dumps(payload, indent=2) + '\n')
            self.stdout.write(self.style.SUCCESS(f'traceability: {len(payload["test_ids"])} IDs with outcomes -> {trace_path}'))
        if not suite_ok:
            raise CommandError('The Django suite had failures; outcomes were still written.')
