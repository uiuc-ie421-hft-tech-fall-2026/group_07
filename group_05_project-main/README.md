# group_05_project

## Team
---

<img src="assets/shaan.jpeg" alt="Shaan-Om Patel" width="150" style="border-radius:10px;">

**Shaan-Om Patel - Team Leader**

I’m a student at the **University of Illinois Urbana-Champaign** currently in my third year pursuing a **B.S. in Computer Science**. In the summer of **2025**, I interned at **Nokia** as a **Software Platform Developer Intern**, where I worked on **low-level bring-up software for service routers**. Beyond this, I’m really interested in **agentic AI** and **embedded systems**. I plan to go on to attain an **M.S. in Computer Science** after graduation. I am currently seeking **summer 2026 software internship positions**.  

**[LinkedIn](https://linkedin.com/in/shaan-om-patel)** · **[GitHub](https://github.com/shaanompatel)** · **[Email](mailto:shaanom2@illinois.edu)**

---

<img src="assets/aarav.jpg" alt="Aarav Agarwal" width="150" style="border-radius:10px;">

**Aarav Agarwal**

I’m a third year student at the **University of Illinois Urbana-Champaign** pursuing a **B.S. in Mathematics & Computer Science**. In **summer 2025**, I interned at **Garmin** as an **Embedded Software Engineering Intern** on the networking team, where I **implemented LTE modem drivers to bypass policy logic and high level software** and **built a CLI tool for modem prototyping and testing**. My interests include **reinforcement learning**, **embedded systems**, and **ML systems & optimization**. After earning my B.S., I plan to pursue an **M.S. in Computer Science** after graduation. Currently, I am seeking **summer 2026 software engineering or research internships**. I love building from scratch, whether that's low-level drivers or end-to-end ML prototypes, and I'm always happy to connect!

**[LinkedIn](https://linkedin.com/in/aarava)** · **[GitHub](https://github.com/AaravAgarwal)** · **[Email](mailto:aarav3@illinois.edu)**

---

<img src="assets/rishabh.png" alt="Rishabh Gaur" width="150" style="border-radius:10px;">

**Rishabh Gaur**

I’m a junior at the **University of Illinois Urbana-Champaign**, pursuing a **B.S. in Computer Science + Economics**. In **summer 2025**, I interned at **Lineaje** as a **Software Engineering Intern**, where I worked on **application security systems** and **agentic AI services**. Earlier, at **Affluent Technologies**, I joined as **Employee #1**, developing **backend systems for LLM-generated email campaigns** and helping ship our product in under **three months**. I’m interested in **AI systems**, **infrastructure**, and **software reliability**, and I enjoy building tools that make complex systems easier to use and scale. After completing my **B.S.** in May 2027, I plan to pursue an **M.Eng. in Computer Science**, and I’m currently seeking **spring or summer 2026 software engineering internships**. **Feel free to reach out!**

**[LinkedIn](https://linkedin.com/in/rgaur5)** · **[GitHub](https://github.com/rgaur5)** · **[Email](mailto:rgaur2@illinois.edu)**

## Project Overview
Our project implements a software-defined Keyboard-Video-Mouse (KVM) over IP system, using a Raspberry Pi 4 for remote management of a target machine. By utilizing the Linux USB Gadget subsystem, our Pi emulates a hardware device, allowing a remote user to control a target computer through the Pi as if they were physically present.



<figure>
  <img src="assets/hardware_setup.png" alt="A description of the image" width="700">
  <figcaption>KVM Hardware Setup</figcaption>
</figure>



## Industry Analysis
Datacenter downtime can be one of the largest drains on the bottom line of compute-oriented businesses. In 2024, a joint study between [Oxford Economics and Cisco](https://www.oxfordeconomics.com/resource/the-hidden-costs-of-downtime-the-400b-problem-facing-the-global-2000/) estimated that, among the Global 2000 enterprises, an hour of server downtime cost, on average, just above half a million dollars – that’s equivalent to roughly $10,000 per minute. 

It’s also well known that within the blossoming AI datacenter market human labor can be the dominant cost driver. [Industry estimates](https://www.vertiv.com/en-us/about/news-and-insights/articles/educational-articles/the-cost-impact-of-ai-data-center-design-build-and-operations/) put labor – which includes salaries, training, benefits, and operational overhead – at roughly 40-60% of ongoing data center expenses. At the same time, the incoming talent pipeline just hasn’t kept pace with the AI-driven expansion in capacity. Those same estimates suggest that 71% of data center operators are deeply concerned about staffing issues and have reported difficulty finding qualified candidates, underscoring a shortage in critical operations roles. As AI workloads push higher rack densities and more specialized support infrastructure, we, as technologists, need to start investing in the systems that minimize hands-on interventions and maximize the effectiveness of on-site staff to maintain reliability and control cost.

That raises the fundamental question we tried to address with this project: Could there be a system that materially cuts median-time-to-repair and labor burden by making server maintenance a remote-first workflow?


## Business & Engineering Impact
We believe our KVM-over-IP system can be the answer to existing weaknesses in datacenter maintenance. Our system would act as a ‘universal’ method of control, and one that does not depend on the target machine’s OS being healthy nor on-site staff being present to deal with low-level maintenance. For example, when a machine is hung in BIOS, misconfigured, or completely powered off, traditional methods (i.e. SSH, remote desktop protocol, etc.) are useless. Our design, however, would still work because it presents itself as true USB peripherals, can physically toggle power via GPIO, and streams the actual HDMI output with low latency (see below for technical details). In practice, this means faster incident response and recovery: one can get quickly into firmware menus, reinstall/repair from a virtual ISO, run offline diagnostics, or power-cycle a target machine after a single-time setup of our KVM-over-IP.

The second-order effect of all of this is increased efficiency in business operations. In data centers, ‘truck rolls’ (the process of sending a technician to plug in a crash cart/swap media/press a button) are slow and expensive, and they don’t scale when trying to manage many machines. With our method of virtualizing HID input, video, and storage, these manual interventions become 1) an auditable, network-accessible workflow and 2) necessary in a smaller subset of cases. The result is reduced downtime, a more business-needs oriented approach on maintenance issues, and an on-site footprint that’s significantly smaller. 

With the recent rise in GPU clusters and the massive datacenters that house them, we think this project is of *phenomenal* value, especially to the often remote sites that foundational model labs tend to build on. We’ve also heard about the increased need for on-the-ground maintenance fleets across the AI industry, and we believe this KVM-over-IP system can be the perfect complement to these maintenance teams, who can (with our tool) focus more deeply on true hardware issues rather than out-of-band management.

## System Architecture

The Raspberry Pi 4 utilizes its Broadcom BCM2711 SoC and a USB 2.0 On-The-Go (OTG) port to act as a peripheral device rather than a host. This setup, managed via the Linux DwC2 controller, allows the Pi to present itself to the target machine as a composite USB device.

We built our software stack on a C++ backend using the Mongoose networking library. Our system architecture is divided into three layers as follows:

- Hardware Peripheral Layer: The Pi 4 connected to the target via USB-C for data and a USB HDMI bridge for video.
- Backend Layer: C++ application managing ConfigFS (USB descriptors), V4L2 (video), and NBD (network block device) kernel modules.
- Control Layer: A web-based WHEP video player and a standalone C++ binary for remote raw disk access.

## Initialization and Systemd Services
Our system is managed by four systemd services that prepare the Linux kernel environment.:

- kvm-usb.service: Runs usb_gadget.sh to configure the USB controller via ConfigFS. It creates two HID functions (Keyboard/Mouse) and one Mass Storage function.
- kvm_nbd.service: Loads the nbd kernel module to support partitioned network drives.
- kvm_stream.service: Runs start_stream.sh to initialize the HDMI bridge and start the MediaMTX video server.
- kvm-web.service: Starts the primary C++ backend process.

The services utilize ConfigFS, a Linux pseudo-filesystem used to "build" USB hardware in software. By creating directories in ```/sys/kernel/config/usb_gadget/```, the kernel is instructed to allocate resources for specific USB functions.

## HID Input

Keyboard and mouse emulation is handled by writing raw HID reports to ```/dev/hidg0``` and ```/dev/hidg1```. 
- The frontend, ```app.js```, utilizes the Pointer Lock API to capture relative mouse movement. This allows the user to move the remote cursor without the local cursor hitting screen boundaries. 
- The frontend loads hid_mappings.csv to map browser ```event.code``` strings to USB HID usage IDs to track the keys pressed on a physical keyboard to send to the remote computer.
- Events are sent over WebSockets. The backend translates these into 8-byte keyboard reports or 4-byte mouse reports. 
- All mouse input (scroll wheel position, mouse coordinates, left/right buttons) and all keyboard input, including whether up to six keys are pressed simultaneously, is sent to the target device via these reports.

```cpp
void send_mouse_report(uint8_t buttons, int8_t dx, int8_t dy, int8_t wheel) {
    uint8_t report[4] = {buttons, (uint8_t)dx, (uint8_t)dy, (uint8_t)wheel};
    write(g_mouse_fd, report, 4);
}
```
_Pseudocode highlighting how messages are structured for mouse status_ 


<figure>
  <img src="assets/mouse_movement.png" alt="A description of the image" width="800">
  <figcaption>Diagram showing the data’s path during mouse movement</figcaption>
</figure>

## GPIO Hardware Control

For true "hardware-level" access, we wanted our system to be capable of controlling the target machine even when the operating system is frozen or the machine is completely powered off. This is implemented through the Pi's GPIO (General Purpose Input/Output) pins.

At startup, the backend parses ```config/gpio_pinout.conf``` to determine which physical pin is mapped to the power function. The pin is then initialized to an Output state.

The backend utilizes the ```pinctrl``` utility to manage pin states without requiring kernel-level programming. The process is handled in the ```/api/power``` endpoint, following a sequence to ensure a valid signal imitating the "button press":

- Set High (op dh): The pin is set to a "Driven High" state to ensure it is not floating.
- Pull Low (dl): The pin is driven to 0V (Ground). This simulates the user physically pushing the button down.
- Hold: The backend executes ```usleep(200000)```, which imitates a user holding the button down. This 200ms duration is the industry-standard "short press" window recognized by ATX power supplies.
- Release (dh): The pin is driven back to High, simulating the button being released.

<figure>
  <img src="assets/power.png" alt="A description of the image" width="800">
  <figcaption>Power Setup for a Pi 4B Target</figcaption>
</figure>

## USB Storage Virtualization

<figure>
  <img src="assets/storage.png" alt="A description of the image" width="800">
  <figcaption>Diagram showing setup for USB Storage</figcaption>
</figure>

Our system serves storage to the target via the Mass Storage Gadget. It supports two sources:

### Disk Images

Users upload nonempty `.iso` or `.img` files (case-insensitive) up to **10 GiB** through the web interface. The browser sends the file directly as the HTTP request body. The backend writes incoming data to a temporary file as it arrives and releases consumed network data, so upload memory remains bounded instead of growing with the image size.

Use **64-bit Raspberry Pi OS** to support the full 10 GiB limit. The server accepts up to four simultaneous uploads and times out an upload after 30 seconds without receiving file data.

Filenames must start with an ASCII letter or number and contain only ASCII letters, numbers, spaces, dots, underscores or hyphens, with a maximum of 255 characters and no `..` sequences. For example, `Ubuntu 24.04.iso` is accepted.

An image becomes available in the file list only after the complete upload has been written successfully and published atomically. Temporary files are removed on upload failure, disconnect, timeout, or graceful server shutdown. Abrupt process termination or power loss can leave hidden `.upload-*` temporary files. Uploading a filename that already exists returns HTTP `409` without overwriting the existing image; choose a new name or explicitly delete the old image first. Completed files can then be mapped to the gadget's Logical Unit Number (LUN).

The upload API accepts `POST /api/upload?filename=<URL-encoded-name>` with `Content-Type: application/octet-stream`, a `Content-Length` header, and the raw file contents. Multipart and chunked transfer encoding are not supported. For example:

```bash
curl --fail-with-body \
  -H 'Content-Type: application/octet-stream' \
  --request POST --upload-file installer.iso \
  'http://<pi-ip>:8000/api/upload?filename=installer.iso'
```

Successful uploads return JSON with `status: "ok"`, `filename`, and `size` in bytes. Errors return a non-success HTTP status and JSON with `status: "error"` and a `message`, which the web interface displays.

#### Upload validation

The upload integration tests require Python 3 and a POSIX C/C++ toolchain. They run the production upload handler on a loopback server without Raspberry Pi hardware:

```bash
make test-upload
```

For an additional 2 GiB upload that checks the saved file's checksum and monitors server memory usage:

```bash
make test-upload STRESS_MIB=2048
```

The tests use temporary files and remove them afterward. The larger check requires at least 2 GiB of free space in the system's temporary directory.

#### Streaming upload changes

Previously, the upload endpoint waited for Mongoose to receive the entire multipart request before writing the image. The 1 MiB file-output buffer did not limit the memory used to receive a large ISO. Uploads now consume incoming data incrementally and write it to disk throughout the transfer.

| File | Change |
| --- | --- |
| `src/upload_handler.cpp` and `src/upload_handler.hpp` | Added a dedicated streaming handler with filename and request validation, a 10 GiB size limit, four-upload concurrency limit, 30-second idle timeout, partial-file cleanup, and atomic publication without overwriting existing images. Disk write and synchronization failures return errors. |
| `src/main.cpp` | Routed upload events through the new handler, removed the buffered multipart implementation and conflicting buffer definitions, and added graceful shutdown so active uploads are cleaned up on SIGINT/SIGTERM. |
| `web/app.js` | Sends the selected file directly, validates filenames and sizes, keeps upload status visible, disables the picker and upload button during transfer, and displays server errors. |
| `Makefile` | Uses consistent 64 KiB I/O chunks and a 256 KiB receive-buffer cap, builds the upload handler, and provides the `test-upload` target. |
| `tests/upload_server.cpp` and `tests/test_upload.py` | Added a portable HTTP integration harness and tests covering checksums, memory usage, fragmented requests, validation, concurrent uploads, filename collisions, interruptions, timeouts, disk failures, pipelining, and shutdown cleanup. |

**Validation:** All 24 integration tests passed locally on macOS with `make test-upload STRESS_MIB=2048`. The 2 GiB transfer produced a matching SHA-256 checksum while the upload test server's resident memory stayed around 1.1–1.4 MiB. JavaScript parsing, C++ syntax checks for the changed server code, and `git diff --check` also passed. These results cover the production upload handler in the portable harness; the full Linux server build and Raspberry Pi hardware deployment have not been validated here.

**API compatibility:** External callers must use the raw-body upload API described above. The old multipart request format is no longer accepted; the bundled browser interface has been updated to match.

Disk writes and the final file synchronization still run in the server's event loop. Memory usage is bounded, but slow storage can still delay other control requests during an upload.

### Network Block Device (NBD) Bridge
The native C++ client, usb_client, allows a physical drive on the user's computer to be shared with the target machine.

- Access: On Windows, the client uses CreateFileA with ```FSCTL_LOCK_VOLUME``` for raw sector access.
- Data Transfer: Sectors are streamed over TCP using the NBD protocol, which is used to forward a block device (such as USB Drives) from one machine to another.
- Kernel Bridge: The Pi backend runs nbd_thread_func, which uses ```ioctl(nbd, NBD_SET_SOCK)``` to link the network socket to the Linux kernel NBD driver (```/dev/nbd0```).

```cpp
void nbd_server_loop() {
    while (true) {
        request = read_nbd_request(client_socket);
        if (request.type == READ) {
            data = read_physical_sector(request.offset, request.length);
            send_nbd_reply(client_socket, data);
        } else if (request.type == WRITE) {
            write_physical_sector(request.offset, request.data);
            send_nbd_reply(client_socket, SUCCESS);
        }
    }
}
```

_Pseudocode showing the NBD Loop_

NBD operations run in a dedicated POSIX thread, with a mutex to prevent our system from entering a corrupted state during mount/unmount operations.

### The UDC Cycle
To change storage sources, our system has to trigger a USB re-enumeration on the target machine, since the USB Mass Storage Gadget cannot update its backing file when the device is "plugged in". The process goes as follows:

- Unbind: Write an empty string to the UDC (USB Device Controller) node to logically disconnect.
- Update: Write the new path to the gadget's LUN file node.
- Rebind: Write the hardware UDC name back to the gadget node to reconnect.

## Video Processing and Streaming

<figure>
  <img src="assets/stream.png" alt="A description of the image" width="800">
  <figcaption>Video Streaming Pipeline</figcaption>
</figure>


The video pipeline is designed to eliminate the buffering delays found in HLS or RTSP protocols. It features these 4 parts:

- Initialization: init-csi.sh sets the EDID, or Extended Display Identification Data, to the HDMI bridge. It queries and applies DV timings using v4l2-ctl to match the target machine's output resolution.

- Hardware Encoding: FFmpeg captures the raw pixel format, or UYVY422, signal from ```/dev/video0```. It uses the h264_v4l2m2m hardware encoder to compress video, maintaining low CPU usage.

- Distribution: The encoded stream, using the H.264 video codec, is pushed to MediaMTX, which acts as a WHEP (WebRTC-HTTP Egress Protocol) server. WHEP utilizes UDP-based transport to deliver sub-100ms latency. We use WHEP since it prioritizes keeping the stream current over keeping the video perfect, so lagging frames do not cause buffering/delays.

- Watchdog: A watchdog script monitors the FFmpeg log for frame stalls. If no new frames are detected for 1.5 seconds, the script kills the process, clears device locks via fuser, and re-initializes the hardware.

```bash
while true; do
    current_frame=$(get_frame_count_from_log)
    
    if [ "$current_frame" -eq "$last_frame" ]; then
        stalls=$((stalls + 1))
        # If frozen for 6 checks (1.5s), the hardware bridge is stuck
        if [ $stalls -ge 6 ]; then
            fuser -k -9 /dev/video0 # Force clear hardware lock
            restart_ffmpeg()
        fi
    else
        stalls=0 # Reset on successful frame
    fi
    sleep 0.25
done
```
_Pseudocode showing the watchdog loop_

### Future Work
Going forward, we think the highest-impact engineering work is turning this from a single-node prototype to a production-ready platform. To us, that means stronger security boundaries, better observability, and lifecycle management at the level of an entire compute fleet, so that users can have several target devices that can be maintained and audited consistently.

One promising direction is LLM-assisted maintenance and recovery. Because the Pi sits just outside the target machine's OS, it can observe and even act on the signals that remain available during failures. That includes the live HDMI output (which, in turn, means boot screens, BIOS menus, kernel panics), NBD I/O behavior, and GPIO-level power events. The long-term vision would be building out a tool-using agent that 1) continuously summarizes these low-level signals to truly understand an incident and continuous state of the target machine, 2) reasons about the right response playbook, and 3) executes bounded actions to correct the aforementioned incident, while producing an auditable explanation of what it did and why. 

Another complementary direction is integrating an IPMI control path, assuming the target hardware exposes a Baseboard Management Controller (BMC) over Ethernet. This adds value to our device because it gives us another out-of-band channel that is purpose-built for fleet operations: instead of relying only on GPIO wiring for power control, we can issue authenticated power-cycle/reset commands through the BMC, and we can continuously ingest hardware health telemetry (temperatures, fan speeds, voltages) and event logs. We believe this will help strengthen observability and root-cause analysis of issues, potentially even at the bare-metal level. This also means making our KVM-over-IP system more scalable and reliable: IPMI handles “network-native” actions and monitoring on server-class machines, while our existing Pi integration remains the go-to for the cases IPMI cannot solve consistently (i.e. BIOS interaction via HDMI, deterministic HID input, virtual media/storage workflows).

---

## Installation

To set up the PiKVM software, clone the repository and run the installation script:

```bash
git clone https://gitlab.engr.illinois.edu/ie421_high_frequency_trading_fall_2025/ie421_hft_fall_2025_group_05/group_05_project.git
cd group_05_project
chmod +x install.sh
sudo ./install.sh
```

## Usage

### Web Interface
Once the installation is complete, you can access the KVM interface via a web browser.
1. Identify the IP address of your Raspberry Pi.
2. Navigate to: `http://<pi-ip>:8000`

*(Replace `<pi-ip>` with the actual IP address of your Raspberry Pi)*

<img src="assets/interface.png" alt="Rishabh Gaur" width="400" style="border-radius:10px;">

### Monitoring & Troubleshooting
The system runs four core services. You can check their status to ensure everything is running correctly:

* **`kvm-stream`**: Handles the video feed.
* **`kvm-web`**: Manages the web server interface.
* **`kvm-usb`**: Handles keyboard, mouse, and USB drive emulation.
* **`kvm-nbd`**: Enables network block devices

To check the status of a service:
```bash
sudo systemctl status kvm-stream
sudo systemctl status kvm-web
sudo systemctl status kvm-usb
sudo systemctl status kvm-nbd
```

To see more detailed logs:
```bash
journalctl -u kvm-stream
journalctl -u kvm-web
journalctl -u kvm-usb
journalctl -u kvm-nbd
```

## Uninstallation

To remove the software and services:

```bash
chmod +x uninstall.sh
sudo ./uninstall.sh
```







