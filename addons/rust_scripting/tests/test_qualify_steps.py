import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from qualify_linux import PREFLIGHT, Steps


def fail():
    raise RuntimeError('probe failed')


class QualificationSteps(unittest.TestCase):
    def test_official_mode_stops_at_the_first_failure(self):
        steps = Steps()
        self.assertEqual(steps.run('a', lambda: 1), 1)
        with self.assertRaisesRegex(RuntimeError, 'probe failed'):
            steps.run('b', fail)
        self.assertFalse(steps.diagnostic)
        self.assertEqual(steps.passed, ['a'])

    def test_keep_going_records_every_failure_and_continues(self):
        steps = Steps(keep_going=True)
        steps.run('a', fail)
        steps.run('b', lambda: None)
        steps.run('c', fail)
        summary = steps.summary()
        self.assertEqual([row['step'] for row in summary['failures']], ['a', 'c'])
        self.assertEqual(summary['passed'], ['b'])
        self.assertEqual(summary['status'], 'blocked')

    def test_a_clean_diagnostic_run_is_still_not_a_qualification(self):
        steps = Steps(keep_going=True)
        steps.run('a', lambda: None)
        summary = steps.summary()
        self.assertEqual((summary['mode'], summary['status']), ('diagnostic', 'diagnostic-pass'))
        self.assertNotIn('qualified', summary.values())

    def test_selection_by_name_or_changed_script_implies_keep_going(self):
        steps = Steps(only={'release-gate'}, changed_scripts={'path_state_smoke.py'})
        self.assertTrue(steps.diagnostic)
        ran = []
        steps.run('release-gate', lambda: ran.append('gate'), script='release_gate_smoke.py')
        steps.run('path-state', lambda: ran.append('path'), script='path_state_smoke.py')
        steps.run('workloads', lambda: ran.append('workloads'), script='workload_campaign.py')
        steps.run('build', lambda: ran.append('build'), always=True)
        self.assertEqual(ran, ['gate', 'path', 'build'])
        self.assertEqual(steps.skipped, ['workloads'])

    def test_preflight_covers_the_probes_that_failed_late(self):
        self.assertTrue({'release-gate', 'path-state', 'iteration', 'native-cpp-consumer'} <= set(PREFLIGHT))


if __name__ == '__main__':
    unittest.main()
