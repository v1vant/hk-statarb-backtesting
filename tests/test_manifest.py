import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from statarb.manifest import create, verify


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'repo'; self.root.mkdir()
        subprocess.run(['git','init','-q',str(self.root)],check=True)
        (self.root/'model.py').write_text('value = 1\n')
        (self.root/'.gitignore').write_text('ignored.bin\n')
        subprocess.run(['git','-C',str(self.root),'add','.'],check=True)
        subprocess.run(['git','-C',str(self.root),'-c','user.name=Test','-c','user.email=test@example.invalid',
                        'commit','-qm','base'],check=True)
        self.data=Path(self.tmp.name)/'data.csv'; self.data.write_text('date,price\n2024-01-01,1\n')
        self.output=self.root/'manifest.json'

    def test_dirty_and_untracked_files_are_verified_with_inputs(self):
        (self.root/'model.py').write_text('value = 2\n')
        (self.root/'scratch.py').write_text('x = 1\n')
        (self.root/'ignored.bin').write_text('ignored')
        manifest=create(self.root,{'data':self.data},self.output,'experiment')
        self.output.write_text(json.dumps(manifest))
        self.assertTrue(verify(manifest)['ok'])
        self.assertIn('scratch.py',manifest['project_files'])
        self.assertNotIn('ignored.bin',manifest['project_files'])
        self.assertNotIn('manifest.json',manifest['project_files'])
        (self.root/'model.py').write_text('value = 3\n')
        (self.root/'scratch.py').unlink()
        (self.root/'new.py').write_text('new')
        self.data.write_text('changed')
        result=verify(manifest)
        self.assertFalse(result['ok'])
        self.assertEqual(result['changed_project_files'],['model.py'])
        self.assertEqual(result['removed_project_files'],['scratch.py'])
        self.assertEqual(result['added_project_files'],['new.py'])
        self.assertEqual(result['files']['data']['status'],'changed')
        self.data.unlink()
        self.assertEqual(verify(manifest)['files']['data']['status'],'missing')

    def test_missing_tracked_and_symlink_targets_are_detected(self):
        target=self.root/'target'; target.write_text('a')
        os.symlink('target',self.root/'link')
        manifest=create(self.root,{'data':self.data},self.output)
        (self.root/'link').unlink(); os.symlink('other',self.root/'link')
        (self.root/'model.py').unlink()
        result=verify(manifest)
        self.assertEqual(result['changed_project_files'],['link','model.py'])
        with self.assertRaisesRegex(ValueError,'tracked project path'):
            create(self.root,{'data':self.data},self.root/'model.py')

    def test_labelled_symlink_retargeting_is_detected(self):
        target=Path(self.tmp.name)/'copy.csv'; target.write_text(self.data.read_text())
        link=Path(self.tmp.name)/'prices.csv'; os.symlink(self.data,link)
        manifest=create(self.root,{'prices':link},self.output)
        self.assertTrue(verify(manifest)['ok'])
        link.unlink(); os.symlink(target,link)
        self.assertEqual(verify(manifest)['files']['prices']['status'],'changed')

    def test_cli_create_verify_and_overwrite_guard(self):
        cmd=[sys.executable,'-m','statarb.manifest','create','--repo',str(self.root),
             '--file','prices',str(self.data),'--note','test run','--output',str(self.output)]
        result=subprocess.run(cmd,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        check=[sys.executable,'-m','statarb.manifest','verify','--manifest',str(self.output)]
        result=subprocess.run(check,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue(json.loads(result.stdout)['ok'])
        self.assertNotEqual(subprocess.run(cmd,capture_output=True).returncode,0)
        self.data.write_text('different')
        result=subprocess.run(check,capture_output=True,text=True)
        self.assertEqual(result.returncode,1)
        self.assertEqual(json.loads(result.stdout)['files']['prices']['status'],'changed')


if __name__=='__main__': unittest.main()
