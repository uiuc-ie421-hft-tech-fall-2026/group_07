# IE421FA26 — hardware branch

This branch holds the project's hardware designs. **The deployable hub software
is on `main`**: install and update the Pi from there (`scripts/deploy_to_hub.sh`
and `scripts/activate_release.sh`), and read its `README.md` and
`plans/IMPLEMENTATION-STATUS.md` for what is built and tested.

## Where things are

| Path | What it is | Status |
| --- | --- | --- |
| [`hardware/x10dru-3u-dual815/`](hardware/x10dru-3u-dual815/README.md) | 3U chassis for the X10DRU-XLL with two SAS815TQ backplanes | Current design is [Rev C](hardware/x10dru-3u-dual815/revC/README.md); production sheets on hold until the fit test |
| [`hardware/x10dru-3u-dual815/revC/fit-test/`](hardware/x10dru-3u-dual815/revC/fit-test/FIT_TEST.md) | Coupon runs and measurements that gate Rev C production | Open |
| [`hardware/kvm16/`](hardware/kvm16/README.md) | 16-server KVM/BMC appliance: enclosure, 16:1 VGA tree, 1-of-16 USB selector | Design checks pass; carrier PCB routing and bench tests open |
| [`hardware/vga-switcher/`](hardware/vga-switcher/README.md) | 3- and 4-input VGA switcher boards; `4in-no-esd` is the KVM16 module | Circuit checks pass; bench relock untested |
| [`plans/`](plans/README.md) | Semester plans, as of the October integration | Current status is on `main` |
| [`group_07_project-main/`](group_07_project-main/README.md) | Historical single-board KVM server (no login) | Not for deployment; its installer refuses to run without `KVM_LEGACY_INSTALL=1` |

## Superseded chassis revisions

Rev C replaces the earlier designs. The Rev B full-chassis scene, drive modules
C0–C2 and rear module R1 remain in
[`hardware/x10dru-3u-dual815/`](hardware/x10dru-3u-dual815/README.md) below the
Rev C section for reference. Packaged ZIPs of those revisions are kept outside
git.

## Checks

The [hardware workflow](.github/workflows/hardware.yml) runs the VGA, USB,
carrier, enclosure and chassis checks; the [commit tests](.github/workflows/tests.yml)
build and test the historical server.
