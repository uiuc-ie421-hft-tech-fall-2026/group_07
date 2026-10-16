# Diskless — Boot Mode Comparison (Eval)

Use this table when choosing defaults and when writing the report metrics.

| Mode | Wire | RAM use | Persist | Best for | Mentor vibe |
|---|---|---|---|---|---|
| USB ISO gadget | USB | Target loads ISO | None | Simple OS install | Already built |
| RAM live (PXE) | NIC or USB-NCM | High | None | memtest, Clonezilla | Good, limited |
| PXE + squashfs RAM + NFS RW | NIC/NCM | Medium | Netdisk | Repair sessions | **Preferred** |
| PXE + nfsroot | NIC/NCM | Low–Med | NFS | Classic diskless | **Preferred** |
| PXE/iPXE + iSCSI root | NIC/NCM | Low | LUN | Installers, full OS | Liked less, still ship |
| NBD USB passthrough | USB | N/A | Engineer disk | One-off media | Already built |

## Metrics to capture

- Time to shell
- Peak Pi CPU / net throughput during boot
- Time to first persistent write confirmed on NVMe
- Failure modes when link drops mid-session (NFS vs iSCSI behavior)
