# TEST-07: the traceability report says which tests claim an ID, not whether they pass

Filed 2026-12-17 from `CAP/test-plan/todo/merged-traceability-report.md`
(safety-evidence-gaps defect 5).

**Status: Resolved 2026-12-17** on branch `feature/traceability-outcomes`.

## Summary

`manage.py satisfies_report` (TEST-06) writes `{tc_ids_covered, entries}`:
which Django tests and frontend files *claim* each ID. Every other CAP repo
emits the interchange format, `{"generated", "test_ids": {TC: [{nodeid,
outcome}]}}`, which carries each claiming test's outcome. The CAP merged
coverage report needs outcomes to evidence §13.1 criterion 3 ("covered by at
least one *passing* test"), so this repo's evidence couldn't be merged.

## Resolution

`satisfies_report --traceability PATH [--vitest-json PATH]` runs the Django
suite with a result class that records successes as well as failures, and
writes the interchange format. A tagged test that never ran (an error in
`setUpClass`, say) is recorded as `not-run`, not `passed`. Frontend claims
take their file's verdict from `vitest run --reporter=json`, or `not-run`
without one. The default output and the CI step are unchanged.

First run, 2026-12-17: 19 claims across 15 IDs, all passed.
