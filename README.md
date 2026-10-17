# IE421FA26 — Streaming Upload Improvements

This branch improves disk-image uploads in the Raspberry Pi KVM application under [`group_05_project-main/`](group_05_project-main/). Large ISO/IMG files now stream to disk with bounded memory usage.

## Problem and change

The previous upload handler waited for the entire multipart HTTP request before writing the file. Its 1 MiB file-output buffer did not limit the memory consumed by the incoming request, so large images could exhaust the Pi's RAM.

The browser keeps the planned `POST /api/upload` multipart API, with one file in the `file` field. The server parses the multipart body incrementally, writes file chunks to a hidden temporary file, and releases consumed network data. A completed image is published atomically without overwriting an existing file.

Parsing and upload disk operations run on bounded background workers, so slow writes and final synchronization do not block the HTTP/WebSocket event loop. The server pauses upload reads when a worker's queue is full.

## Edited files

Paths below are relative to `group_05_project-main/`.

| File | Change |
| --- | --- |
| [`src/upload_handler.cpp`](group_05_project-main/src/upload_handler.cpp) and [`src/upload_handler.hpp`](group_05_project-main/src/upload_handler.hpp) | Handle request validation, upload admission, bounded network reads, idle timeouts, worker results, and auth/audit hooks on the event loop. |
| [`src/upload_worker.cpp`](group_05_project-main/src/upload_worker.cpp) and [`src/upload_worker.hpp`](group_05_project-main/src/upload_worker.hpp) | Parse multipart data and perform upload disk operations on background threads, with bounded queues, cancellation, filename reservations, cleanup, and atomic publication. |
| [`src/upload_access.hpp`](group_05_project-main/src/upload_access.hpp) | Connects upload authorization and outcome hooks to Feature 4's existing authentication and audit interfaces when those modules are present. |
| [`src/upload_storage.cpp`](group_05_project-main/src/upload_storage.cpp) and [`src/upload_storage.hpp`](group_05_project-main/src/upload_storage.hpp) | Lock the upload directory for the server's lifetime and recover abandoned temporary uploads before accepting connections. |
| [`src/main.cpp`](group_05_project-main/src/main.cpp) | Integrates the upload handler and startup recovery, polls promptly while workers are active, and waits for worker cleanup before releasing the upload-directory lock at shutdown. |
| [`web/app.js`](group_05_project-main/web/app.js) | Sends the existing multipart `file` field using `FormData`, validates uploads, keeps status visible, disables upload controls during transfer, and displays server errors. |
| [`Makefile`](group_05_project-main/Makefile) | Uses consistent 64 KiB I/O chunks and a 256 KiB receive-buffer cap; builds the new handler and provides `test-upload`. |
| [`tests/upload_server.cpp`](group_05_project-main/tests/upload_server.cpp) and [`tests/test_upload.py`](group_05_project-main/tests/test_upload.py) | Cover checksums, memory usage, fragmented requests, validation, concurrency, interruptions, timeouts, disk failures, crash recovery, and HTTP/WebSocket responsiveness under simulated slow storage. |
| [`tests/auth_adapter/test_adapter.py`](group_05_project-main/tests/auth_adapter/test_adapter.py) | Checks anonymous prototype access, delegation to existing authentication/audit interfaces, and build failure when only one integration header is present. |

## Upload behavior

- Accepts nonempty `.iso` and `.img` files, case-insensitively, up to **10 GiB**. Use 64-bit Raspberry Pi OS for the full limit.
- Requires exactly one multipart field named `file`, with a filename. Multipart headers and delimiters have a separate **64 KiB** allowance; they do not count toward the file-size limit.
- HTTP headers and the multipart part-header block are each limited to **8 KiB**. At most 29 HTTP header fields are accepted so the vendored parser cannot silently omit framing headers.
- Supports up to four live upload workers, including cancelled workers still cleaning up. Each worker accepts at most **256 KiB** of unprocessed input, in chunks up to **64 KiB**, with at most four waiting chunks. Network receive buffers are separately capped at **256 KiB** per connection.
- A 30-second client-idle timeout applies while waiting for network data. Time spent pausing reads for a full worker queue or finishing disk operations does not count as client inactivity.
- Filenames must start with an ASCII letter or digit. Remaining characters may be ASCII letters, digits, spaces, dots, underscores, or hyphens. Names are limited to 255 characters and cannot contain `..`.
- Existing filenames return HTTP `409`; uploads never silently overwrite an image.
- Temporary files are removed on errors, disconnects, timeouts, and graceful shutdown. Cleanup waits for any in-flight disk call on the worker. Images appear in the file list only after completion.
- On restart, abandoned temporary uploads are removed before the server accepts connections.

## Crash recovery

The server holds an exclusive advisory lock on its upload directory for its lifetime. A second instance using that directory exits before attempting cleanup; instances using separate directories can run independently. The operating system releases the lock after a crash or `SIGKILL`.

Startup removes only regular files owned by the server's OS user whose names match `.upload-` followed by exactly six ASCII letters or digits. Completed images, other filenames, symlinks, directories, and special files are preserved. Cleanup does not recurse or follow symlinks. A lock or cleanup failure stops startup with an error message.

The upload filesystem must support directory `flock` locks. The lock coordinates servers running this version; stop any older server process before starting the updated build because older versions do not acquire it.

Cancellation and final publication have an explicit ordering point. If cancellation wins, the worker removes the partial upload. If publication has already committed, the completed image is preserved and audited as successful even if the client disconnects before receiving its response.

## Upload API

Send `POST /api/upload` with `Content-Type: multipart/form-data; boundary=...`, `Content-Length`, and exactly one file field named `file`. The filename comes from that part's `Content-Disposition` header. This preserves the contract in `plans/API-CATALOG.md`; the plans branch does not need an upload API change. Chunked transfer encoding is not supported.

Browser callers should append the selected `File` to `FormData` as `file` and let the browser set the multipart boundary and request length. Do not set `Content-Type` manually.

```bash
curl --fail-with-body \
  -F 'file=@installer.iso' \
  'http://<pi-ip>:8000/api/upload'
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

The integration suite verifies saved-file checksums, bounded buffering, multipart boundaries split across network reads, malformed and extra parts, request validation, collisions, interruptions, timeouts, disk failures, pipelining, and shutdown cleanup. Test files are removed afterward; the larger test requires at least 2 GiB of free temporary storage.

`make test-upload` also builds a separate test server with a **4 KiB** file-size limit. It checks files exactly at the limit and just over it while accounting for multipart framing separately. The production limit remains 10 GiB. Adapter checks run separately within the same target using small test interfaces, without copying or importing Feature 4's implementation.

Recovery tests kill the server during an upload, restart it, verify completed files survive, check cleanup exclusions, and reject a second server while the original upload completes. Slow-storage tests cover cancellation, shutdown, bounded memory, backpressure, and admission while cancelled workers clean up.

All **51 integration tests and 3 adapter tests passed** locally on macOS with `make test-upload STRESS_MIB=2048`. The **2 GiB multipart upload** matched its SHA-256 checksum, with test-server resident memory growing from approximately **1.3 MiB to 6.3 MiB**. Five targeted ThreadSanitizer checks for concurrent uploads, cancellation, and shutdown also passed without reports. C++ syntax checks passed; Raspberry Pi measurements remain to be done.

The test harness provides HTTP health and WebSocket echo endpoints on the same event loop as the production upload handler. With an injected **750 ms** write or synchronization delay, the former synchronous handler delayed both replies by approximately **743 ms**. Background workers reduced those replies to **under 1 ms** in local tests; the regression bound is **250 ms**. These are simulated storage and loopback measurements, not Raspberry Pi HID measurements. Delay hooks and these extra endpoints exist only in the test harness.

The repository's [Linux workflow](.github/workflows/linux-upload.yml) builds the full server with `make all` and runs `make test-upload STRESS_MIB=2048` on Ubuntu 24.04 for pushes and pull requests. It can also be dispatched manually once the workflow is available on the default branch. This checks the Linux build without requiring Pi devices or deploying the server.

## Branch scope and integration

This branch covers upload buffering, multipart parsing, temporary-file handling, upload validation, error cleanup, and upload tests. Login/session management, authentication and audit internals, GPIO controls, dashboard redesign, and netboot remain in their existing workstreams.

Streaming begins at `MG_EV_HTTP_HDRS`, before Mongoose's usual `MG_EV_HTTP_MSG` callback. The upload handler calls an authorization hook before sending `100 Continue` or writing file data, and reports completed and failed uploads through an outcome hook. A missing authorization hook denies access.

The adapter in `src/upload_access.hpp` calls Feature 4's existing `auth_check` and `audit_log` when both `auth.hpp` and `audit.hpp` are available. Supplying only one header fails the build. This branch has neither module, so its adapter explicitly retains the prototype's **anonymous access** until Feature 4 is integrated. This change does not copy authentication modules or merge another feature branch.

When integrating Feature 4, preserve its `auth_init` and `audit_init` startup calls and its source-file entries in the Makefile. Keep the early upload authorization and outcome hooks: authentication only at `MG_EV_HTTP_MSG`, or audit calls in the removed whole-request handler, will miss streaming uploads.

Keep `upload_worker.cpp` in the build, use `upload_poll_timeout_ms()` for the event-loop timeout, and call `upload_shutdown()` after `mg_mgr_free()` while the upload-directory lock is still held. Worker threads never access Mongoose connections or invoke authentication/audit callbacks.

## Remaining limitations

- Raspberry Pi hardware deployment has not been validated here.
- A disk operation stuck in the operating system can delay that worker's cleanup and graceful shutdown. The worker continues to occupy an upload slot; the event loop remains available to other requests.

For hardware acceptance, build the full server and run `make test-upload STRESS_MIB=2048` on the Pi, placing test temporary files on the storage used for uploads via `TMPDIR`. Then upload through the browser while using video and keyboard/mouse controls, verify the stored checksum, and check interruption/restart behavior on the deployed service. The automated loopback checks do not exercise USB HID, video, or the Pi's actual SD/NVMe performance.
