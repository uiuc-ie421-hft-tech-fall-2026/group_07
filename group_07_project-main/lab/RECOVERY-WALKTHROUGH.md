# Recovery walkthrough

[UI06](../../plans/AGENT-TASKS-2026-12-19.md#ui06) exercises the checked-out browser UI with synthetic targets. Use Chromium at 1366 × 900 and at 390 × 844. At phone width, navigate with Tab, Enter, and the select controls' Home and End keys.

From `group_07_project-main/`, install Playwright in a Python virtual environment, then run the fixture.

```sh
python -m pip install playwright
python -m playwright install chromium
python lab/recovery_walkthrough.py
```

Use `--channel chrome` or `--channel msedge` to use that installed browser instead. The default fixture serves the checkout's HTML, CSS, and JavaScript through browser interception, with simulated sign-in and read responses. It requires no server or Docker. For real lab sign-in, start the [disposable Compose lab](README.md), keep its BMC access read-only and its agent unconfigured, and run `python lab/recovery_walkthrough.py --lab-port 8080`. Pass the configured `LAB_PORT` if it differs. Both modes substitute fleet, media, diagnosis, and Activity data. They block outgoing WebSocket connections and unexpected mutation requests and dismiss the boot confirmation.

| Screen | Steps and expected result |
| --- | --- |
| Sign in | Enter the fixture operator credentials and activate **Sign in**. The Rack page opens. |
| Servers | Use **Servers** and select `rack-a1`. Start **Read the drive**, switch to the `rack-a2` server card, and select `rack-a2` in the separate **Virtual media** server field. Release the delayed read for A. B's image stays selected, and A's media response does not appear under B. Read B and expand **Latest BMC events** to verify the PCI warning appears with B. |
| Boot preview | Use **Boot this image now** and check the confirmation for `rack-a2` and `rack-a2.iso`. Dismiss the confirmation before any boot request. |
| Diagnose | Use **Back to console** and **Diagnose**. At 390 px, open **Show or hide the console** first. Choose A, activate **Collect snapshot**, and choose B before releasing the response. Only evidence for B should appear while B is selected. Collect B's snapshot and check its PCI warning. |
| Activity and sign-out | Open **Activity**. The hub-wide log labels both synthetic records with their own target. On a narrow screen, use **Close console** to return to the header. **Sign out** returns to the login page. |
| Empty fleet | Open **Servers** in a new session with no synthetic targets. The empty state should explain how to configure a server and offer a reachable setup action. |

The runner exits with code 1 when either the delayed diagnosis or empty-state acceptance check fails and prints the finding. Neither a synthetic snapshot nor the confirmation preview establishes a boot or diagnosis on hardware.

## Browser observations

Chromium at 1366 x 900 and keyboard-only at 390 x 844 both completed sign-in, focus switching, media preview and cancellation, the B event check, Activity, and sign-out. After switching the media target to B, the delayed drive read for A did not overwrite B's media display. Under Diagnose, the delayed A snapshot was rendered while B was selected. A subsequent B snapshot showed B's evidence. At phone width the responsive Console panel was necessary to reach Diagnose and Activity.

The empty Servers page displayed instructions to edit `bmc-targets.ini` and restart the hub service. It offered no direct setup action. The default fixture ran to completion and reported both findings. The Compose-backed repeat could not start because the Docker Desktop engine returned HTTP 500. [Issue #190](https://github.com/ShadoHax/ie421fa26/issues/190) records the remaining acceptance checks. [Issue #199](https://github.com/ShadoHax/ie421fa26/issues/199) tracks the stale snapshot and [issue #200](https://github.com/ShadoHax/ie421fa26/issues/200) tracks the setup action.
