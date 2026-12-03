#!/usr/bin/env python3
"""Verify readiness policy behavior with the actual candidate and controlled reports."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from qualification_common import Fixture, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    fixture = Fixture(parser.parse_args().output)
    tests = fixture.run('policy-tests', [sys.executable, str(fixture.addon/'tests/test_release_readiness.py'), '-v'])
    checks = {
        'target-execution-and-all-checks': 'test_candidate_requires_target_execution_and_every_check' in tests,
        'reject-stale-or-emulated-platform': 'test_emulator_stale_source_or_missing_profile_cannot_claim_mobile' in tests,
        'stable-requires-verified-evidence-and-independent-human':
            'test_stable_does_not_hide_mandatory_gaps_or_fake_human_acceptance' in tests,
        'reject-corrupt-archive': 'test_cli_rejects_corrupt_or_missing_frozen_policy_with_report' in tests,
    }
    actual_report = fixture.root/'candidate-readiness.json'
    command = [sys.executable, str(fixture.addon/'tools/release_readiness.py'),
               '--source-sha', fixture.provenance['source_sha'], '--archive', str(fixture.archive),
               '--profile', 'linux-x86_64', '--stable', '--output', str(actual_report)]
    completed = subprocess.run(command, text=True, capture_output=True, timeout=90)
    (fixture.root/'candidate-readiness.log').write_text(completed.stdout + completed.stderr, encoding='utf-8')
    decision = json.loads(actual_report.read_text(encoding='utf-8'))
    # Blocked for the reasons that must always hold without reports or approval;
    # not for mandatory gaps, which a complete inventory legitimately has none of.
    failures = decision.get('failures', [])
    checks['real-candidate-without-approval-is-blocked'] = (
        completed.returncode == 1 and decision['status'] == 'blocked' and 'Traceback' not in completed.stderr
        and any(f.startswith('acceptance: independent human/project review missing') for f in failures)
        and 'linux-x86_64: missing or incomplete qualification' in failures
        and 'linux-x86_64: contract evidence must be verified from its proof files' in failures
    )
    if not all(checks.values()):
        raise RuntimeError(f'Release gate regressions: {checks}, {decision}')
    write_json(fixture.root/'result.json', {'status': 'pass', 'provenance': fixture.provenance, 'checks': checks,
        'contract_assertions': [{'id': 'feature.stable-release-gate', 'status': 'pass',
                                 'delivery': 'workflow', 'checks': list(checks)}]})
    print('Release gate verified; the candidate remains blocked for stable promotion')


if __name__ == '__main__':
    main()
