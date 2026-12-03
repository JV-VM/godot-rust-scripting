"""Every text-mode file operation must name UTF-8.

Windows defaults to the ANSI code page (cp1252 on most hosts), which cannot
encode most Unicode and silently mis-decodes UTF-8 written by Godot or by the
user. A Cargo manifest, script or path with non-ASCII text would then fail or be
corrupted on Windows only. This guard keeps the locale default out of the
plug-in, its tools and its qualification probes.
"""
import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
TEXT_METHODS = {'read_text', 'write_text'}
NON_TEXT_OWNERS = {'os', 'zipfile', 'tarfile', 'io', 'webbrowser', 'archive', 'package', 'zf', 'zip', 'bundle'}


def _text_mode(call):
    mode = None
    if len(call.args) >= 2 and isinstance(call.func, ast.Name):
        mode = call.args[1]
    elif call.args and isinstance(call.func, ast.Attribute):
        mode = call.args[0]
    for keyword in call.keywords:
        if keyword.arg == 'mode':
            mode = keyword.value
    if mode is None:
        return True
    if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
        return 'b' not in mode.value
    return False


def unencoded_calls(source):
    found = []
    for call in ast.walk(ast.parse(source)):
        if not isinstance(call, ast.Call):
            continue
        if any(k.arg in ('encoding', None) for k in call.keywords):
            continue
        func = call.func
        if isinstance(func, ast.Attribute) and func.attr in TEXT_METHODS:
            found.append(call.lineno)
        elif isinstance(func, ast.Name) and func.id == 'open' and _text_mode(call):
            found.append(call.lineno)
        elif isinstance(func, ast.Attribute) and func.attr == 'open':
            owner = func.value
            if isinstance(owner, ast.Name) and owner.id in NON_TEXT_OWNERS:
                continue
            if _text_mode(call):
                found.append(call.lineno)
    return found


def python_sources():
    for path in sorted(ROOT.rglob('*.py')):
        relative = path.relative_to(ROOT)
        if any(part.startswith('.') or part in ('__pycache__', 'target') for part in relative.parts):
            continue
        yield path, relative


class TextEncoding(unittest.TestCase):
    def test_text_io_names_utf8(self):
        offenders = [f'{relative.as_posix()}:{line}'
                     for path, relative in python_sources()
                     for line in unencoded_calls(path.read_text(encoding='utf-8'))]
        self.assertEqual(offenders, [], 'text I/O must pass encoding="utf-8"')

    def test_detector_flags_locale_defaults_and_ignores_binary(self):
        source = '\n'.join([
            "p.read_text()",
            "p.write_text('x')",
            "open('f')",
            "p.open('w')",
            "p.read_text(encoding='utf-8')",
            "p.open('rb')",
            "open('f', 'wb')",
            "os.open('d', 0)",
            "archive.open('member')",
        ])
        self.assertEqual(unencoded_calls(source), [1, 2, 3, 4])


if __name__ == '__main__':
    unittest.main()
