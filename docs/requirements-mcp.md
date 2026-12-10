# Ten Thousand Monkeys: MCP Server and Operator Sessions

> Requirement IDs: each requirement carries an ID `Mn`, as `**Mn**` before its
> sentence or list item. Find them with `grep -nwE 'M[0-9]+'`. IDs are stable:
> new requirements take the next unused number, removed numbers are not reused,
> and nothing is renumbered. Code and tests cite them as they cite `Rn`.

These are the requirements for `10km mcp`, its tools, and operator sessions run
from a console. They extend [requirements.md](requirements.md), which stays the
source of truth for everything else. "MCP" means the Model Context Protocol,
revision 2026-07-28. "mtv 0.1" means mtv at the tag `v0.1.0`.

## Command
**M1** `10km mcp [--read-only]` serves the loop it belongs to as an MCP server over stdin and stdout.
**M2** It writes nothing to stdout that is not an MCP message. Its logs go to stderr.
**M3** It exits when stdin closes, once it has replied to the requests it had already read.
**M4** It finds its loop root from where its own `10km` is installed, and reads that loop's settings itself, as other 10km commands do. A caller needs no `PATH`, `LOOP_ROOT` or sourced `host.env`.
**M5** It runs the same way locally (`<root>/central/loop/bin/10km mcp`), in a container (`docker exec -i <name> …/bin/10km mcp`) and through `ssh`: stdio is its only transport.
**M6** An unknown `10km` command exits non-zero with `unknown command` and the command's name on stderr, and writes nothing to stdout. (10km releases before `mcp` exit non-zero with their usage on stderr and nothing on stdout, without those words; clients recognise an older loop by the exit before any output.)

## Protocol
**M7** The server implements MCP revision `2026-07-28` and no other.
**M8** Messages are JSON-RPC 2.0, one per line, with no embedded newlines.
**M9** It is stateless: no `initialize`, `notifications/initialized` or `ping`. It answers each request from that request alone, never from earlier requests on the connection.
**M10** Every request must carry `io.modelcontextprotocol/protocolVersion` and `io.modelcontextprotocol/clientCapabilities` in its `_meta`. A request missing either is rejected with -32602 (invalid params). `io.modelcontextprotocol/clientInfo` is optional.
**M11** A request for any other protocol version is rejected with -32022 (`UnsupportedProtocolVersionError`), whose `data` lists the `supported` versions (`["2026-07-28"]`) and the `requested` one.
**M12** Every result has `resultType: "complete"`, and `io.modelcontextprotocol/serverInfo` in its `_meta`: `{"name": "10km", "version": <the 10km version (requirements.md R396)>}`.
**M13** It serves the methods `server/discover`, `tools/list` and `tools/call`. Any other method gets -32601 (method not found).
**M14** `server/discover` returns the supported versions (`2026-07-28` only), the capabilities (tools only), and `instructions`: one line naming the loop and its root. Like `tools/list`, it carries `ttlMs` and `cacheScope: "private"`, which MCP requires of a discover result.
**M15** `tools/list` returns every available tool, always in the same order, with `ttlMs` and `cacheScope: "private"`. The list depends only on how the server was started (`--read-only`), never on earlier requests.
**M16** Each tool declares an `inputSchema` and an `outputSchema`. Its result carries the data in `structuredContent`, conforming to the `outputSchema`, and one short human-readable text item summarising it, not a second copy of the data.
**M17** Schemas use only `type`, `properties`, `required`, `items`, `enum` and nullable types.
**M18** An unknown tool, or a `tools/call` whose `name` is missing or of the wrong type, or whose `arguments` are of the wrong type, gets -32602. `arguments` may be left out, as MCP allows: that is a call with no arguments.
**M19** Arguments that fail the tool's `inputSchema` or its own checks (for example an empty `resolution`), and arguments the tool doesn't take, give a tool result with `isError: true` and a message naming the argument.
**M20** A tool that fails while running (for example "Can't read loop.db: …") gives a result with `isError: true` and the message.
**M21** Notifications get no reply. On `notifications/cancelled` for a running request, the server sends nothing more for that request; other notifications are ignored.
**M22** It sends no requests, no `notifications/message` and no list-changed notifications, and does not implement `subscriptions/listen`, Logging, Roots or Sampling.
**M23** State that spans calls is in explicit handles passed as tool arguments: the `loop.changes` token and terminal offsets.
**M24** A malformed line gets a JSON-RPC parse or invalid-request error and the server carries on.

## Concurrency
**M25** Requests may be pipelined. Replies may come out of order and carry their request's `id`.
**M26** Each `tools/call` runs independently, so a slow call (`repos.status`, `status.report`, `status.get`, a write) never delays `loop.changes`, `server/discover` or other reads.
**M27** Write tools run one at a time, in the order they arrive.

## Identity and Permissions
**M28** The caller is whoever started the server, with the environment it was started in. The server has no authentication of its own.
**M29** With `LOOP_SESSION` unset, the caller is the operator and every tool is available.
**M30** With `LOOP_SESSION` set, the caller is that agent session: it gets the same read tools as the operator, and write tools act as that session, under msm's and 10km's own rules (so `loop.start` and `loop.dispatch` are refused, M63, M64). The server adds no rules of its own.
**M31** With `--read-only`, write tools are not listed, and calling one is rejected as an unknown tool.
**M32** Write tools change the loop only by running msm or a 10km command in a subprocess with the server's environment; the server never writes the database. `sessions.terminal_write` and `sessions.terminal_resize`, which change no loop state but only pass bytes to a running agent's terminal, write its FIFOs directly (M98, M99), so typing doesn't wait for a subprocess.
**M33** A write's subprocess is killed after 120 seconds, with any processes it started in its own process group, and the write reports the time-out.
**M34** Every write that runs returns `{code, stdout, stderr, secs}`: exit code, output, and seconds taken. `code` is `null` when the command timed out or couldn't start. A `code` other than 0 is also `isError: true`, with the same `{code, stdout, stderr, secs}`.
**M35** The server opens loop.db read-only and never writable.
**M36** If loop.db's `-shm` file can't be created, the error says so plainly, naming the file.

## Change Notification
**M37** `loop.changes(since?)` returns `{token, changed}`.
**M38** `token` is opaque and cheap to compute. It changes when loop.db, its WAL, usage.jsonl or dispatch.json change size or modification time, and at least every 15 seconds, so process state such as `alive` is never staler than that.
**M39** `changed` is whether `token` differs from `since`; without `since` it is `true`.
**M40** agent.log and terminal.log are not in the token; clients read them with their own tools.

## Read Tools
**M41** Each read tool returns the same data, in the same shape, as mtv 0.1 does for the same loop, except where stated below. mtv's golden files of 0.1's output are the reference. Where 0.1's value is not an object (MCP's `structuredContent` must be one), it is wrapped: `loop.schema` as `{user_version, supported, missing}`, `schedules.list` as `{rows}`, `docs.get` as `{name, text}` and `repos.status` as `{repos}`. Fields are added to 0.1's shapes: `imported` (boolean, always present) on every `cycles.list` row and on `cycles.get` (M73), and `loop.live`'s `launch_backoff` (M118). Issue ids are integers (requirements.md R409) where 0.1's were strings, in every tool that returns or takes one. `loop.live`'s `loop` has no `empty_cycles` or `last_audit`, which 10km no longer keeps; there are no audits (`audits.list`, `audits.get`, `loop.live`'s `audits` and its counts' `audits` and `last_audit_at`): `loop.live` has `schedules` (M115) instead. Sessions have 10km's fields (requirements.md R96): `started_at` and `ended_at` (null while active) where 0.1 had `created_at` and `updated_at`, and `kind`, `closed`, `cost_usd` and `credits`; never `agent_log`. `loop.schema` reports version 5, the one this 10km reads (R359).
**M42** Paging and size parameters have defaults that suit agents; clients may pass explicit limits.
**M112** A paging or size parameter above its cap is reduced to the cap, not refused: `limit` 500 for `cycles.list` and `issues.list` and 3000 for `sessions.timeline`, `tail_bytes` 2,000,000 for `sessions.log`, `max_commits` 1000 and `max_files` 5000 for `sessions.worktrees`, `limit` 1000 for `sessions.search` (M113), `max_bytes` 1 MB for `sessions.terminal_read` (M97), and `limit` 200 and `tail_bytes` 65536 for `gates.failures` (M120).
**M43** `loop.live()`: the live summary of the loop, as mtv 0.1's live view. Its `sessions` are the open ones; closed sessions are history, read with `sessions.search` (M113). Its `escalations` are the open issues of type `escalation` and its `backlog` those of type `backlog`, by convention (requirements.md R174). Its `counts` add `sessions`: every session in loop.db, open and closed (`sessions.search`'s total).
**M118** `loop.live` adds `launch_backoff`: each of the planner, worker and curator roles and the schedules' roles with strikes in a row (requirements.md R401), by role, as `{role, strikes, held_until, limit}`, `held_until` the end of its hold while its launches are held, else null, and `limit` `LAUNCH_STRIKE_LIMIT`, null for no limit, as the Dispatcher counts them.
**M44** `loop.schema()`: the database schema, as mtv 0.1 reports it.
**M45** `cycles.list(q?, offset=0, limit=20)`: one page of cycles, newest first, as mtv 0.1's cycles page.
**M46** `cycles.get(id)`, `tasks.get(id)`, `issues.get(id)`: one record, as mtv 0.1. An unknown id (or, for `sessions.get`, `sessions.worktrees` and `schedules.get`, an unknown name) is `isError: true`.
**M47** `issues.list(type?, status?, severity?, assignee_role?, assigner_role?, q?, offset=0, limit=20)`: one page of issues, filtered; `type` is matched exactly, and `all`, the default, matches every type.
**M48** `q` is a case-insensitive substring match on the fields mtv 0.1 matches.
**M115** `schedules.list()`: every schedule (requirements.md R414), by name, each with `last_started_at`, `last_ended_at` and `last_status` from its `last_session`, null without one; `schedules.get(name)`: one, as a row of `schedules.list`. `loop.live`'s `schedules` has each one's `name`, `enabled`, `due_at`, `last_session` and those three.
**M50** `sessions.get(name)`: one session, open or closed, as mtv 0.1, including sessions known only from usage.jsonl (M71). For operator sessions it adds `kind` and `commits` (see Operator Sessions).
**M51** `sessions.log(name, tail_bytes=65536)`: the end of the session's agent.log, parsed as mtv 0.1 does, with at most `tail_bytes` read; once the session is closed, the log it kept (R354, R367), if any. A kiro-cli log of ACP events shows its closing summary only: each `runFinished` event is a `result` with its `finalText`, `cost` null, and `credits`, `ms` and `turns` counted as R368 counts them from the events read when the part read is the whole log; otherwise only `credits`, kiro's session total, when the part read has it. Each is null when the events read don't give it: always for a closed session's kept log, which holds no such events (the session's `credits` are on its record, R347). Every other ACP event is skipped; non-JSON lines are `text`, as in any log.
**M52** `sessions.timeline(from?, to?, limit=500)`: session spans overlapping `from`…`to` (epoch seconds; defaults: everything up to now), from loop.db and usage.jsonl, at most `limit`.
**M113** `sessions.search(role?, cycle?, status?, closed?, from?, to?, q?, offset=0, limit=20)`: sessions, open and closed, newest first, filtered by role, cycle, status, closed, `started_at` in `from`…`to` (epoch seconds) and `q` (a case-insensitive substring of the name): `{total, offset, rows, totals}`, where `totals` sums `cost_usd` and `credits` over every matching session, kept apart (M69), each null when no session has it (cost rounded to 4 decimals, credits to 2). Each row also has `usage`: its number of runs in usage.jsonl and, summed over them, `duration_ms` (agent time), `num_turns`, `input_tokens` and `output_tokens`, each null when no run reports it (non-finite values are skipped). No commit counts. `role` and `status` take `all` for any; a negative `offset` or `limit` is an error (M19); a `limit` of 0 counts as 1.
**M53** `metrics.buckets(by=cycle|hour|day|month, from?, to?)`: usage and cost buckets, as mtv 0.1. `from`/`to` (epoch seconds) select the tasks and usage records whose time is in range, for the buckets and the totals; records without a time are kept. Without `from`/`to`: everything for `cycle`, `day` and `month`, the last 7 days for `hour`.
**M54** `docs.get(name=GOALS|PLAN|LEARNINGS)`: that document from the central loop worktree, empty when it doesn't exist.
**M55** `repos.status()`: each repo's state, as mtv 0.1.
**M56** `status.report()`: the output of `10km status`, as `{code, stdout, stderr, secs}`, with the 120-second time-out of writes.
**M120** `gates.failures(cycle?, session?, offset=0, limit=20, tail_bytes=400)`: `{rows}`, the latest failed gate runs (exit status not 0) in the last 4 MB of `gates.jsonl` (requirements.md R362), newest first, after the newest `offset`, at most `limit`, only those of `cycle`'s sessions or of `session` when given; each `{session, cycle, repo, command, rc, killed, started_at, ended_at, secs, log_tail, log_truncated}`, `log_tail` the end of its log as text, without ANSI escape sequences, CR line ends as newlines, other control characters as `?`, at most `tail_bytes` long once escaped in JSON, read only from the evidence directory, and null when the log is gone.
**M121** `host.stats()`: `{load, cpus, cpu, mem_total, mem_available, disk_total, disk_free, at}`: the load averages over 1, 5 and 15 minutes, the CPU count, `cpu` the CPU time used and in all since boot as `{busy, total}` (Linux's `/proc/stat`; a client's CPU use is the change in `busy` over the change in `total`), memory in bytes, the loop root's file system in bytes, and when they were read (epoch seconds); each null when the host doesn't report it. Besides the standard library it runs only `sysctl` and `vm_stat` on macOS, without a shell and with a time-out.
**M114** `status.get()`: the object `10km status --json` prints (requirements.md R394), with `status.report`'s time-out. A failure is `isError: true` with the reason. It is exempt from M57's 16 KB.

## Payload Budget
**M57** Each read tool but `status.get`, called with its default parameters, returns under 16 KB on the largest fixture loop. `status.get`, which grows with the loop, is exempt.

## Write Tools
**M58** `issues.answer(id, resolution, operator?)` runs `msm issue update <id>` setting status `answered` and the resolution.
**M59** `issues.resolve(id, resolution, operator?)` runs `msm issue update <id>` setting status `resolved` and the resolution.
**M60** When `operator` is given, `(by <operator> via <client>)` is appended to the resolution after a blank line (`\n\n(by <operator> via <client>)`, as mtv 0.1 did), `<client>` being the request's `clientInfo` name, or `unknown` without one.
**M61** `issues.create(type, title, assignee_role, description?, severity=low|high|blocking, urgent_if?)` runs `msm issue create` with those fields (default severity `low`); its stdout is the created issue.
**M117** `issues.update(id, severity?=low|high|blocking, urgent_if?, assignee_role?)` runs `msm issue update <id>` setting the fields given, at least one; an empty or null `urgent_if` clears it, and `assignee_role` must be non-empty.
**M62** `resolution`, `type` and `title` must be non-empty (after trimming whitespace); otherwise nothing is run.
**M63** `loop.stop(reason?)` runs `10km pause [reason]`; `loop.kill(reason?)` runs `10km pause --now [reason]`; `loop.resume()` runs `10km resume`; `loop.dispatch()` runs `10km dispatch`. With `LOOP_SESSION` set (M30), `10km dispatch` refuses, as it does in any session, because the Dispatcher acts for the operator, not for a session: the result is that error, and no pass runs.
**M64** `loop.start()` runs `10km start` detached (a new session, stdio closed), so run-loop outlives the server, and returns once it has started. With `LOOP_SESSION` set (M30), `10km start` refuses, as it does in any session, because run-loop acts for the operator, not for a session: the result is that error, and nothing is started.
**M65** In a container, where run-loop is the main process, `loop.start` runs nothing and reports an error explaining that the container's run-loop is already the scheduler. 10km's image marks its containers with `TENKM_CONTAINER=1` in their environment, which every `docker exec` inherits.
**M116** `schedules.create(name, times, prompt, timezone?, timeout?, enabled?)` runs `msm schedule create`, `schedules.update(name, times?, prompt?, timezone?, timeout?, enabled?)` `msm schedule update <name>` with the fields given (null clears `timezone` and `timeout`), and `schedules.run(name)` `10km schedule run <name>`.
**M119** `budget.set(total)` runs `10km config set budget.total <total>`; `total` must be a number above 0.
**M66** `sessions.start_one_shot`, `sessions.start_interactive`, `sessions.restart_interactive`, `sessions.stop_agent`, `sessions.cancel`, `sessions.done`, `sessions.terminal_write` and `sessions.terminal_resize` are write tools (see Operator Sessions). `sessions.done(name)` runs `10km session done <name>`.
**M67** Each write tool's description says plainly what it does and what can't be undone. `loop.kill`'s names the consequences: running agents stopped, their sessions expired, unfinished work not merged. `sessions.cancel`'s says the work won't be merged and uncommitted changes are lost.

## Data Rules
Each rule has a fixture and a test in 10km's suite.
**M68** usage.jsonl is read incrementally from a remembered offset. A partial last line is ignored until complete. A file that shrinks or is replaced is read again from the start. The offset lives in the server process; a new server reads from the start.
**M69** Kiro `credits` and Claude `total_cost_usd` are kept separate and never added together.
**M70** A `harness` value that isn't a plain name (older loops logged `VAR=value`) is reported as `unknown`.
**M71** A session whose record the operator removed (R356) still appears, from usage.jsonl.
**M72** `alive` is `null` (unknown) when a session's working directory doesn't exist on this host, and for a closed session. It is given for any open session, done or expired ones too: an operator's agent may mark its session done, then go on at its prompt.
**M73** Cycles imported from project history (no Planner session) are flagged `imported: true`: true exactly when, as mtv 0.1's page decides it, the headline starts with `Imported from project history` (ASCII letters in any case) and the cycle has no Planner session (null or empty); `false` otherwise.
**M74** Days and months are local calendar dates; hours are aligned to UTC.
**M75** agent.log is read as Claude `stream-json`, Claude single-result JSON, kiro-cli `stream-json` (ACP events, M51), or plain text lines.
**M76** A loop that has never run (no database) is served: read tools return empty data or a plain error, never a crash.

## Operator Sessions
An operator session has a worktree of every repo on its own branch, and the operator's agent (`OPERATOR_AGENT`) working in it. It is one-shot or interactive.

### Shared
**M77** 10km runs `OPERATOR_AGENT` for an operator session through `LAUNCHER`, as the Dispatcher runs agent roles: the launcher's handle goes on the session record, a line with role `operator` goes to usage.jsonl once the agent has exited (recorded by the next Dispatcher pass, `session stop` or the session's removal), and the launcher can stop the agent. For such sessions this replaces requirements.md's R160 (sessions not launched by the Dispatcher have no handle).
**M78** The Dispatcher still never times out or stops operator sessions, they don't count toward `MAX_CONCURRENT_AGENTS`, and `pause --now` and `stop --now` leave them alone.
**M79** Operator agents run with the harness's permission checks off, as the loop's agents do; 10km adds no limits of its own.
**M80** `10km session stop <name>` stops the session's agent within `KILL_GRACE`. The session keeps its status and its commits stay.
**M81** `10km session cancel <name>` ends an operator session without merging it: it stops the agent and closes the session as cancelled (R355), removing its worktrees and directory, keeps its branches, and prints each branch's name and last commit. Uncommitted changes are lost. It is recorded in the action log. `session stop` and `session cancel` refuse sessions of other roles, and `cancel` refuses a session that is no longer active while a Curator, which may be merging it, is active.
**M82** After `session cancel`, the Curator never sees or merges the session.
**M83** `sessions.stop_agent(name)` runs `10km session stop <name>`; `sessions.cancel(name)` runs `10km session cancel <name>`.
**M84** `sessions.worktrees(name, max_commits=50, max_files=200)` (read tool) returns, per repo: the worktree path, its branch, the repo's curated branch (`curated_branch`) and its commit (`curated_commit`), the commits on the session branch not on the curated branch (sha, subject, time; at most `max_commits`), the number of commits on the curated branch not on the session branch, the uncommitted files as `git status --porcelain` lists them (at most `max_files`), and a diffstat of the branch's committed changes against the merge base (at most `max_files` files listed). Truncated lists say so, and carry their full counts (`ahead`, `files_total`, the diffstat's `files`). It works for any session in loop.db with worktrees, runs only read-only git commands (no index refresh), and is `isError: true` when the session is unknown, or its directory or a repo's worktree is missing.
**M85** `sessions.get` for an operator session adds `kind` (`one_shot` or `interactive`; `null` for a session whose agent didn't run through the launcher, such as one started without `--detach` or `--terminal`), as its record has it (requirements.md R360), open or closed, and null once the operator has removed the record (R356); and, once the session is closed, `commits`: the commits on each curated branch whose `Loop-Session:` trailer names it, as `10km metrics` finds them: `[{repo, sha, subject, time}]`, each repo's newest first. A session whose record the operator removed (R356) is an operator session when its usage records say so or by its name (`operator-<user>-…`); one known only from such trailers is found too (and has no `kind`).
**M110** `sessions.get` for an operator session adds `exit_code`: its agent's last exit code (an integer; 128 + n when signal n ended it, as when `session stop` or `session cancel` stops it), `null` while the agent runs, before it has run, once the session is closed, or when unknown. An interactive session's comes from terminal.json (M93); a detached one-shot agent runs under a wrapper (`tenkm/agentexit.py`, standard library) that the launcher starts in its place, which records it in `<session dir>/agent.json` (`{code, ...}`), written atomically, when the agent exits; the handle and usage line (M77) stay as they are. Starting an agent again (M94) resets it to `null`.
**M111** `sessions.get` on a cancelled session (status `cancelled`, R355) adds `cancelled: true`, with `cancelled_at` (its `ended_at`), `user` (from its name) and `branches`: each repo's kept branch with its last commit, from the central repos (`[{repo, branch, sha, subject, time}]`), besides `commits` as M85 finds them, so a client can tell a cancelled session from one merged with no commits; any other operator session has `cancelled: false`.

### One-shot
**M86** `10km session start <user> --detach -- <message>` creates the session and runs `OPERATOR_AGENT` with `ONE_SHOT=1`, the usual session introduction and the instructions, through the launcher, with its output in `<session dir>/agent.log`. It prints the session name (alone on stdout) and returns at once. The agent works in the session's loop worktree.
**M87** `--detach` without a message is an error, and creates nothing.
**M88** The agent follows `prompts/session.md`: it commits, and marks the session done itself when the instructions say so.
**M89** `sessions.start_one_shot(user, message)` runs `10km session start <user> --detach -- <message>`.

### Interactive
**M90** `10km session start <user> --terminal [--cols N --rows N]` (default 120 x 36, each from 1 to 1000) creates the session and runs `OPERATOR_AGENT` interactively (no `ONE_SHOT`, the usual session introduction in `FIRST_MESSAGE`) in the session's loop worktree, on a pseudo-terminal of that size, held by a host process (`tenkm/termhost.py`, standard library) that the launcher starts in the agent's place, detached from the caller; the handle is the host's. It prints the session name alone on stdout. Without `OPERATOR_AGENT`, or with a bad size, it creates nothing. The host's own messages go to `<session dir>/agent.log`.
**M91** The host appends everything the agent writes to `<session dir>/terminal.log`, as raw bytes.
**M92** The host takes input from the FIFO `<session dir>/terminal.in` and window-size changes, lines `<cols> <rows>`, from the FIFO `<session dir>/terminal.ctl`; the agent gets `SIGWINCH`. It holds both open for reading while it runs, so a writer opening them without blocking fails exactly when no host runs.
**M93** The host keeps running when its caller exits, and exits when the agent exits, recording the agent's exit code (128 + n for signal n) in `<session dir>/terminal.json` (`{cols, rows, code, ...}`; `code` null while the agent runs). On `SIGTERM` (the launcher's stop) it hangs up the agent's terminal and sends `SIGTERM` to the agent's process group, then `SIGKILL` after half of `KILL_GRACE`, so `session stop` and `session cancel` (M80, M81) stop the agent within `KILL_GRACE`.
**M94** `10km session run <name> --terminal` starts the agent again in an active interactive session whose agent has exited, at the terminal's last size; output continues in the same terminal.log after a separator line (`--- 10km: agent restarted at <time> (the last exited <code>) ---`). It is refused while the agent is alive or can't be known to have exited, and for other sessions. The session's usage line (M77) is recorded once, for the first agent to exit.
**M95** In a terminal, `10km session start <user>` without `--terminal` or `--detach` works as before.
**M96** `sessions.start_interactive(user, cols=120, rows=36)` runs `10km session start <user> --terminal --cols <cols> --rows <rows>`; `sessions.restart_interactive(name)` runs `10km session run <name> --terminal`.
**M97** `sessions.terminal_read(name, offset=0, max_bytes=8192)` (read tool) returns `{data, offset, alive, code}`: at most `max_bytes` of terminal.log from `offset`, base64-encoded, exactly the bytes after `offset`; the offset to read from next (`offset` plus the bytes returned); whether the agent is alive (false once terminal.json has its exit code, else whether its process runs, for an open session of any status); and that exit code, else null. `max_bytes` is capped at 1 MB; the default keeps a call inside the payload budget (M57). An unknown session is `isError: true`.
**M98** `sessions.terminal_write(name, data)` writes the base64-decoded `data` to terminal.in, and returns `{code: 0, stdout, stderr, secs}`. It is an error when the agent isn't alive (its exit code is recorded, or no host reads the FIFO), when `data` isn't base64, when the session isn't an interactive operator session of the loop, or when the host doesn't take the data within 5 seconds.
**M99** `sessions.terminal_resize(name, cols, rows)` writes the new size (each from 1 to 1000) to terminal.ctl, with M98's result and errors.
**M100** The two start tools, `terminal_write` and `terminal_resize` are write tools: absent with `--read-only`.

## Isolation and Gates
**M101** `scripts/isolated <command>` runs a command with `LOOP_ROOT`, `MSM_DB`, `USAGE_LOG`, `MSM_LOG` and `LOOP_SESSION` unset and `TMPDIR` a fresh temporary directory. `PYTHON39_BIN`, `MCP_SDK_PYTHON` and `MCP_WHEELS` pass through.
**M102** It removes from `PATH` every `central/*/bin` directory and any directory containing `msm` or `10km`, except the repo's own `bin/`.
**M103** It refuses to start, with exit status 2 and a message, if `LOOP_ROOT` or `MSM_DB` would still be visible to the command.
**M104** Gates run tests only through `scripts/isolated`.
**M105** `make test` passes on Python 3.9 and on the newest Python 3, needs no network, and launches no real agent harness.
**M106** `make test` includes: a protocol test that starts `10km mcp` as a subprocess, discovers it, lists its tools, calls every read tool on each fixture loop and validates each result against its `outputSchema`; write tools against a fixture database with stub msm and 10km (arguments, environment, exit codes, time-out, `--read-only`); each data rule; that loop.db is never opened writable; the payload budget; and the isolation checks.
**M107** `make conformance` uses the official MCP SDK's client (`MCP_SDK_PYTHON`), without network, to discover `10km mcp` on each fixture loop, list its tools, call each read tool and validate `structuredContent` against `outputSchema`, and checks that `--read-only` lists no write tools.
**M108** At runtime 10km needs only Python 3.9 or later and its standard library; the MCP SDK is for tests only.
