#!/usr/bin/env python3
"""Build the per-contract proof book natively for this host's platform profile.

The stable gate requires every mandatory contract to be proven on each declared
profile. This runs exactly the probes the reviewed policy names for the host
profile (linux-x86_64 or windows-x86_64), from the canonical frozen archive,
and writes contract-evidence.json plus its proof files.

The official mode stops at the first failure. --keep-going is diagnostic: it
runs every probe, lists all failures and the coverage those probes would give,
and writes no proof book or proof files.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import sys
from pathlib import Path

ADDON = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ADDON/'tests'))
sys.path.insert(0, str(ADDON/'tools'))
from qualification_common import Fixture, write_json
from qualify_linux import (Steps, collect_contracts, independent_tasks, prepare_workers, probe_task, run_tasks)

# Book probes outside the independent set; they run alone, after it.
SERIAL_BOOK_PROBES = {
    'iteration': ('iteration_smoke.py', [], {'timeout': 1500}),
    'native-dap': ('native_dap_smoke.py', ['--gui'], {'display': True, 'timeout': 1500}),
    'editor-actions-x11': ('editor_actions_smoke.py', ['--gui'], {'display': True}),
}

# Probes run by a separate campaign on the same frozen archive; pass their
# report with --include-report. The book still checks source/archive binding.
EXTERNAL_BOOK_PROBES = {'desktop-campaign'}


def host_profile():
    system = {'linux': 'linux', 'win32': 'windows'}.get(sys.platform)
    arch = {'amd64': 'x86_64', 'x86_64': 'x86_64'}.get(platform.machine().lower())
    if not system or not arch:
        raise SystemExit(f'Unsupported native host for a contract book: {sys.platform}/{platform.machine()}')
    return f'{system}-{arch}'


def required_probes(probes, profile):
    return {name for rule in probes['contracts'].values() for name in rule['probes'].get(profile, [])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--xvfb', help='Optional Xvfb binary (Linux)')
    parser.add_argument('--jobs', type=int, default=1)
    parser.add_argument('--include-report', action='append', default=[], metavar='NAME=PATH',
                        help='Report of an externally run campaign probe (for example desktop-campaign)')
    parser.add_argument('--only', action='append', default=[], metavar='NAME[,NAME]',
                        help='Diagnostic: run only these probes (implies --keep-going)')
    parser.add_argument('--keep-going', action='store_true',
                        help='Diagnostic: run every probe, list all failures; writes no proof book')
    args = parser.parse_args()
    if not os.environ.get('RUST_QUALIFICATION_ARCHIVE') or not re.fullmatch('[0-9a-f]{40}', os.environ.get('GITHUB_SHA', '')):
        parser.error('a contract book requires the canonical archive, its digest and an immutable GITHUB_SHA')
    profile = host_profile()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    workers = None
    if args.jobs > 1:
        workers = prepare_workers(root, args.jobs)
        os.environ.update(workers[0])
    fixture = Fixture(root/'runner')
    source = fixture.root/'canonical-source/addons/rust_scripting'
    probes = json.loads((source/'ci/contract-probes.json').read_text(encoding='utf-8'))
    required = required_probes(probes, profile)
    only = {name for value in args.only for name in value.split(',') if name} or None
    steps = Steps(keep_going=args.keep_going, only=only)
    args.keep_going = steps.diagnostic
    reports = {}
    for item in args.include_report:
        name, _, path = item.partition('=')
        if name not in EXTERNAL_BOOK_PROBES or not path:
            parser.error(f'unsupported external report: {item}')
        (root/name).mkdir()
        text = Path(path).read_text(encoding='utf-8-sig')
        (root/name/'result.json').write_text(text, encoding='utf-8')
        reports[name] = json.loads(text)
    tasks = [task for task in independent_tasks(root, fixture, source, reports, steps, args.xvfb)
             if task[0] in required and steps.selected(task[0], task[1])]
    run_tasks(tasks, steps, args.jobs, workers)
    for name in sorted(required & SERIAL_BOOK_PROBES.keys()):
        if not steps.selected(name):
            continue
        script, extra, options = SERIAL_BOOK_PROBES[name]
        name, script, action = probe_task(root, fixture, source, reports, args.xvfb, name, script, extra, **options)
        steps.run(name, lambda action=action: action({}), script=script)
    known = ({task[0] for task in independent_tasks(root, fixture, source, {}, Steps(), args.xvfb)}
             | SERIAL_BOOK_PROBES.keys() | reports.keys())
    unknown = sorted(required - known)
    if unknown and not args.keep_going:
        raise SystemExit(f'{profile}: policy names probes this runner cannot execute: {unknown}')
    passed = {name for name, report in reports.items() if report.get('status') == 'pass'}
    if args.keep_going:
        from contract_evidence import build
        def load(name):
            return json.loads((source/'ci'/name).read_text(encoding='utf-8'))
        relative = {name: f'{name}/result.json' for name in sorted(passed & required)}
        book, _ = build(root, fixture.provenance['source_sha'], fixture.provenance['archive_sha256'], profile, relative,
                        load('script-contract-matrix.json'), probes, load('release-policy.json'))
        summary = {**steps.summary(), 'profile': profile, 'unknown_probes': unknown,
                   'coverage': book['coverage'], 'missing_contracts': book['missing_contracts'], 'book_errors': book['errors']}
        write_json(root/'diagnostic.json', summary)
        print(json.dumps({k: summary[k] for k in ('status', 'profile', 'coverage', 'unknown_probes')}, indent=2), flush=True)
        print('failures:', [row['step'] for row in summary['failures']], flush=True)
        raise SystemExit(1 if summary['failures'] or unknown else 0)
    proven = collect_contracts(root, fixture, source, passed & required, profile)
    book = json.loads((root/'contract-evidence.json').read_text(encoding='utf-8'))
    print(f'{profile}: {len(proven)} contracts individually validated; book {book["status"]}', flush=True)
    print(json.dumps(book['coverage'], indent=2), flush=True)


if __name__ == '__main__':
    main()
