# USB disk client downloads

`web/usb_client` and `web/usb_client.exe` are the downloadable x86_64 Linux and Windows disk clients. They are built on an x86_64 Linux machine, never on the Pi hub, because the Windows artifact needs the MinGW-w64 cross-compiler and a Pi-native Linux client would be ARM rather than x86_64.

## Integrity manifest

A successful build also writes `web/usb_client.manifest.json` beside the two downloads. The manifest records:

- sorted relative paths and SHA-256 byte digests for the actual compiled translation units and the local headers reported by the compilers' dependency files;
- `scripts/build_usb_clients.sh` itself;
- the build target and the first-line version strings of `gcc`, `g++`, `x86_64-w64-mingw32-gcc` and `x86_64-w64-mingw32-g++` as provenance;
- SHA-256 byte digests of `usb_client` and `usb_client.exe`.

The compiler versions document the producing toolchain. Verification is compiler-independent: it compares the input and output hashes and does not invoke or require any compiler.

Verify the shipped pair from the application root with:

```sh
bash scripts/build_usb_clients.sh --verify
```

To verify a copy, pass its manifest and the root containing the same relative input paths:

```sh
bash scripts/build_usb_clients.sh --verify /path/to/usb_client.manifest.json /path/to/application-root
```

Verification is read-only. A mismatch exits nonzero and names the relative input or download path that changed; it never repairs, truncates, rewrites or otherwise touches either download.

## Regenerating

On x86_64 Linux with MinGW-w64 installed (`apt install g++-mingw-w64-x86-64` on Debian/Ubuntu), run:

```sh
bash scripts/build_usb_clients.sh
```

The script rebuilds both clients in a temporary directory, installs them under `web/` (or `USB_CLIENT_OUT_DIR`), and writes a fresh sidecar manifest from the same outputs. Commit the downloads and manifest together when refreshing the release pair.
