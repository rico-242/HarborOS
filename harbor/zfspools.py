"""Non-destructive, owner-approved OpenZFS imports, isolated from native pools."""
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import stat
import threading
import time
from contextlib import contextmanager
from externalwrite import ExternalWrites

GUID=re.compile(r'^[0-9]{1,20}$')
POOL_NAME=re.compile(r'^[A-Za-z][A-Za-z0-9_.:-]{0,127}$')
ROOT=Path('/srv/harbor/imported')

def parse_imports(text):
    """Parse the stable text listing used by both OpenZFS 2.2 and 2.3."""
    pools=[]
    for chunk in re.split(r'(?m)^\s*pool:\s*',text)[1:]:
        name=chunk.splitlines()[0].strip()
        ident=re.search(r'(?m)^\s*id:\s*(\d+)\s*$',chunk)
        state=re.search(r'(?m)^\s*state:\s*(\S+)',chunk)
        if not ident or not POOL_NAME.fullmatch(name):continue
        health=state.group(1) if state else 'UNKNOWN'
        topology=chunk.split('config:',1)[-1].strip()
        missing=[];devices=[]
        for line in topology.splitlines():
            match=re.match(r'\s*(\S+)\s+(ONLINE|DEGRADED|FAULTED|OFFLINE|UNAVAIL|REMOVED)\b',line)
            if not match:continue
            member,status=match.groups()
            if member!=name and not re.fullmatch(r'(?:mirror|raidz[123]?|draid[^ ]*|replacing|spare)-\d+|\d+',member):
                path=member if member.startswith('/dev/') else '/dev/disk/by-id/'+member
                devices.append(path)
            if status in ('FAULTED','OFFLINE','UNAVAIL','REMOVED'):missing.append({'device':member,'state':status})
        detail=chunk.split('config:',1)[0].strip()
        blocked=health not in ('ONLINE','DEGRADED') or bool(re.search(r'in use by|active on another|currently imported',detail,re.I))
        pools.append(dict(id=ident.group(1),name=name,health=health,topology=topology,detail=detail,
                          missing=missing,devices=devices,importable=not blocked,
                          compatibility='Read-only import will verify compatibility; newer feature flags can prevent access.'))
    return pools

class ZfsPools(ExternalWrites):
    def __init__(self,app,run,error,atomic_json,root=ROOT):
        self.app,self.run,self.error,self.atomic=app,run,error,atomic_json
        self.root=Path(root);self.record=app.state/'zfs-pools.json';self.io_lock=threading.RLock()
        self.approved={};self.mounted={};self.restore_errors=[]
        if self.record.exists():
            saved=json.loads(self.record.read_text())
            if not isinstance(saved,dict):raise ValueError('Invalid saved ZFS import record')
            for ident,value in saved.items():
                if GUID.fullmatch(ident) and isinstance(value,dict) and value.get('mode') in ('ro','rw') and POOL_NAME.fullmatch(str(value.get('name',''))):
                    self.approved[ident]=value
    def _pool(self,*args,**kwargs):return self.run('env','LC_ALL=C','zpool',*args,**kwargs)
    def _zfs(self,*args,**kwargs):return self.run('env','LC_ALL=C','zfs',*args,**kwargs)
    def save(self):self.atomic(self.record,self.approved)
    def support(self):
        return dict(installed=bool(shutil.which('zpool') and shutil.which('zfs')),module=Path('/sys/module/zfs').exists(),
                    note='Import complete ZFS pools, not individual RAID members. Native ZFS encryption is supported with your key. FreeBSD GELI encryption is unsupported. Existing shares, apps and user mappings are not migrated.')
    def install_support(self):
        if self.app.demo:raise self.error('Install OpenZFS support on the appliance.',409)
        def execute():
            status=self.app.state/'zfs-support-status.json'
            status.unlink(missing_ok=True)
            self.run('systemd-run','--collect','--unit=harbour-zfs-support','/usr/bin/python3','/opt/harbor/zfs_support_worker.py',timeout=30)
            previous=''
            for _ in range(2400):
                if status.exists():
                    value=json.loads(status.read_text())
                    if value['state']=='completed':return self.support()
                    if value['state']=='failed':raise self.error(value['detail'],409)
                    if value['detail']!=previous:
                        previous=value['detail'];self.app.job_progress('Installing OpenZFS',previous)
                time.sleep(2)
            raise self.error('OpenZFS installation timed out. Inspect /var/log/harbour-zfs-support.log.',504)
        return self.app.job('Install OpenZFS support',execute,kind='system',target='openzfs')
    def active(self):
        result=self._pool('list','-H','-p','-o','name,guid,health,size,alloc,free',check=False)
        pools=[]
        if result.returncode:return pools
        for line in result.stdout.splitlines():
            fields=line.split('\t')
            if len(fields)!=6:continue
            name,ident,health,size,used,free=fields
            if not POOL_NAME.fullmatch(name) or not GUID.fullmatch(ident):continue
            pools.append(dict(id=ident,name=name,health=health,size=int(size),used=int(used),free=int(free)))
        return pools
    def properties(self,name):
        text=self._pool('get','-H','-o','property,value','readonly,altroot,cachefile',name).stdout
        return dict(line.split('\t',1) for line in text.splitlines() if '\t' in line)
    def managed(self,ident):
        if not isinstance(ident,str) or not GUID.fullmatch(ident) or ident not in self.approved:raise self.error('Choose a pool imported by Harbour.',409)
        current=next((p for p in self.active() if p['id']==ident),None)
        if not current:raise self.error('The approved pool is offline. Reconnect its member disks.',409)
        saved=self.approved[ident];properties=self.properties(current['name'])
        if current['name']!=saved['name'] or properties.get('altroot')!=str(self.root/ident) or properties.get('cachefile')!='none' or properties.get('readonly')!=('on' if saved['mode']=='ro' else 'off'):
            raise self.error('Pool ownership or mount mode changed outside Harbour. Review it before continuing.',409)
        return current
    def discover(self):
        support=self.support()
        if self.app.demo or not support['installed'] or not support['module']:
            return dict(support=support,available=[],imported=[],saved=list(self.approved),restore_errors=self.restore_errors)
        # Listing imports without a pool argument never imports a pool.
        listing=self._pool('import','-d','/dev/disk/by-id',timeout=60,check=False)
        active=self.active();imported=[]
        for pool in active:
            pool['managed']=False
            if pool['id'] in self.approved:
                try:
                    self.managed(pool['id']);pool.update(managed=True,mode=self.approved[pool['id']]['mode'],datasets=self.datasets(pool['id']))
                except Exception as error:pool['error']=str(error)
            imported.append(pool)
        available=parse_imports(listing.stdout)
        return dict(support=support,available=available,imported=imported,saved=list(self.approved),restore_errors=self.restore_errors,
                    scan_error=(listing.stderr.strip() if listing.returncode and not available and 'no pools available' not in listing.stderr.lower() else ''))
    def protected_devices(self):
        devices={str(Path(p).resolve()) for v in self.approved.values() for p in v.get('devices',[]) if p.startswith('/dev/')}
        if shutil.which('zpool') and Path('/sys/module/zfs').exists():
            report=self._pool('status','-LP',check=False)
            if report.returncode and 'no pools available' not in (report.stdout+report.stderr).lower():raise self.error('ZFS membership could not be verified. Disk changes are blocked until OpenZFS responds.',409)
            text=report.stdout
            devices.update(str(Path(p).resolve()) for p in re.findall(r'(?m)^\s*(/dev/\S+)\s+(?:ONLINE|DEGRADED|FAULTED|OFFLINE|UNAVAIL|REMOVED)\b',text))
        return devices
    def _check_storage(self):
        if self.app.demo or os.getenv('HARBOR_LIVE')=='1':raise self.error('Install Harbour before importing ZFS pools.',409)
        if any(j.get('kind')=='storage' and j.get('state') in ('queued','running') for j in self.app.jobs.values()):raise self.error('Wait for the current storage operation to finish.',409)
    def _target(self,ident):
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        if any(p.is_symlink() for p in (self.root,*self.root.parents)):raise self.error('The import directory is redirected.',409)
        target=self.root/ident;target.mkdir(exist_ok=True,mode=0o700)
        if target.is_symlink():raise self.error('The import directory is redirected.',409)
        return target
    def _safe_devices(self,pool):
        members={str(Path(p).resolve()) for p in pool['devices'] if Path(p).exists()}
        if not members:raise self.error('No connected member identities could be verified.',409)
        trees=json.loads(self.run('lsblk','-J','-p','-o','PATH,TYPE,MOUNTPOINTS').stdout)['blockdevices']
        reserved={str(Path(p).resolve()) for p in self.app.config.get('storage',{}).get('disks',[])}
        def nodes(node):
            yield node
            for child in node.get('children',[]):yield from nodes(child)
        matched=set()
        for disk in trees:
            family=list(nodes(disk));paths={str(Path(n['path']).resolve()) for n in family}
            connected=members&paths
            if connected:
                matched.update(connected)
                if paths&reserved or any(any(n.get('mountpoints') or []) for n in family):raise self.error('A member overlaps mounted storage, the system drive or Harbour native storage.',409)
        if matched!=members:raise self.error('The member block-device topology could not be verified.',409)
    def _import(self,ident,mode):
        target=self._target(ident)
        self._pool('import','-N','-d','/dev/disk/by-id','-o','readonly='+('on' if mode=='ro' else 'off'),
                   '-o','cachefile=none','-R',str(target),ident,timeout=90)
    def datasets(self,ident):
        pool=self.managed(ident);fields='name,type,used,available,encryptionroot,keystatus,keyformat,readonly,canmount'
        text=self._zfs('list','-H','-p','-r','-t','filesystem','-o',fields,pool['name']).stdout
        result=[]
        for line in text.splitlines():
            values=line.split('\t')
            if len(values)!=9:continue
            name,kind,used,free,encryptionroot,keystatus,keyformat,readonly,canmount=values
            if name!=pool['name'] and not name.startswith(pool['name']+'/'):continue
            key=hashlib.sha256((ident+'/'+name).encode()).hexdigest()[:24]
            result.append(dict(id=key,name=name,used=int(used),free=int(free),encryptionroot=encryptionroot,
                               locked=keystatus=='unavailable',keyformat=keyformat,readonly=readonly=='on',canmount=canmount,
                               mount=str(self.root/ident/'datasets'/key)))
        return result
    def _dataset(self,ident,dataset):
        row=next((d for d in self.datasets(ident) if d['id']==dataset),None)
        if not row:raise self.error('Choose a current filesystem dataset.',404)
        return row
    def _detach(self,ident):
        pool=self.managed(ident)
        mounts=self.run('findmnt','-J','-t','zfs','-o','SOURCE,TARGET',check=False)
        tree=json.loads(mounts.stdout or '{}').get('filesystems',[])
        def nodes(rows):
            for row in rows:
                yield row
                yield from nodes(row.get('children',[]))
        own=[]
        for row in nodes(tree):
            source=row.get('source','');target=Path(row['target'])
            if source==pool['name'] or source.startswith(pool['name']+'/'):
                if not target.is_relative_to(self.root/ident/'datasets'):raise self.error('This pool has mounts outside Harbour. Unmount them before changing import mode.',409)
                own.append(target)
        for target in sorted(own,key=lambda p:len(p.parts),reverse=True):self.run('umount',str(target),timeout=30)
        self._pool('export',pool['name'],timeout=60)
        self.mounted={key:v for key,v in self.mounted.items() if v['pool']!=ident}
    def action(self,data):
        with self.io_lock:
            self._check_storage();op=data.get('action');ident=data.get('id')
            if not isinstance(ident,str) or not GUID.fullmatch(ident):raise self.error('Choose a pool by its numeric identity.')
            if op=='import':
                if data.get('confirmation')!='IMPORT '+ident or data.get('acknowledge') is not True:raise self.error('Confirm IMPORT '+ident+' to open this existing pool read-only.')
                if ident in self.approved or any(p['id']==ident for p in self.active()):raise self.error('This pool is already imported or recorded. Use Restore approved imports.',409)
                found=next((p for p in self.discover()['available'] if p['id']==ident),None)
                if not found or not found['importable']:raise self.error('This pool cannot be imported safely. Review its health and compatibility details.',409)
                self._safe_devices(found)
                if any(p['name']==found['name'] for p in self.active()):raise self.error('A pool with this name is already active. Export it first.',409)
                self._import(ident,'ro')
                self.approved[ident]=dict(name=found['name'],mode='ro',devices=found['devices'],datasets=[])
                self.save();self.managed(ident)
                # Save all actual member paths, including partitions, for wipe protection.
                text=self._pool('status','-LP',found['name']).stdout
                members=re.findall(r'(?m)^\s*(/dev/\S+)\s+(?:ONLINE|DEGRADED|FAULTED|OFFLINE|UNAVAIL|REMOVED)\b',text)
                links={str(p.resolve()):str(p) for p in sorted(Path('/dev/disk/by-id').glob('*'),reverse=True)}
                self.approved[ident]['devices']=[links.get(str(Path(p).resolve()),p) for p in members]
                self.save()
            elif op in ('readwrite','readonly'):
                self.managed(ident);mode='rw' if op=='readwrite' else 'ro'
                confirmation=('WRITE ' if mode=='rw' else 'READONLY ')+ident
                if data.get('confirmation')!=confirmation or data.get('acknowledge') is not True:raise self.error('Confirm '+confirmation+' to change pool access.')
                old=self.approved[ident]['mode']
                if old==mode:return dict(ok=True)
                self._detach(ident)
                try:
                    self._import(ident,mode);self.approved[ident]['mode']=mode;self.save();self.managed(ident)
                except Exception:
                    if not any(p['id']==ident for p in self.active()):
                        try:self._import(ident,old)
                        except Exception:pass
                    self.approved[ident]['mode']=old;self.save();raise
            elif op=='export':
                if data.get('confirmation')!='EXPORT '+ident:raise self.error('Confirm EXPORT '+ident+' to disconnect this pool.')
                self._detach(ident);self.approved.pop(ident);self.save()
            else:raise self.error('Unknown ZFS pool action.')
            return dict(ok=True)
    def unlock(self,data):
        with self.io_lock:
            ident=data.get('id');row=self._dataset(ident,data.get('dataset'))
            if row['encryptionroot']!=row['name']:raise self.error('Unlock this dataset using its encryption root: '+row['encryptionroot'])
            secret=data.get('secret','')
            if not isinstance(secret,str) or not secret or len(secret)>16384:raise self.error('Provide the dataset passphrase or encryption key.')
            if row['keyformat']=='passphrase':
                if '\n' in secret or '\r' in secret:raise self.error('Passphrases cannot contain newlines.')
                args=['zfs','load-key','-L','prompt',row['name']];payload=(secret+'\n').encode()
            elif row['keyformat']=='hex':
                if not re.fullmatch('[a-fA-F0-9]{64}',secret):raise self.error('Provide the 64 hexadecimal characters from the TrueNAS dataset key.')
                args=['zfs','load-key','-L','prompt',row['name']];payload=(secret+'\n').encode()
            elif row['keyformat']=='raw':
                try:payload=base64.b64decode(secret,validate=True)
                except ValueError:raise self.error('Provide the raw key file encoded as base64.')
                if len(payload)!=32:raise self.error('A raw ZFS key must contain exactly 32 bytes.')
                args=['zfs','load-key','-L','file:///dev/stdin',row['name']]
            else:raise self.error('This dataset does not use supported native ZFS encryption.')
            result=subprocess.run(args,input=payload,capture_output=True,timeout=30,env=dict(os.environ,LC_ALL='C'))
            if result.returncode:raise self.error('The dataset could not be unlocked. Check its key and encryption format.',409)
            return dict(unlocked=True)
    def is_mounted(self,entry):
        self.managed(entry['pool'])
        result=self.run('findmnt','-J','--mountpoint',str(entry['mount']),'-o','SOURCE,FSTYPE,OPTIONS',check=False)
        if result.returncode:return False
        fs=json.loads(result.stdout)['filesystems'][0];options=set(fs['options'].split(','))
        return fs['source']==entry['dataset'] and fs['fstype']=='zfs' and {'nosuid','nodev','noexec','rw' if entry['writable'] else 'ro'}.issubset(options)
    def mount_dataset(self,ident,dataset):
        row=self._dataset(ident,dataset)
        if row['locked']:raise self.error('Unlock the encryption-root dataset first.',409)
        if row['canmount']=='off':raise self.error('This dataset is a container. Open one of its child datasets.',409)
        target=Path(row['mount']);self._target(ident)
        target.parent.mkdir(exist_ok=True,mode=0o700);target.mkdir(exist_ok=True,mode=0o700)
        if any(p.is_symlink() for p in (target,target.parent)):raise self.error('The dataset mount location is redirected.',409)
        writable=self.approved[ident]['mode']=='rw' and not row['readonly']
        entry=dict(id=dataset,pool=ident,dataset=row['name'],mount=target,writable=writable,filesystem='zfs')
        if target.is_mount():
            if not self.is_mounted(entry):raise self.error('The mount location is already in use or its mode changed.',409)
        else:
            self.run('mount','-t','zfs','-o','zfsutil,'+('rw' if writable else 'ro')+',nosuid,nodev,noexec',row['name'],str(target),timeout=30)
            if not self.is_mounted(entry):raise self.error('The dataset mount could not be verified.',409)
        self.mounted[dataset]=entry
        if row['name'] not in self.approved[ident]['datasets']:
            self.approved[ident]['datasets'].append(row['name']);self.save()
        return entry
    def path(self,ident,dataset,relative):
        with self.io_lock:
            entry=self.mount_dataset(ident,dataset)
            if not isinstance(relative,str) or len(relative)>2000 or '\x00' in relative or '\\' in relative or relative.startswith('/') or any(p in ('..','.zfs') for p in PurePosixPath(relative).parts):raise self.error('Invalid imported-dataset path.',403)
            root=entry['mount'];current=root
            for part in PurePosixPath(relative).parts:
                current=current/part
                if current.is_symlink():raise self.error('Dataset symbolic links cannot be followed.',403)
                if current!=root and current.is_mount():raise self.error('Nested mount points cannot be followed.',403)
            if not current.resolve().is_relative_to(root.resolve()):raise self.error('Path is outside this dataset.',403)
            if not current.exists():raise self.error('File is unavailable.',404)
            return current
    @contextmanager
    def open_checked(self,ident,dataset,relative='',directory=False):
        with self.io_lock:
            entry=self.mount_dataset(ident,dataset)
            if not isinstance(relative,str) or len(relative)>2000 or '\x00' in relative or '\\' in relative or relative.startswith('/') or any(p in ('..','.zfs') for p in PurePosixPath(relative).parts):raise self.error('Invalid dataset path.',403)
            parts=PurePosixPath(relative).parts;fd=os.open(entry['mount'],os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            device=os.fstat(fd).st_dev
            try:
                for index,part in enumerate(parts):
                    flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
                    if directory or index<len(parts)-1:flags|=os.O_DIRECTORY
                    following=os.open(part,flags,dir_fd=fd);os.close(fd);fd=following
                    if os.fstat(fd).st_dev!=device:raise self.error('Nested mount points cannot be followed.',403)
                if not directory and not stat.S_ISREG(os.fstat(fd).st_mode):raise self.error('Choose a regular file.',409)
                yield fd
            finally:os.close(fd)
    def files(self,ident,dataset,relative=''):
        entries=[]
        with self.open_checked(ident,dataset,relative,directory=True) as fd:
            device=os.fstat(fd).st_dev
            for name in sorted(os.listdir(fd),key=str.lower):
                if name=='.zfs' or name.startswith('.harbour-upload-'):continue
                info=os.stat(name,dir_fd=fd,follow_symlinks=False)
                if info.st_dev!=device or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):continue
                entries.append(dict(name=name,directory=stat.S_ISDIR(info.st_mode),size=info.st_size))
                if len(entries)>=2000:break
        entries.sort(key=lambda row:(not row['directory'],row['name'].lower()))
        return dict(entries=entries,path=relative,readonly=not self.mounted[dataset]['writable'])
    def writable(self,dataset):
        entry=self.mounted.get(dataset)
        if not entry or not entry['writable'] or not self.is_mounted(entry):raise self.error('Enable read/write import for this pool before changing files.',409)
        if self._dataset(entry['pool'],dataset)['readonly']:raise self.error('The dataset itself is read-only.',409)
        return entry
    def restore(self):
        with self.io_lock:
            self.restore_errors=[]
            if not self.approved:return
            if not self.support()['module']:
                self.restore_errors=['Load OpenZFS support before restoring approved imports.'];return
            for ident,saved in list(self.approved.items()):
                try:
                    if not any(p['id']==ident for p in self.active()):self._import(ident,saved['mode'])
                    self.managed(ident)
                    for row in self.datasets(ident):
                        if row['name'] in saved['datasets'] and not row['locked']:self.mount_dataset(ident,row['id'])
                except Exception as error:self.restore_errors.append(saved['name']+': '+str(error))
