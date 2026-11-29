import io,json,os,sys,tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).parents[1]/'harbor'))
from zfspools import ZfsPools,parse_imports

class Error(Exception):
 def __init__(self,message,status=400):super().__init__(message);self.status=status

SAMPLE='''  pool: tank
    id: 123456789
 state: DEGRADED
status: One or more devices are unavailable.
action: The pool can be imported despite missing devices.
config:

        tank                       DEGRADED
          mirror-0                 DEGRADED
            virtio-DISK-A-part1     ONLINE
            1234                   UNAVAIL  was /dev/disk/by-id/virtio-DISK-B

  pool: newer
    id: 987654321
 state: UNAVAIL
status: The pool uses unsupported features.
config:
        newer                      UNAVAIL
'''

class ZfsTests(unittest.TestCase):
 def setUp(self):
  root=Path(__file__).parents[1]/'.local/tests';root.mkdir(parents=True,exist_ok=True)
  self.tmp=tempfile.TemporaryDirectory(dir=root);self.addCleanup(self.tmp.cleanup)
  state=Path(self.tmp.name)
  self.app=SimpleNamespace(state=state,demo=False,config={},jobs={},lock=threading.RLock())
  self.run=Mock(return_value=SimpleNamespace(stdout='',stderr='',returncode=0))
  self.manager=ZfsPools(self.app,self.run,Error,lambda p,v:p.write_text(json.dumps(v)),root=state/'imports')
 def record(self,mode='ro'):
  self.manager.approved['123456789']=dict(name='tank',mode=mode,devices=['/dev/disk/by-id/virtio-A-part1'],datasets=[])
 def test_discovery_health_and_identity(self):
  a,b=parse_imports(SAMPLE)
  self.assertEqual(a['id'],'123456789');self.assertTrue(a['importable'])
  self.assertEqual(a['missing'][0]['state'],'UNAVAIL')
  self.assertEqual(a['devices'],['/dev/disk/by-id/virtio-DISK-A-part1'])
  self.assertFalse(b['importable']);self.assertIn('unsupported features',b['detail'])
 def test_foreign_host_not_force_importable(self):
  value=SAMPLE.replace('One or more devices are unavailable.','The pool is active on another system.')
  self.assertFalse(parse_imports(value)[0]['importable'])
 def test_confirmation_required(self):
  with self.assertRaises(Error):self.manager.action(dict(action='import',id='123456789'))
  self.run.assert_not_called()
 def test_import_is_readonly_without_mount_or_recovery(self):
  pool=parse_imports(SAMPLE)[0]
  with patch.object(self.manager,'active',return_value=[]),patch.object(self.manager,'discover',return_value={'available':[pool]}),patch.object(self.manager,'_safe_devices'),patch.object(self.manager,'managed'):
   self.manager.action(dict(action='import',id=pool['id'],acknowledge=True,confirmation='IMPORT '+pool['id']))
  commands=[call.args for call in self.run.call_args_list]
  command=next(c for c in commands if 'import' in c)
  self.assertIn('-N',command);self.assertIn('readonly=on',command);self.assertIn('cachefile=none',command)
  self.assertFalse(set(command)&{'-f','-F','-X','-T','-m','-a'})
  self.assertEqual(self.manager.approved[pool['id']]['mode'],'ro')
 def test_writing_requires_previously_approved_import(self):
  with self.assertRaises(Error):self.manager.action(dict(action='readwrite',id='123456789',acknowledge=True,confirmation='WRITE 123456789'))
  self.run.assert_not_called()
 def test_busy_export_retains_approval(self):
  self.record()
  with patch.object(self.manager,'_detach',side_effect=Error('Busy')):
   with self.assertRaises(Error):self.manager.action(dict(action='export',id='123456789',confirmation='EXPORT 123456789'))
  self.assertIn('123456789',self.manager.approved)
 def test_readonly_cannot_upload(self):
  self.manager.mounted['dataset']=dict(writable=False)
  with self.assertRaises(Error):self.manager.upload('dataset','','test',io.BytesIO(b'x'),1)
 def test_keys_only_on_stdin_and_not_saved(self):
  row=dict(name='tank/private',encryptionroot='tank/private',keyformat='passphrase')
  with patch.object(self.manager,'_dataset',return_value=row),patch('zfspools.subprocess.run',return_value=SimpleNamespace(returncode=0)) as run:
   self.manager.unlock(dict(id='123456789',dataset='dataset',secret='SensitiveValidationKey'))
   self.assertNotIn('SensitiveValidationKey',str(run.call_args.args))
   self.assertEqual(run.call_args.kwargs['input'],b'SensitiveValidationKey\n')
  self.assertFalse(self.manager.record.exists())
 def test_restore_only_recorded_identity_and_mode(self):
  self.record('rw')
  with patch.object(self.manager,'support',return_value={'module':True}),patch.object(self.manager,'active',return_value=[]),patch.object(self.manager,'managed'),patch.object(self.manager,'datasets',return_value=[]),patch.object(self.manager,'_import') as operation:
   self.manager.restore();operation.assert_called_once_with('123456789','rw')
 @unittest.skipUnless(os.name=='posix','Linux file-descriptor confinement')
 def test_paths_and_symlinks_confined(self):
  directory=Path(self.tmp.name)/'dataset';directory.mkdir();(directory/'ok.txt').write_text('safe')
  with patch.object(self.manager,'mount_dataset',return_value={'mount':directory}):
   with self.manager.open_checked('123456789','dataset','ok.txt') as fd:
    import os
    self.assertEqual(os.read(fd,4),b'safe')
   for name in ('../secret','/etc/passwd','.zfs/snapshot/test'):
    with self.assertRaises(Error):
     with self.manager.open_checked('123456789','dataset',name):pass
 def test_system_member_rejected(self):
  disk=Path(self.tmp.name)/'disk';disk.touch()
  self.run.return_value.stdout=json.dumps({'blockdevices':[{'path':str(disk),'type':'disk','mountpoints':['/']}]})
  with self.assertRaises(Error):self.manager._safe_devices({'devices':[str(disk)]})

if __name__=='__main__':unittest.main()
