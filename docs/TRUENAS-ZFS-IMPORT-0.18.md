# Existing TrueNAS / OpenZFS pools

Harbour discovers exported OpenZFS pools when you open Storage or **Files → TrueNAS / ZFS pools**. It imports the existing pool as a separate ZFS volume, preserving its topology, datasets and files. This does not convert ZFS into Harbour Hybrid storage.

## Getting started

1. Back up the existing TrueNAS server's encryption keys and shut down its apps and shares. Export/disconnect the data pool on that server without choosing an erase option. Do not connect one pool to two running servers.
2. Connect its member disks to Harbour. Open **Storage → Import existing pool**.
3. If prompted, install OpenZFS support. This uses signed Debian 13 contrib packages, matching kernel headers and a DKMS kernel module. Compilation can take several minutes. Secure Boot may require local module-signing setup; missing matching headers can require a kernel update. Harbour reports these failures rather than forcing an import.
4. Review the discovered pool's GUID, topology, health, missing/offline members and compatibility messages. Confirm `IMPORT <pool GUID>` to open it read-only.
5. Browse each filesystem dataset. For encrypted data, unlock its encryption-root dataset using its existing passphrase, hexadecimal key or raw key file. TrueNAS JSON key exports are accepted when they contain the selected dataset key.
6. If needed, choose **Enable read/write** and confirm `WRITE <pool GUID>`. Harbour exports and reimports that same pool with writing enabled. Native read-only dataset properties remain effective.

Imported datasets have a separate browser with downloads and, in read/write mode, uploads with progress, folders, rename and confirmed permanent deletion. Existing files are never overwritten by uploads. Original UID/GID and ACL properties are not rewritten. Harbour does not automatically migrate TrueNAS accounts, SMB/NFS shares, apps, VMs or ACL mappings; server permissions may require separate review. Imported pools do not use the native Harbour recycle bin.

## Import and reboot behavior

- Detection is non-destructive. A pool is never imported merely because its disks are connected.
- The first approved import is always read-only. Read/write access requires a separate owner confirmation.
- Pools are imported by GUID with no automatic dataset mounting, no distro import cache, and an alternate root below `/srv/harbor/imported/<GUID>`. Browsed datasets are mounted explicitly with `nosuid,nodev,noexec` below that pool's isolated directory.
- Harbour records approved GUIDs, mode, stable member identities and opened datasets in its private state. Startup restores only those approvals. Encrypted datasets stay locked until you provide their keys again; keys are passed to OpenZFS over stdin and are never saved in Harbour settings or command arguments.
- **Export / disconnect** unmounts the datasets, exports the pool and removes automatic-import approval. It does not erase data. Open files or external mounts can prevent exporting; Harbour does not force them closed.
- Approved and active ZFS member disks are protected from native pool creation and disk wiping.

## Compatibility boundaries

Both TrueNAS CORE and Linux-based TrueNAS can use OpenZFS pools. Whether a particular pool imports depends on the OpenZFS feature flags supported by Harbour's installed packages. A newer pool may be read-only compatible or completely unsupported. Harbour never upgrades feature flags or uses force, transaction rewind, missing-log discard, destroyed-pool import or pool recovery flags. Degraded pools can be reviewed and imported when OpenZFS permits it; missing devices remain visible.

FreeBSD GELI encryption is unsupported on this Linux appliance. It must be migrated using a compatible FreeBSD/TrueNAS system. SED hardware unlocking is not implemented. ZFS volumes (zvols) are retained but are not mounted as filesystem datasets by this browser. Some TrueNAS-specific ACL configurations and sharing services need migration work beyond a pool import.

## Validation

Validated using OpenZFS 2.3.9 in an isolated Debian 13 KVM guest with disposable virtual disks. Tests covered a mirrored pool, degraded/offline-member reporting, read-only import and file download, passphrase/hex/raw encryption keys, explicit read/write conversion, upload/mkdir/rename/delete, native dataset read-only preservation, export, saved-import restoration and actual guest reboot. Chromium exercised the graphical import approval, read-only browsing, write-mode approval and upload. Imported members were confirmed unavailable to native pool creation and wiping. The support installer completed inside the guest. The Linux regression suite passed 187 tests. No physical user pool was imported or modified during validation.

## Sources

- [OpenZFS import options](https://openzfs.github.io/openzfs-docs/man/master/8/zpool-import.8.html)
- [OpenZFS encryption-key loading](https://openzfs.github.io/openzfs-docs/man/master/8/zfs-load-key.8.html)
- [OpenZFS installation on Debian](https://openzfs.github.io/openzfs-docs/Getting%20Started/Debian/index.html)
- [TrueNAS pool import and GELI limitations](https://www.truenas.com/docs/scale/25.10/scaletutorials/storage/importpoolscale/)
