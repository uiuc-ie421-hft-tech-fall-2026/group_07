# Hardware

All hardware lives on the `hardware` branch, one folder per subproject.

| Folder | What it is |
| --- | --- |
| [`x10dru-3u-dual815/`](x10dru-3u-dual815/README.md) | 3U waterjet chassis for the X10DRU-XLL board. The current design is in [`revC/`](x10dru-3u-dual815/revC/README.md). |
| [`kvm16/`](kvm16/README.md) | The 16-server KVM/BMC appliance: the rack box, the 16:1 VGA tree and the 1-of-16 USB selector. |
| [`vga-switcher/`](vga-switcher/README.md) | The VGA switcher boards. The 4-input no-ESD board is the module that `kvm16/vga-16in` uses five of. |

The 3U chassis's sheet-metal rules (OMAX waterjet, no brake) are also copied into `kvm16/appliance/design.json`. If you change them, change both copies.
