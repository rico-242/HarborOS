"""Install signed Debian OpenZFS packages outside web-service restrictions."""
import fcntl,json,os,subprocess
from pathlib import Path

def main():
    os.umask(0o077)
    status=Path('/var/lib/harbor/zfs-support-status.json')
    def report(state,detail):
        tmp=status.with_suffix('.new');tmp.write_text(json.dumps(dict(state=state,detail=detail)));tmp.replace(status)
    try:
        lock=Path('/run/harbour-maintenance.lock').open('w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        release=dict(line.split('=',1) for line in Path('/etc/os-release').read_text().splitlines() if '=' in line)
        if release.get('DEBIAN_CODENAME',release.get('VERSION_CODENAME','')).strip('"')!='trixie':raise RuntimeError('Automatic OpenZFS installation supports the Harbour Debian 13 base only.')
        report('running','Preparing signed Debian contrib packages and preventing automatic pool imports.')
        sources=Path('/etc/apt/sources.list.d/harbour-zfs.sources')
        sources.write_text('Types: deb\nURIs: https://deb.debian.org/debian\nSuites: trixie\nComponents: contrib\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n')
        units=['zfs-import-cache.service','zfs-import-scan.service','zfs-mount.service']
        # Never let newly installed distro services auto-import arbitrary attached pools.
        subprocess.run(['systemctl','mask',*units],check=True,capture_output=True)
        env=dict(os.environ,DEBIAN_FRONTEND='noninteractive',NEEDRESTART_MODE='l')
        with Path('/var/log/harbour-zfs-support.log').open('a') as log:
            subprocess.run(['apt-get','update'],env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=600)
            report('running','Installing kernel headers and building the OpenZFS module. This can take several minutes.')
            subprocess.run(['apt-get','install','-y','--no-install-recommends','linux-headers-'+os.uname().release,'zfs-dkms','zfsutils-linux'],env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=3600)
            subprocess.run(['modprobe','zfs'],stdout=log,stderr=subprocess.STDOUT,check=True,timeout=60)
        Path('/etc/modules-load.d/harbour-zfs.conf').write_text('zfs\n')
        report('completed','OpenZFS is ready. No pools were imported. Open Storage to review discovered pools.')
    except Exception:
        report('failed','OpenZFS support could not be enabled. Check /var/log/harbour-zfs-support.log. Matching kernel headers or Secure Boot module signing may require attention.')
        raise

if __name__=='__main__':main()
