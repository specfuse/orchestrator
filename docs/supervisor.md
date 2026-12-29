# The supervisor: driving every approved initiative

`specfuse pm supervise` keeps every approved initiative moving without anyone starting a
driver, and tells you only about the stops that need you, once each (#250, part of #248; see
[`autonomous-operation.md`](autonomous-operation.md)).

```bash
specfuse pm supervise [--interval SECONDS] [--once] [--dry-run] \
                      [--notify-command CMD] [--repos-root PATH] [--state-root PATH]
```

## What a pass does

For every initiative registry whose `state` is `generating` or `in_progress`, in registry
order:

1. `specfuse runner --feature features/<INIT>.md`: its poller pass, then the loop of each
   implementation feature that can run, under the resource guard
   ([`execution-resources.md`](execution-resources.md)), the preflight checks
   ([`environment-and-preflight.md`](environment-and-preflight.md)) and the limits
   ([`limits.md`](limits.md));
2. one pass of the QA dispatcher over the initiative's repos.
3. triage of the units its agents reported blocked ([`blocked-unit-triage.md`](blocked-unit-triage.md)), and acting on your answers to earlier proposals.

When the specs repo and its local clone are set, one `spec_issue_dispatcher` pass follows, so the spec issues triage filed are picked up.

Then it waits `--interval` seconds (default 300) and starts again. A `blocked` initiative is
not driven. Initiatives in planning or plan review are not the supervisor's: their plan is
not approved.

`specfuse pm stop` without `--initiative` skips whole passes until `specfuse pm resume`; the
supervisor keeps running. A stop on one initiative is enforced by its runner and QA
dispatcher.

The supervisor keeps no state of its own about the work: every pass re-reads the repos, so a
crash or a restart loses nothing and repeats no dispatch.

## Which stops it tells you about

| Needs you, reported once | Resolves on a later pass, not reported |
|---|---|
| A gate awaiting review, or drafted units not armed | A resource another feature holds (`waiting_resource`), including the `running.max_features` cap |
| A blocked work unit | A regeneration not green yet (`waiting_regen`) |
| A preflight check that failed (`could_not_run`), for a loop or a QA feature | A feature not adopted yet, or `pending` on its dependencies |
| An initiative at a limit (`over_budget`) | A feature done |
| A loop crash, a failed dispatch, a missing loop or checkout | A feature `stopped` by your own `specfuse pm stop` |
| A `needs_human` item the registry owes | |
| An initiative in `blocked` | |
| A runner or QA dispatcher that exited with an error | |

A stop is reported when it first appears. While it stays, it is not reported again; once it
clears, it is forgotten, so if it comes back it is reported again.

## How it tells you

Every report is printed (`[needs you] …`). With `--notify-command CMD` (or
`$SPECFUSE_NOTIFY_COMMAND`), `CMD` also runs with `sh -c`, the message on standard input, and
`SPECFUSE_NOTIFY_TITLE` and `SPECFUSE_NOTIFY_KEY` in its environment. A command that fails is
a warning, never a reason to stop driving. Examples:

```bash
# macOS notification
--notify-command 'osascript -e "display notification \"$(cat)\" with title \"$SPECFUSE_NOTIFY_TITLE\""'
# ntfy
--notify-command 'curl -fsS -d @- https://ntfy.sh/my-specfuse-topic'
```

The message names the initiative and feature and the command that says what to do. It never
carries secrets, so it is fine to send to a phone or chat.

## Runtime files

Under `.specfuse-run/supervisor/` in the orchestration repo, never committed:

- `lock`: the running supervisor's pid and host. A second supervisor exits 3 while that
  process lives; a lock left by a process that is gone is taken over.
- `heartbeat.json`: `{pid, host, started, last_pass, passes, initiatives}`, rewritten after
  every pass. A `last_pass` older than a few intervals means the supervisor is stuck or gone.
- `notified.json`: the stops already reported, with when.

## Running it as a service

Run it from the orchestration repo with the environment your drivers need (the `gh` login,
`claude`, whatever your preflight checks read).

**launchd** (`~/Library/LaunchAgents/dev.specfuse.supervise.plist`):

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>dev.specfuse.supervise</string>
  <key>WorkingDirectory</key><string>/path/to/orchestration-repo</string>
  <key>ProgramArguments</key><array>
    <string>/path/to/venv/bin/specfuse</string><string>pm</string><string>supervise</string>
    <string>--interval</string><string>300</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/path/to/orchestration-repo/.specfuse-run/supervisor/out.log</string>
  <key>StandardErrorPath</key><string>/path/to/orchestration-repo/.specfuse-run/supervisor/err.log</string>
</dict></plist>
```

`launchctl load ~/Library/LaunchAgents/dev.specfuse.supervise.plist`.

**systemd** (`~/.config/systemd/user/specfuse-supervise.service`):

```ini
[Unit]
Description=Specfuse supervisor

[Service]
WorkingDirectory=/path/to/orchestration-repo
ExecStart=/path/to/venv/bin/specfuse pm supervise --interval 300
Restart=on-failure

[Install]
WantedBy=default.target
```

`systemctl --user enable --now specfuse-supervise`. SIGTERM (what both send on stop) ends the
supervisor between steps and frees the lock.

## Not yet

- Initiatives are driven one after the other, as the runner drives features: one long loop
  delays the next initiative's pass. `running.max_features` already allows parallel
  supervisors across machines, not within one.
- With `gate_arm: review` (the default) every gate is a reported stop. `gate_arm: auto-on-plan` in `project/autonomy.yml` lets the runner arm on-plan gates itself (#251), so only off-plan ones reach you.
