# Recovery walkthrough

[UI06](../../plans/AGENT-TASKS-2026-12-19.md#ui06) exercises the checked-out browser UI with synthetic targets. Use Chromium at 1366 × 900 and at 390 × 844. At phone width, activate controls with Tab and Enter.

From `group_07_project-main/`, install Playwright in a Python virtual environment, then run the fixture.

```sh
python -m pip install playwright
python -m playwright install chromium
python lab/recovery_walkthrough.py
```

Use `--channel chrome` or `--channel msedge` to use that installed browser instead. The default fixture serves the checkout's HTML, CSS, and JavaScript through browser interception, with simulated sign-in and read responses. It requires no server or Docker. For real lab sign-in, start the [disposable Compose lab](README.md), keep its BMC access read-only and its agent unconfigured, and run `python lab/recovery_walkthrough.py --lab-port 8080`. Pass the configured `LAB_PORT` if it differs. Both modes substitute fleet, media, BMC events, diagnosis, and Activity data. They block outgoing WebSocket connections and unexpected mutation requests and dismiss the boot confirmation.

| Screen | Steps and expected result |
| --- | --- |
| Sign in | Enter the fixture operator credentials and activate **Sign in**. The Rack page opens. |
| Servers | Use **Servers** and select `rack-a1`. Start **Read the drive** and switch to the `rack-a2` server card. The **Virtual media** field follows the server focus and selects B's image. Release the delayed read for A. The browser requests B's drive status automatically and shows B's image. Expand **Review BMC events** in the selected-server panel. The reader labels the log `Recent events · rack-a2`, shows B's PCI warning, and does not attribute A's fan event to B. |
| Boot preview | Use **Boot this image now** and check the confirmation for `rack-a2` and `rack-a2.iso`. Dismiss the confirmation before any boot request. |
| Diagnose | Use **Back to console**, open `/#console=rack-a1`, then open **Diagnose**. At 390 px, open **Show or hide the console** first. Verify the snapshot target follows A. Activate **Collect snapshot**, then navigate to `/#console=rack-a2` before releasing A's response. B should be selected and the evidence area should stay empty until B's snapshot arrives. Collect B's snapshot and check its PCI warning. |
| Activity and sign-out | Open **Activity**. The hub-wide log labels both synthetic records with their own target. On a narrow screen, use **Close console** to return to the header. **Sign out** returns to the login page. |
| Empty fleet | Open **Servers** in a new session with no synthetic targets. Tab to **View server setup instructions** and open it. Check the administrator access requirement, then use **Close instructions** and verify the instructions close. |

An unsuccessful check makes the runner exit with an error. Hardware acceptance is tracked separately in [R03](../../plans/REMOTE-ACCEPTANCE-2026-12-19.md#r03).

## December 19 browser observations

Chromium at 1366 x 900 and keyboard-only at 390 x 844 both completed sign-in, focus switching, media preview and cancellation, the B event check, Activity, and sign-out. After switching the media target to B, the delayed drive read for A did not overwrite B's media display. Under Diagnose, the delayed A snapshot was rendered while B was selected. A subsequent B snapshot showed B's evidence. At phone width the responsive Console panel was necessary to reach Diagnose and Activity.

The empty Servers page displayed instructions to edit `bmc-targets.ini` and restart the hub service. It offered no direct setup action. The default fixture ran to completion and reported both findings. The Compose-backed repeat could not start because the Docker Desktop engine returned HTTP 500. [Issue #190](https://github.com/ShadoHax/ie421fa26/issues/190) recorded the fixture. [Issue #193](https://github.com/ShadoHax/ie421fa26/issues/193) covered the stale snapshot and [issue #200](https://github.com/ShadoHax/ie421fa26/issues/200) covered the setup action.

## December 20 browser observations

Chromium passed the synthetic walkthrough at 1366 × 900 and keyboard-only at 390 × 844 on the UI at `abd7b40`. Server focus selected B's media and automatically refreshed B's drive after the delayed A response. The named console selected B for diagnostics and discarded the late A snapshot. The empty fleet's setup instructions opened and closed by keyboard. The Compose-backed repeat and R03 remain open. [Issue #253](https://github.com/ShadoHax/ie421fa26/issues/253)

## December 20 event-review reconciliation

Chromium passed the reconciled synthetic walkthrough at 1366 × 900 and keyboard-only at 390 × 844, followed by the empty-fleet keyboard check, with `python lab/recovery_walkthrough.py --channel chrome`. The run opened **Review BMC events**, received a server-correlated synthetic response for `rack-a2`, displayed B's PCI warning, and discarded the delayed `rack-a1` events response after focus moved rather than attributing A's fan event to B. It preserved the late media and diagnostic rejection checks and found no unexpected mutation requests. This evidence is synthetic and applies only to the tested composition: the application UI and static assets at `59721f3` plus this fixture reconciliation. It is not hardware or Live evidence. The Compose-backed repeat and R03 remain open.
