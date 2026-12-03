#!/usr/bin/env python3
"""Verify the Rust language catalogs consumed by Godot's native DocTools."""
import argparse
import difflib
import hashlib
from pathlib import Path
from xml.etree import ElementTree

from qualification_common import Fixture, write_json

CHECKS = {
    'ScriptLanguageExtension._get_name': 'native-doc-rust-language-name',
    'ScriptLanguageExtension._get_public_functions': 'native-doc-function-signatures',
    'ScriptLanguageExtension._get_public_constants': 'native-doc-constant-values',
    'ScriptLanguageExtension._get_public_annotations': 'native-doc-authoring-annotations',
}

# DocTools starts before a SceneTree and its autoloads. Seed one constant in the
# disposable extension at initialization, through the same storage as autoloads.
# The catalog code and DocTools exporter stay untouched.
SEED = '            LANGUAGE.with(|slot| *slot.borrow_mut() = Some(language));'
CONSTANTS = (
    '            language_support::add_constant("RUST_DOC_PROOF_A", 137_i64.to_variant());\n'
    '            language_support::add_constant("RUST_DOC_PROOF_Z", (-41_i64).to_variant());'
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    fixture = Fixture(parser.parse_args().output)
    source = fixture.addon/'rust/src/lib.rs'
    original = source.read_text(encoding='utf-8')
    if original.count(SEED) != 1:
        raise RuntimeError('The catalog fixture needs a unique language initialization point')
    changed = original.replace(SEED, SEED + '\n' + CONSTANTS)
    source.write_text(changed, encoding='utf-8')
    patch = ''.join(difflib.unified_diff(original.splitlines(True), changed.splitlines(True),
                                       'archive/rust/src/lib.rs', 'fixture/rust/src/lib.rs'))
    (fixture.root/'catalog-input.patch').write_text(patch, encoding='utf-8')
    fixture.build()
    docs = fixture.root/'doc-output'
    docs.mkdir()
    output = fixture.run('doctool', [fixture.godot, '--headless', '--path', str(fixture.project),
                                     '--doctool', str(docs)], timeout=120)
    if any(line.startswith(('ERROR:', 'SCRIPT ERROR:')) for line in output.splitlines()):
        raise RuntimeError(output[-6000:])
    document = docs/'doc/classes/@Rust.xml'
    catalog = ElementTree.parse(document).getroot()
    methods = {node.attrib['name']: node for node in catalog.findall('./methods/method')}
    constants = {node.attrib['name']: node.attrib['value'] for node in catalog.findall('./constants/constant')}
    annotations = {node.attrib['name'] for node in catalog.findall('./annotations/annotation')}
    checks = {
        'native-doc-rust-language-name': catalog.attrib.get('name') == '@Rust',
        'native-doc-function-signatures': set(methods) == {'global_constant', 'global_constants', 'thread_context_info'}
            and methods['global_constant'].find('param').attrib == {'index':'0','name':'name','type':'String'}
            and methods['global_constants'].find('return').attrib.get('type') == 'Dictionary',
        'native-doc-constant-values': constants.get('RUST_DOC_PROOF_A') == '137'
            and constants.get('RUST_DOC_PROOF_Z') == '-41',
        'native-doc-authoring-annotations': annotations == {
            'rust_script', 'rust_handlers', 'func', 'signal', 'constant', 'constructor',
            'callback', 'virtual_method', 'owner', 'default', 'export',
        },
    }
    if not all(checks.values()):
        raise RuntimeError(f'Unexpected Rust entries in generated native documentation: {checks}')
    (fixture.root/'rust-catalog.xml').write_bytes(document.read_bytes())
    write_json(fixture.root/'result.json', {'status':'pass','provenance':fixture.provenance,'checks':checks,
        'input_patch_sha256':hashlib.sha256(patch.encode()).hexdigest(),
        'catalog_sha256':hashlib.sha256(document.read_bytes()).hexdigest(),
        'contract_assertions':[{'id':identity,'status':'pass','delivery':'engine',
                                'checks':[check]} for identity, check in CHECKS.items()]})
    print('Godot DocTools exported Rust methods, constants and annotations')


if __name__ == '__main__':
    main()
