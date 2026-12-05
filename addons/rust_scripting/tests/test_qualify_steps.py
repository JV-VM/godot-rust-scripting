import os
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from qualify_linux import PREFLIGHT, Steps, prepare_workers, retire_native_copies, run_tasks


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


class ParallelTasks(unittest.TestCase):
    def test_single_job_keeps_serial_order_without_workers(self):
        seen = []
        tasks = [(name, None, lambda env, name=name: seen.append((name, env))) for name in 'abc']
        run_tasks(tasks, Steps(), jobs=1)
        self.assertEqual(seen, [('a', {}), ('b', {}), ('c', {})])

    def test_parallel_tasks_hold_exclusive_workers_within_the_job_bound(self):
        workers = [{'GODOT_BIN': f'w{i}'} for i in range(3)]
        lock, active, peak, held = threading.Lock(), [0], [0], set()
        def action(env):
            with lock:
                self.assertNotIn(env['GODOT_BIN'], held)
                held.add(env['GODOT_BIN']); active[0] += 1; peak[0] = max(peak[0], active[0])
            time.sleep(0.05)
            with lock:
                held.discard(env['GODOT_BIN']); active[0] -= 1
        steps = Steps()
        run_tasks([(f't{i}', None, action) for i in range(9)], steps, jobs=3, workers=workers)
        self.assertEqual(peak[0], 3)
        self.assertEqual(sorted(steps.passed), sorted(f't{i}' for i in range(9)))

    def test_parallel_official_mode_still_fails(self):
        def bad(env):
            raise RuntimeError('probe failed')
        with self.assertRaisesRegex(RuntimeError, 'probe failed'):
            run_tasks([('a', None, lambda env: None), ('b', None, bad)], Steps(), jobs=2,
                      workers=[{'GODOT_BIN': 'w0'}, {'GODOT_BIN': 'w1'}])

    def test_parallel_keep_going_records_every_failure(self):
        def bad(env):
            raise RuntimeError('probe failed')
        steps = Steps(keep_going=True)
        run_tasks([('a', None, bad), ('b', None, lambda env: None), ('c', None, bad)], steps, jobs=2,
                  workers=[{'GODOT_BIN': 'w0'}, {'GODOT_BIN': 'w1'}])
        self.assertEqual(sorted(row['step'] for row in steps.failures), ['a', 'c'])

    def test_windows_console_launcher_keeps_its_gui_executable(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / 'Godot'
            home.mkdir()
            console = home / 'Godot_win64_console.exe'
            console.write_bytes(b'launcher')
            (home / 'Godot_win64.exe').write_bytes(b'engine')
            with patch.dict(os.environ, {'GODOT_BIN': str(console)}):
                worker = prepare_workers(Path(temporary) / 'out', 1)[0]
            base = Path(worker['GODOT_BIN']).parent
            self.assertEqual((base / 'Godot_win64.exe').read_bytes(), b'engine')

    def test_workers_share_the_pinned_binary_but_not_editor_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / 'Godot'
            (home / 'editor_data' / 'export_templates').mkdir(parents=True)
            binary = home / 'godot.bin'
            binary.write_bytes(b'pinned')
            (home / '._sc_').touch()
            with patch.dict(os.environ, {'GODOT_BIN': str(binary), 'CARGO_TARGET_DIR': '/cache/target'}):
                workers = prepare_workers(Path(temporary) / 'out', 3)
            # Worker 0 keeps the warm cache; every worker has its own target dir.
            self.assertEqual([w['CARGO_TARGET_DIR'] for w in workers],
                             ['/cache/target', '/cache/target-w1', '/cache/target-w2'])
            self.assertEqual(len({w['GODOT_BIN'] for w in workers}), 3)
            for env in workers:
                copy = Path(env['GODOT_BIN'])
                self.assertEqual(copy.read_bytes(), b'pinned')
                self.assertEqual(copy.stat().st_ino, binary.stat().st_ino)
                self.assertTrue((copy.parent / '._sc_').exists())
                templates = copy.parent / 'editor_data' / 'export_templates'
                self.assertTrue(templates.is_symlink())
                self.assertEqual(templates.resolve(), (home / 'editor_data' / 'export_templates').resolve())
                self.assertEqual(set(env), {'GODOT_BIN', 'CARGO_TARGET_DIR'})




class NativeRetention(unittest.TestCase):
    def test_retires_every_hosts_native_copies_but_keeps_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            case = Path(temporary)
            staged = case / 'project' / 'staged' / 'debug'
            staged.mkdir(parents=True)
            for name in ('lib.so', 'lib.dll', 'lib.pdb', 'lib.dylib'):
                (staged / name).write_bytes(b'native')
            (case / 'result.json').write_text('{}', encoding='utf-8')
            (case / 'project' / 'other.dll').write_bytes(b'not staged')
            retire_native_copies(case)
            self.assertEqual(list(staged.iterdir()), [])
            self.assertTrue((case / 'result.json').exists())
            self.assertTrue((case / 'project' / 'other.dll').exists())
            self.assertIn('lib.pdb', (case / 'native-retention.json').read_text(encoding='utf-8'))


class ContractBookPolicy(unittest.TestCase):
    def setUp(self):
        import json
        self.rules = json.loads((Path(__file__).resolve().parents[1]/'ci/contract-probes.json').read_text(encoding='utf-8'))['contracts']

    def test_every_linux_proven_contract_has_windows_probes(self):
        for key, rule in self.rules.items():
            linux = rule['probes'].get('linux-x86_64')
            if linux:
                with self.subTest(key=key):
                    self.assertEqual(rule['probes']['windows-x86_64'],
                                     ['native-dap' if name == 'iteration' else name for name in linux])

    def test_windows_debug_locals_use_the_lldb_probe_checks(self):
        rule = self.rules['feature.native-debug-locals']
        self.assertEqual(rule['probes']['windows-x86_64'], ['native-dap'])
        self.assertIn('locals', rule['profile_checks']['windows-x86_64'])

    def test_the_book_runner_knows_every_policy_probe(self):
        from qualify_contracts import EXTERNAL_BOOK_PROBES, SERIAL_BOOK_PROBES, required_probes
        from qualify_linux import AUTHORING_PROBES, RENDERED_PROBES
        import re
        source = (Path(__file__).resolve().parents[1]/'tools/qualify_linux.py').read_text(encoding='utf-8')
        contract = set(re.findall(r"\('([\w-]+)', '[\w]+\.py'", source.split('def run_contract_cases', 1)[1].split('def run_probe', 1)[0]))
        known = contract | {n for n, *_ in AUTHORING_PROBES} | {n for n, _ in RENDERED_PROBES} | SERIAL_BOOK_PROBES.keys() | EXTERNAL_BOOK_PROBES
        for profile in ('linux-x86_64', 'windows-x86_64'):
            with self.subTest(profile=profile):
                self.assertEqual(required_probes({'contracts': self.rules}, profile) - known, set())


if __name__ == '__main__':
    unittest.main()
