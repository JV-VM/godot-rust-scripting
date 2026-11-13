"""Prepared APK identity must be verified before touching the device."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from android_device_campaign import load_prepared,phase_device
class PreparedApks(unittest.TestCase):
    def fixture(self,root):
        rows=[]
        for mode in ['debug','release']:
            name='physical-'+mode+'/validation.apk';file=root/name;file.parent.mkdir();file.write_bytes(mode.encode())
            rows.append({'mode':mode,'path':name,'marker':'DEVICE_'+mode+'_123','sha256':hashlib.sha256(file.read_bytes()).hexdigest()})
        ready={'schema':1,'status':'prepared-not-executed','source_sha':'source','archive_sha256':'archive','apks':rows}
        (root/'device-prepared.json').write_text(json.dumps(ready));return ready
    def test_preparation_never_queries_or_mutates_a_device(self):
        with patch('android_device_campaign.subprocess.check_output',side_effect=AssertionError('Unexpected ADB access')):
            self.assertEqual(phase_device(True,None,Path('/sdk')),([],{}))
            with self.assertRaises(ValueError):phase_device(False,None,Path('/sdk'))
    def test_stale_source_or_tampered_apk_cannot_execute(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);self.fixture(root)
            self.assertEqual(len(load_prepared(root,'source','archive')['apks']),2)
            with self.assertRaises(RuntimeError):load_prepared(root,'new-source','archive')
            (root/'physical-release/validation.apk').write_bytes(b'changed')
            with self.assertRaises(RuntimeError):load_prepared(root,'source','archive')
    def test_wrong_path_duplicate_profile_or_unbound_marker_is_rejected(self):
        for mutation in ['path','profile','marker']:
            with tempfile.TemporaryDirectory() as temp:
                root=Path(temp);ready=self.fixture(root)
                if mutation=='path':ready['apks'][0]['path']='physical-release/validation.apk'
                elif mutation=='profile':ready['apks'][0]['mode']='release'
                else:ready['apks'][0]['marker']='some unrelated prior run'
                (root/'device-prepared.json').write_text(json.dumps(ready))
                with self.assertRaises(RuntimeError):load_prepared(root,'source','archive')
if __name__=='__main__':unittest.main()
