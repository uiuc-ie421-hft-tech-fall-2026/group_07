# Rescue inventory snapshot

Run `rescue-inventory` from the Alpine console to print one JSON object with the target ID, UTC observation time, and DMI system, board, and BIOS fields from `/sys/class/dmi/id`. Missing fields are `null`, and a machine with no usable identity fields reports `status:unavailable`. A DMI value is firmware supplied and may be missing, generic, or inaccurate; check it against the physical target before using it as a unique key.

The collector does not access target disks, change firmware, mount storage, or send data over the network. To retain its output, verify the NFS work mount with `rescue-work status`, then save a reviewed copy under the target's work directory. Dashboard inventory ingestion and BMC/SMBIOS merging remain separate work.

To report directly over the isolated boot network, provision the hub's trusted
CA at `/etc/kvm-hub-ca.crt` and its bearer token at `/run/kvm/boot_token`, then
run `rescue-inventory-report`. The command verifies the hub's certificate and
posts the same collector output to `/api/inventory/report`. Neither credential
is embedded in the public rescue image. Protect the token and remove it when
the rescue session ends.
