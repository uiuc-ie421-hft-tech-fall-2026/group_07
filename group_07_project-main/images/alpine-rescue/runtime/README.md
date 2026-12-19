# Persistent rescue work directory

`rescue-work` mounts the configured NFSv4 export manually and verifies that
`/work` has the expected server, export, version and mount options. When the
bundle sets `ISCSI_IQN`, it instead uses the boot server as the TCP 3260 portal,
requires exactly one matching session with exactly one whole block device on
LUN 1, and accepts only one writable ext4 mount whose kernel device number,
filesystem root and source agree with that verified topology. It never falls
back to local RAM storage. A hard NFS mount can wait while its server is
unavailable; this helper is intentionally not started automatically during boot.

The image builder installs `/etc/kvm-rescue.conf` as root-controlled data:

```text
NFS_SERVER=192.168.66.1
NFS_EXPORT=/srv/kvm-rescue
WORK_DIR=/work
TARGET_ID=target-01
TARGET_IP=192.168.66.50
```

`TARGET_IP` is optional: the one address the hub's export admits. Before
mounting, `rescue-work mount` warns when this machine does not have it, since
the server then refuses the mount. On a LAN whose router hands out addresses,
that is the likely failure; export to the new address on the hub and retry.

Values are literal and unquoted, one `KEY=value` per line. Blank lines and
comments starting with `#` are accepted. The helper does not source shell code.
The server must be a canonical IPv4 address. Export paths permit ASCII letters,
digits, `/`, `.`, `_` and `-`, without dot segments or redundant slashes.
Target IDs and probe tokens contain 1–64 letters, digits, `_` or `-`, starting
with a letter or digit. `/srv/kvm-rescue` is the default export; `/work` is the
only production mount directory.

For iSCSI work storage, LUN 0 is treated as the target controller and never as
data. Discovery waits briefly for the one intended LUN 1 block device, then
rechecks the same portal/IQN/LUN and kernel device number immediately before
mounting. Every later status, snapshot or probe operation verifies the topology
and mount again before reading or creating anything. Wrong portals or IQNs,
multiple matching sessions, multiple LUN 1 devices, stacked or nested mounts,
read-only ext4, a changed device number or source after mounting, and lost
storage all refuse without a local fallback. An unformatted or otherwise
unmountable device is a provisioning failure: the helper never formats it.

From the target console:

```sh
rescue-work mount
rescue-work status
rescue-work inventory
rescue-work probe-write first-boot
# Reboot the target, mount its work storage again, then:
rescue-work mount
rescue-work probe-check first-boot
```

Markers live under `/work/<TARGET_ID>/.rescue-probe-<TOKEN>/marker`. Each write
exclusively creates a new probe directory, writes the expected source/target/token
record and flushes filesystem buffers. Checking requires the same verified NFS
mount and exact marker contents. Existing probes, including interrupted writes,
are never overwritten; choose a new token to repeat the experiment. A successful
check after an actual reboot establishes readback, while host tests only model
that sequence with temporary files.

The mount runs nfs-utils' `/sbin/mount.nfs4` with
`rw,hard,vers=4,sec=sys,nodev,nosuid,noexec`. Busybox `mount` is not used:
when its own mount call fails it retries through that helper with only the
NFS options, so `nodev`, `nosuid` and `noexec` would be lost and the check
below would refuse the mount. Symlink paths,
stacked mounts and mounts nested below `/work` are rejected. Mount options are
verified from the kernel mount table after mounting and before marker access.
`sec=sys` relies on the isolated network and server-side Unix permissions; it
does not encrypt traffic or authenticate a target independently of UID/GID.
The export must allow the rescue user to create its target directory, including
when root squashing is enabled. Keep each target directory writable only by its
intended identity; shell path checks are not a defense against a concurrent
privileged actor replacing filesystem entries.

Host tests use explicit `RESCUE_WORK_TEST_MODE=1` with
`RESCUE_WORK_TEST_CONFIG`, `RESCUE_WORK_TEST_MOUNTS`, `RESCUE_WORK_TEST_MOUNTINFO`,
`RESCUE_WORK_TEST_MOUNT`, `RESCUE_WORK_TEST_SYNC` and `RESCUE_WORK_TEST_WORK_DIR`
(and optionally `RESCUE_WORK_TEST_ADDRESSES`, a fake `ip`). iSCSI fixtures also
provide `RESCUE_WORK_TEST_SYS` and `RESCUE_WORK_TEST_LOGIN`. These replace only
test fixtures/commands and must not be set in the rescue image. The tests do not
mount filesystems, contact an NFS server or log in to an iSCSI target:

```sh
python3 images/alpine-rescue/tests/test_runtime.py
```
