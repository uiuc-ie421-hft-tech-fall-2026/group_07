# AGENTS.md — operating contract for every agent in this repo

You are one of several agents (Devin, Claude, Codex) working here on behalf of multiple users.
Read this file fully before starting any task. It is the shared protocol; GitHub Issues is the
shared ledger. Neither is optional.

## Repository layout

- `group_07_project-main/` — all application code, services, web UI, tests, scripts
- `plans/` — design documents, issue registers, scope/status analyses; index in `plans/README.md`
- `hardware/` — schematics, PCB, chassis documentation
- Worktrees of this repo live under `.claude/worktrees/`; each agent works in its own

## Repositories and remotes

| Remote | Repository | Use |
|---|---|---|
| `origin` | `uiuc-ie421-hft-tech-fall-2026/group_07` (**public**) | All code, branches and new pull requests |
| `shadohax` | `ShadoHax/ie421fa26` (private) | Issue ledger and pre-migration history. Do not push new work here |

Check `git remote -v` before your first push. To move an older clone over:

```bash
git remote rename origin shadohax
git remote add origin https://github.com/uiuc-ie421-hft-tech-fall-2026/group_07.git
git fetch origin
```

`git remote rename` also moves branch upstreams to `shadohax`. Reset them before pushing with
`git branch --set-upstream-to=origin/<branch> <branch>`.

**Everything pushed to `origin` is public immediately**, including unfinished branches, commit
messages and pull request text. Deleting it later does not remove it from history or from other
people's clones. Before every push:

- Fetch, then read everything the push would publish:
  `git log -p -m HEAD --not --remotes=origin`.
- Look for credentials, invite links, private addresses, hostnames, login names, and logs or
  screenshots from the live system. If you find any, stop and ask the user.
- If the user has said not to push, that overrides the push rules below.

## Coordination protocol (required)

GitHub Issues on the private `ShadoHax/ie421fa26` is the single ledger of claimed and completed
work. Issues are turned off on `group_07`. Pass `-R ShadoHax/ie421fa26` to every `gh issue`
command, and write issue references in full (`ShadoHax/ie421fa26#N`) in commits and pull
requests, because a bare `#N` on `group_07` does not point at the ledger.

1. **Fetch first.** `git fetch origin` before anything. Someone — human or agent — may have
   pushed since your session started. If your branch is behind, integrate before writing code.
2. **Check the ledger before claiming.** `gh issue list -R ShadoHax/ie421fa26 --state open`. Read anything tagged
   `agent-claimed` or already assigned — that work is taken. Pick disjoint work or integrate first.
   Also read both consolidated status documents (`plans/SCOPE-VS-IMPLEMENTATION-2026-12-17.md` and
   `plans/OUTLINE-VS-IMPLEMENTATION-2026-12-17.md`, or their successors per `plans/README.md`)
   before choosing work: they carry the current feature-status picture, including what is already
   built, deployed, or live-verified. Also follow the [planning review](#reading-and-maintaining-the-plans)
   below before picking a task. Work that contradicts the evidence usually means a stale read.
3. **Claim before writing code.** Assign the issue to yourself and add the `agent-claimed` label
   with a comment stating your agent name, branch, and the files you expect to touch:
   `gh issue edit N -R ShadoHax/ie421fa26 --add-assignee @me --add-label agent-claimed`
   If no issue exists for the task, create it first, then claim it.
4. **Branch per task.** `agent/<issue>-<slug>` e.g. `devin/10-bridge-eligibility`.
   Never commit directly to `main` for task work (merge commits and protocol/docs updates excepted).
5. **Small scopes, file-disjoint.** Claims overlapping another active claim's files need the
   other owner's awareness — comment on their issue first.
6. **Push early, push often.** Push your branch to `origin` within the first hour and after every
   commit, once it passes the [public push check](#repositories-and-remotes).
   Unpushed work is invisible and uncoordinated work collides — this has already happened once.
7. **Never force-push** any branch you did not create. Never rewrite shared history.
8. **Updating the status documents is part of done.** When your work changes the truth a row
   states — a merge makes it Built, a deploy makes it Deployed, a dated hardware verification
   makes it Live — update that row in both scope documents in the same commit or one immediately
   following. Keep edits scoped to the rows your work affects: these are the two highest-contention
   files in the repository, so minimal diffs, no wholesale restructuring, no rewriting other rows,
   and if a concurrent agent landed first, fetch and reapply rather than merging blind. If no row
   covers your work, add one in the existing style. A status word may only move when the strict
   vocabulary below is honestly met. When in doubt, leave it low. In the same pass,
   maintain the affected planning entries using the rules below.
9. **Release or renew claims.** When done or stopping: remove `agent-claimed`, comment status.
   A claim with no commit activity for 48h is stale and may be reclaimed — comment first.
10. **Semantic conflicts happen.** Textual merges can be clean while behavior conflicts.
   When integrating another agent's overlapping work, read both sides' intent and verify the
   composition with tests. Never resolve by picking one side wholesale.

## Reading and maintaining the plans

Before claiming, check the current set in [plans/README.md](plans/README.md). Read the
progress report and the relevant rows of **each** linked guide alongside both consolidated
status documents. Start with the target, follow its task IDs and dependencies, then check
the applicable manual steps. Check GitHub again for ownership. An unchecked box is a
proposal and a checked box records a result. Neither reserves work.

| Read | Maintain when something changes |
|---|---|
| [Project progress](plans/PROJECT-PROGRESS-2026-12-19.md) | Add a dated change for a milestone, release, blocker or shift in what to do next. Preserve the original observation and its date. |
| [Feature map](plans/FEATURE-MAP-2026-12-19.md) | Link each new or changed target to its brief, manual proof and issue. Update the remaining acceptance boundary when evidence lands. |
| [Agent tasks](plans/AGENT-TASKS-2026-12-19.md) and [specific instructions](plans/AGENT-TASKS-SPECIFIC-2026-12-19.md) | Read both versions of the card. Keep IDs, anchors, titles, priorities, prerequisites, checkboxes, shared instructions and handoff requirements aligned. Update detailed entry points, fixture steps and assertions when the code changes. |
| [Physical installation](plans/MANUAL-CHECKLIST-2026-12-19.md) and [operator acceptance](plans/REMOTE-ACCEPTANCE-2026-12-19.md) | Update W steps for work requiring a person at the equipment. Put software procedures and approval decisions under R. Record dated evidence and the tested release. Keep skipped steps open. Consult W08 before any T5 work on these boards. |
| [Hardware checklist](plans/HARDWARE-CHECKLIST-2026-12-19.md) | Track hardware-branch CAD, PCB, switch, fit and fabrication holds here. Keep software tied to real devices in the two task lists. Coordinate cross-branch evidence with the owner of the affected branch. |

When handing off, apply step 8 to the affected entries only. Cite the issue, tested ref,
observed result, skips and remaining gate. Check off a card in both lists only when its
stated deliverable and verification are complete. A completed offline card can leave
manual acceptance open. Never infer Live from its checkbox. Use the existing ID when
splitting work into follow-ups, give new cards unique IDs, and update group counts,
cross-links and the feature map together. Keep old links usable when a plan is superseded.
Check both directions of each changed link, run `git diff --check` and `make test-repo`
from the application directory, then report the affected IDs when releasing the claim.
Do not rewrite unrelated rows or copy private operational records into these plans.

## Commit machinery (read carefully — this is nonstandard)

`.githooks/pre-commit` runs the **full regression suite in WSL Ubuntu-22.04 against staged files**.
Every commit takes minutes. Run commits in the background and meanwhile do other work.

Required environment for `git commit` to work correctly with the hook (git-bash):

**CRITICAL — the exports must be evaluated at the worktree ROOT (the directory containing
`group_07_project-main/`), never inside the application directory.** If `$(pwd -W)` resolves to
`.../group_07_project-main`, the relative `.githooks` path no longer resolves and git commits
with NO hook at all — silently, with a clean-looking two-line log. It happened: three untested
commits, one of which also recorded mass tree deletions because `git add` ran under the wrong
`GIT_WORK_TREE`. Stage all files BEFORE exporting anything; never run `git add`/`git rm` under
the exported env. After committing, verify the hook actually ran: the output must contain
"Running the full regression suite against staged files" and be large (~150 KB). A commit log of
a few lines means the hook was bypassed — do not push it.

```bash
cd <worktree-root>   # the dir with group_07_project-main/ in it — REQUIRED
export MSYS_NO_PATHCONV=1
export GIT_DIR=$(cygpath -m "$(git rev-parse --git-dir)") GIT_WORK_TREE=$(pwd -W)
export WSLENV="GIT_DIR/p:GIT_WORK_TREE/p:GIT_INDEX_FILE/p"
git commit --author="Beyond <alshjei@gmail.com>" -F ./.git-msg.txt   # relative or cygpath -m path, never bare /tmp/...
```

The argon2 development package (`libargon2-dev` in the WSL distro) provides the headers and
library the C++ build needs; no extra include paths are required. An older version of this dance
exported `CPATH`/`LIBRARY_PATH`/`LD_LIBRARY_PATH` pointing at `/root/.cache/kvm-dev/argon` —
do not do that. gcc tolerates a nonexistent `CPATH` entry but fails hard on an inaccessible one
(`cc1plus: error: ...: Permission denied`), and `/root` is not traversable by the unprivileged
WSL user, so those exports break every compile. If a machine genuinely needs a nonstandard
argon2 location, point the variables there; otherwise leave them unset.

**CRITICAL — test isolation rule, learned the hard way:** the hook exports
`GIT_DIR`/`GIT_WORK_TREE`/`GIT_INDEX_FILE` into the test environment. Any test that shells out
to `git` (fixture repos, etc.) **must strip all `GIT_*` variables from the subprocess
environment**. Otherwise the fixture's `git init`/`git config` run against the real repository —
this actually happened and wrote `core.bare=true` plus a fake identity into the live config,
breaking all worktree operations. See `tests/test_release_deploy.py` for the correct pattern.

**Merge commits:** git fires `pre-merge-commit`, not `pre-commit`, for commits git merge creates
internally. The shim in `.githooks/` covers this, but the safer habit is
`git merge --no-commit --no-ff` followed by an explicit `git commit` through the dance above —
same as any other commit, and the hook output is visible in the log.

## Tests

- **Python (authoritative — run in WSL):**
  `MSYS_NO_PATHCONV=1 wsl.exe -d Ubuntu-22.04 -- bash -c "cd /mnt/c/Users/alans/Downloads/IE421FA26/.claude/worktrees/main/group_07_project-main && PYTHONPATH=tests python3 -m unittest -v test_NAME"`
  (Windows-native Python has documented baseline noise; WSL results are the ones that matter.)
- **Frontend (Windows is fine):**
  `cd group_07_project-main && node --test tests/console_ui.test.cjs tests/frontend/bmc_console.test.cjs tests/frontend/app.test.cjs`

## Deployment runbook

The hub is reached over Tailscale with SSH key auth. Its address and login are not recorded in
this public repository. Get them from a teammate and keep them in `hub.env` inside the shared Git
directory, where every worktree can read the file and Git cannot commit it:

```bash
# <git common dir>/hub.env
KVM_HUB_SSH=<user>@<address>
KVM_HUB_IP=<address>
KVM_HUB_HOST=<HTTPS hostname>
```

Load it in the same shell before any command below. If it is missing, ask the user; do not guess
or paste the values into tracked files:

```bash
source "$(git rev-parse --git-common-dir)/hub.env"
```

**Deploy committed HEAD:**

```bash
bash group_07_project-main/scripts/deploy_to_hub.sh "$KVM_HUB_SSH"
```

- Only **committed** files deploy — the archive is built from the git ref, never the working tree.
  Uncommitted edits never reach the hub.
- Activation restarts only services whose files changed. Expect console sessions and the web UI
  to blip for a few seconds — warn the user before deploying.
- `kvm-uplink` restarts only when its own files change (intended behavior, #15).
- `--stage-only` copies without activating (useful when the user must activate manually).
- **Rollback on the hub:** `sudo /opt/pikvm/scripts/activate_release.sh --rollback` —
  the previous release stays on disk.

**Post-deploy verification checklist:**

```bash
ssh "$KVM_HUB_SSH" "readlink /opt/pikvm; systemctl is-active kvm-web kvm-hub; systemctl list-units --failed --no-legend; python3 /opt/pikvm/scripts/startup_state_report.py"
curl -skI --resolve "$KVM_HUB_HOST:443:$KVM_HUB_IP" "https://$KVM_HUB_HOST/" | head -3
# Only when the BMC sidecar is configured and expected on this installation:
ssh "$KVM_HUB_SSH" "curl -fsS --max-time 3 http://127.0.0.1:8002/fans"
```

Treat `kvm-web`, `kvm-hub` and the HTTPS response as core readiness. In the startup report,
review `summary.missing_required_units`, `failed_units` and `restart_risks` before calling a
release healthy. Check optional services against this installation's configuration: an absent
camera or disabled optional timer is not a failed core service. An `active_disabled` sidecar
is running now but will not return after restart; resolve that startup risk with the operator.
Fan control runs inside `kvm-bmc`, not a standalone `kvm-fancontrol` unit. When the sidecar is
expected, inspect its `/fans` result (`mode`, `engaged`, `fault`, `observed_at`) for fan-control
intent and freshness; a running unit alone does not confirm safe ownership or hand-back.
Note: bare `localhost` fails the TLS handshake on the hub (no SNI) — use the resolve form above.

## Live-system safety rules (hard constraints)

- The hub is **production**. It runs real fan control and consoles for real servers.
  No service restarts, config edits, or experiments outside a deploy without explicit user approval.
- X9/X10 are **live servers**. Never issue power actions, reboots, or virtual-media state changes
  without explicit user approval for that specific action. Read-only BMC inventory queries are fine.
- Never commit secrets. Never log credentials. The hub's sudo configuration is a
  deliberate user choice — do not "fix" it.

## Documentation culture

- Significant status/analysis documents go in `plans/` with a dated filename and an entry in
  `plans/README.md`. The consolidated feature-status picture lives in
  `plans/SCOPE-VS-IMPLEMENTATION-2026-12-17.md` and `plans/OUTLINE-VS-IMPLEMENTATION-2026-12-17.md`;
  every agent reads them before claiming work and maintains them as work lands (protocol steps 2
  and 8). They drift stale within hours in a multi-agent repo — the maintenance obligation, not
  any single sweep, is what keeps them honest.
- Open design questions live in `plans/KVM-ISSUES-2026-12-16.md` (or its successor register) —
  check before assuming something is unspecified.
- **Status vocabulary is strict.** *Live* means verified end-to-end on real hardware through
  the product's own path, with a dated record. Running on the production hub is not Live.
  Passing tests is not Live — the suites run against fakes. A manual or hand-driven success
  is evidence of the machine's capability only, never of the product path. Never inflate
  status in docs, issues, commits, or conversation — this project has been burned by it.
- Do not copy operational details (IP addresses, hostnames, login names, network topology,
  credential paths) into tracked files, GitHub issues, comments, pull requests or commit messages.
  The code repository is public. Refer to `hub.env` or ask the user instead.
