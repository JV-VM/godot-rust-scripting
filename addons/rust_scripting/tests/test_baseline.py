"""Durable baselines must fail closed on replacement, wrong version and absence."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import fetch_previous_candidate as baseline


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name) / 'previous.zip'
        buffer = io.BytesIO()
        with ZipFile(buffer, 'w') as archive:
            archive.writestr('addons/rust_scripting/plugin.cfg', '[plugin]\nversion="1.2.3"\n')
        self.contents = buffer.getvalue()
        self.manifest = {'schema': 1, 'repository': 'owner/plugin', 'tag': 'baseline-v1', 'versions': {
            '1.2.3': {'asset': 'previous.zip', 'sha256': hashlib.sha256(self.contents).hexdigest(), 'source_sha': 'abc'}}}
        self.release = {'html_url': 'https://example.invalid/release', 'assets': [{'name': 'previous.zip', 'id': 12}]}

    def test_durable_download_and_provenance_without_workflow_artifacts(self):
        with patch.object(baseline, 'api', return_value=self.release) as api, patch.object(baseline, 'download', return_value=self.contents):
            baseline.fetch(self.manifest, '1.2.3', self.output)
        api.assert_called_once_with('repos/owner/plugin/releases/tags/baseline-v1')
        self.assertEqual(self.output.read_bytes(), self.contents)
        self.assertEqual(json.loads(self.output.with_suffix('.provenance.json').read_text(encoding='utf-8'))['source_sha'], 'abc')

    def test_version_can_pin_its_own_immutable_release_tag(self):
        self.manifest['versions']['1.2.3']['tag']='v1.2.3'
        with patch.object(baseline,'api',return_value=self.release) as api, patch.object(baseline,'download',return_value=self.contents):
            origin=baseline.fetch(self.manifest,'1.2.3',self.output)
        api.assert_called_once_with('repos/owner/plugin/releases/tags/v1.2.3')
        self.assertEqual(origin['release_tag'],'v1.2.3')

    def test_replaced_asset_rejected_without_creating_output(self):
        with patch.object(baseline, 'api', return_value=self.release), patch.object(baseline, 'download', return_value=b'replacement'):
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                baseline.fetch(self.manifest, '1.2.3', self.output)
        self.assertFalse(self.output.exists())

    def test_wrong_version_rejected_even_when_hash_matches(self):
        self.manifest['versions']['other'] = self.manifest['versions']['1.2.3']
        with patch.object(baseline, 'api', return_value=self.release), patch.object(baseline, 'download', return_value=self.contents):
            with self.assertRaisesRegex(ValueError, 'version differs'):
                baseline.fetch(self.manifest, 'other', self.output)
        self.assertFalse(self.output.exists())

    def test_missing_or_unreviewed_baseline_is_not_replaced_by_candidate(self):
        with patch.object(baseline, 'api', return_value={'assets': []}):
            with self.assertRaises(ValueError):baseline.fetch(self.manifest, '1.2.3', self.output)
            with self.assertRaises(ValueError):baseline.fetch(self.manifest, 'unknown', self.output)
        self.assertFalse(self.output.exists())


if __name__ == '__main__':unittest.main()
