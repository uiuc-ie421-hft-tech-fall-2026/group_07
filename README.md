# IE421FA26 — Streaming Upload Improvements

This branch improves disk-image uploads in the Raspberry Pi KVM application under [`group_05_project-main/`](group_05_project-main/). Large ISO/IMG files now stream to disk with bounded memory usage.

## Problem and change

The previous upload handler waited for the entire multipart HTTP request before writing the file. Its 1 MiB file-output buffer did not limit the memory consumed by the incoming request, so large images could exhaust the Pi's RAM.

The browser now sends the file directly as the request body. The server writes incoming chunks to a hidden temporary file and releases consumed network data. A completed image is published atomically without overwriting an existing file.

## Edited files

Paths below are relative to `group_05_project-main/`.

| File | Change |
| --- | --- |
| [`src/upload_handler.cpp`](group_05_project-main/src/upload_handler.cpp) and [`src/upload_handler.hpp`](group_05_project-main/src/upload_handler.hpp) | Added streaming reception, request and filename validation, size and concurrency limits, idle timeouts, disk-error handling, partial-file cleanup, and atomic publication. |
| [`src/main.cpp`](group_05_project-main/src/main.cpp) | Integrated the upload handler, removed whole-request multipart buffering and conflicting buffer definitions, and added graceful shutdown for upload cleanup. |
| [`web/app.js`](group_05_project-main/web/app.js) | Sends raw file data, validates uploads, keeps status visible, disables upload controls during transfer, and displays server errors. |
| [`Makefile`](group_05_project-main/Makefile) | Uses consistent 64 KiB I/O chunks and a 256 KiB receive-buffer cap; builds the new handler and provides `test-upload`. |
| [`tests/upload_server.cpp`](group_05_project-main/tests/upload_server.cpp) and [`tests/test_upload.py`](group_05_project-main/tests/test_upload.py) | Added a portable integration harness covering checksums, memory usage, fragmented requests, validation, concurrent uploads, collisions, interruptions, timeouts, disk failures, pipelining, and shutdown cleanup. |

## Upload behavior

- Accepts nonempty `.iso` and `.img` files, case-insensitively, up to **10 GiB**. Use 64-bit Raspberry Pi OS for the full limit.
- Supports up to four simultaneous uploads, with a 30-second timeout when no file data arrives.
- Filenames must start with an ASCII letter or digit. Remaining characters may be ASCII letters, digits, spaces, dots, underscores, or hyphens. Names are limited to 255 characters and cannot contain `..`.
- Existing filenames return HTTP `409`; uploads never silently overwrite an image.
- Temporary files are removed on errors, disconnects, timeouts, and graceful shutdown. Images appear in the file list only after completion.

## Upload API

Send `POST /api/upload?filename=<URL-encoded-name>` with `Content-Type: application/octet-stream`, `Content-Length`, and the raw file body. The bundled browser interface uses this API. External callers must migrate from the previous multipart format; multipart and chunked transfer encoding are not supported.

```bash
curl --fail-with-body \
  -H 'Content-Type: application/octet-stream' \
  --request POST --upload-file installer.iso \
  'http://<pi-ip>:8000/api/upload?filename=installer.iso'
```

Successful uploads return JSON containing `status: "ok"`, `filename`, and `size` in bytes. Failures return a non-success HTTP status with `status: "error"` and a `message`.

## Tests and results

The integration tests require Python 3 and a POSIX C/C++ toolchain. They run the production upload handler and vendored Mongoose HTTP parser on localhost without Pi hardware.

```bash
cd group_05_project-main
make test-upload
```

Include the 2 GiB checksum and memory test with:

```bash
make test-upload STRESS_MIB=2048
```

All **24 tests passed locally on macOS**, including the 2 GiB transfer. The saved file's SHA-256 checksum matched, while the upload test server's resident memory stayed around **1.1–1.4 MiB**. JavaScript parsing and C++ syntax checks for the changed server code also passed. Test files are removed afterward; the larger test requires at least 2 GiB of free temporary storage.

## Remaining limitations

- The full Linux server build and Raspberry Pi hardware deployment have not been validated here.
- Disk writes and final synchronization still run in the server's event loop; slow storage can delay other control requests.
- Abrupt termination or power loss can leave hidden `.upload-*` temporary files.
