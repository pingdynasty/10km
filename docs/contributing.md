# Contributing to 10km

For people and agents changing 10km itself, or a loop forked from it. The
requirements are in [requirements.md](requirements.md); how a loop is used is in
[usage.md](usage.md).

## Layout

- `tenkm/`: the Python library. `msm` (the state machine), config, git, sessions,
  launchers, notifications, dispatch. Rules live here, not in the CLI.
- `bin/`: entry points. Python entry points are thin wrappers over `tenkm`; Bash is
  only for light scripts.
- `hooks/`: git hooks (Bash).
- `scripts/`: developer tools, e.g. `scripts/isolated` (see Testing).
- `prompts/`: role prompts. Each loop adapts these.
- `defaults.env`: 10km's default for every setting (`KEY=value`), changed only here;
  `tenkm/loop.env.template`: the `loop.env` `10km create` gives a loop (its gates,
  empty, and project setup, which reach every agent's environment at launch). The operator's settings are `10km config`'s (docs/usage.md,
  "Settings").
- `docs/`: requirements, usage, this file. `CHANGELOG.md`: the changes in each release
  (see Releases).
- `tests/`: unit and script tests, the conformance map, and an end-to-end smoke
  test with a fake agent.

## Conventions

- Python standard library only; Python 3.9+. Code must run on Linux and macOS.
- Bash only for short scripts and hooks: no JSON handling, no state logic.
- Every state change goes through `tenkm.msm`, one transaction per call.
- Scripts are safe to rerun after a crash at any point.
- Keep functions small and documented; agents script against `tenkm`.
- Cite requirement IDs (`R1`, `R2`, ...) in tests and reports; never renumber them.
- Use inclusive terms (allowlist, primary/replica, main).

## Testing

```sh
make test         # the quick set, in parallel: python3 tests/run.py
make test-all     # everything, the slow tests too: python3 tests/run.py --all
make smoke        # end to end with a fake agent, in the container (needs Docker)
make smoke-host   # the same end-to-end test on this host (Linux or macOS)
make agent-test   # tests that run a real agent harness (spend credits)
make conformance  # the official MCP SDK's client against `10km mcp` (MCP_SDK_PYTHON)
```

Run `make test` before every commit, and `make test-all` before a pull request (or
let CI run it: it runs `make test-all` on Python 3.9 and the newest Python, M105);
run the smoke test when changing scripts, the Dispatcher or the Curator flow.

- `make test` is the quick set: every module's unit tests, about a minute. Slow
  tests (end-to-end scenarios, full curation passes, whole loops with the fake
  agent, anything that takes more than a second or two on its own) run only in
  `make test-all`. Mark a slow
  test method or class with `@testenv.slow` (subclasses inherit it; in a class
  with `setUpClass`, mark the class), or a whole module with `SLOW = True` at its
  top level. `python3 tests/run.py --slow` runs only the slow tests; the
  `Slowest:` list at the end of a run shows what to mark.

- `tests/run.py` runs each test (or test class with shared setup) in its own
  process: `-j N` sets the jobs (default: the CPU count; `make test JOBS=4`), `-v`
  lists every test, and patterns pick tests by id
  (`python3 tests/run.py test_msm TestDispatch`; add `--all` to include slow
  ones). It ends with the slowest tests. `python3 -m unittest discover tests`
  also works, serially, and runs everything.
- Tests must be safe to run in parallel: temporary roots, no fixed ports or shared
  paths.
- Tests must be safe on any host. A test signals only processes it started and still
  holds (its own `Popen`), or a session's agent through `testenv.kill_handle`, which
  goes through the process launcher's verified stop. Never a pid read from a file or
  a handle unverified, never pid 1, 0 or below, not even to test a safety check; to
  learn whether a pid runs, use `testenv.running` (`ps`), not signal 0. Made-up
  `process:` handles use pid 999999999, above any system's pid limit. Processes a
  test leaves (stubs, fake agents) end on their own.
- Inside a live loop session, run tests through `scripts/isolated`
  (`scripts/isolated make test`, `scripts/isolated python3 tests/run.py test_msm`);
  the loop's gates do. It runs the command with `LOOP_ROOT`, `MSM_DB`, `USAGE_LOG`,
  `MSM_LOG` and `LOOP_SESSION` unset and `TMPDIR` a fresh temporary directory
  (removed afterwards); `PYTHON39_BIN`, `MCP_SDK_PYTHON`, `MCP_WHEELS` and the rest
  of the environment pass through. It removes from `PATH` every `*/central/*/bin`
  directory and every directory holding an `msm` or `10km` executable, except this
  repo's own `bin/`. It refuses to start (exit 2) if `LOOP_ROOT` or `MSM_DB` would
  still be visible to the command; otherwise it exits with the command's exit code,
  in the current directory. `tests/test_isolated.py` tests it.
- Tests never launch a real agent harness. Every test module imports
  `tests/testenv.py` first, which drops the caller's loop and agent settings and
  sets `LOOP_DEFAULTS` to `tests/defaults.env`, read after `defaults.env`, where every
  agent command fails (exit 97) unless the test sets a fake (e.g. `LOOP_AGENT`,
  `tests/fake-agent`) in its loop's `config.json`: the environment sets no setting,
  so `LoopCase`, `ScriptLoop` and their helpers write the 10km settings they are
  given there (`testenv.write_settings`), and pass the rest (gates, `FAKE_*`) in the
  environment. Test loops get the template's `loop.env` (empty gates), never a
  fork's gates.
  `tests/test_no_agent.py` guards this. Tests that run a real harness go in
  `tests/agent/` and run only with `make agent-test` (`tests/agent/README.md`).
- The end-to-end test, `tests/smoke.sh`, needs Bash, git, jq and Python 3.9+. It
  runs in a temporary directory, removed on exit, and uses neither a live loop's
  settings nor your git config, so it is safe inside a loop session.
- `10km mcp` (`tenkm/mcp.py`; requirements in `requirements-mcp.md`, cited as `Mn`)
  is tested by `tests/test_mcp.py` (command, protocol, concurrency) and
  `tests/test_mcp_read.py` (every read tool through the server, on every fixture
  loop of `tests/mtvfixtures.py`, and the payload budget), which check results
  against their `outputSchema` with `tests/schemacheck.py`, a small validator of
  the schema subset the tools may use; the read side's data is checked against
  mtv 0.1's golden files by `tests/test_loopdata.py`. `tests/mcpcalls.py` lists
  the calls both the protocol test and `make conformance` make. `make conformance`
  runs `tests/sdk_conformance.py` with the official MCP SDK (`MCP_SDK_PYTHON`,
  test-only, no network); `make test` runs it too when `MCP_SDK_PYTHON` is set,
  and skips it otherwise.
- Requirement IDs map to tests or prompt phrases in `tests/conformance/`, one file
  per section of the requirements; `python3 tests/conformance.py` lists what is
  unmapped.
- The `Mn` IDs of `docs/requirements-mcp.md` map the same way in
  `tests/conformance_mcp/`, one file per `##` section (`###` subsections belong to
  theirs); `python3 tests/conformance.py` reports them too. Only M1-M108 may be
  pending: map a new `Mn` when you add it.
- `loopstate.schema.json` is generated from the State block of the requirements:
  after changing that block run `python3 -m tenkm.schema` (a test checks it).
- A loop's gates are plain commands in its `loop.env`, e.g.
  `WORKER_GATES="10km: python3 tests/run.py -j 4"`.

## Releases

10km's version is `__version__` in `tenkm/__init__.py`, `X.Y.Z` in [semantic
versioning](https://semver.org/): a new major for changes loops must adapt to
(settings, the database schema, prompts' contracts, the JSON of `10km status --json`
or of the MCP tools changing incompatibly), a minor for new features, a patch for fixes.
Between releases it is the next release's version, and `CHANGELOG.md` collects the
changes under `## [Unreleased] (X.Y.Z)`. `10km version` prints it with the newest commit of
10km's `main` the running code includes (requirements R396).

To release `X.Y.Z`:

1. On a branch, set `__version__ = "X.Y.Z"` (if it isn't already), and in
   `CHANGELOG.md` rename `## [Unreleased] (X.Y.Z)` to `## [X.Y.Z] - YYYY-MM-DD`,
   checking it lists what changed. Merge it into `main` after the tests pass.
2. Tag that commit on `main` and push the tag:
   `git tag -a vX.Y.Z -m "10km X.Y.Z" && git push origin vX.Y.Z`.
3. The image workflow (`.github/workflows/image.yml`) runs `scripts/check-release
   vX.Y.Z` and checks the tagged commit is on `main`; it fails, and publishes
   nothing, unless the tag is `vX.Y.Z`, `__version__` is `X.Y.Z`, `CHANGELOG.md` has
   `## [X.Y.Z]` and the commit is on `main`. Then it runs the tests and the smoke
   test, and publishes `ghcr.io/<owner>/10km:X.Y.Z` and `:sha-<commit>`, and
   `:latest` if it is the newest release (`scripts/newest-release`: the highest
   `vX.Y.Z` tag on `main` that passes `check-release`, so a stray tag is skipped),
   checked against the remote right before pushing (`scripts/still-newest`, on a copy
   of `.git`): a patch to an older release, a manual run of the workflow on an older
   tag, or a release tagged while it ran, doesn't move `latest` back. The image's local `main` is the release, so loops
   created from it merge from, and `10km version` shows, the release. What is pushed
   is built from the smoke-tested build's cache. Builds of `main` publish `:main` and
   `:sha-<commit>`, never `:latest`. Run `scripts/check-release vX.Y.Z` yourself
   before tagging.
4. Start the next version: on `main`, set `__version__` to the next version (a
   minor bump, say) and add an empty `## [Unreleased] (X.Y.Z)` section to
   `CHANGELOG.md`.

The weekly scheduled run rebuilds, without the build cache, both `main` (`:main` and
`:sha-<commit>`) and, in a job that doesn't wait for main's build, the newest release:
it checks it out, makes the same checks as for a release (on `main`; `__version__` and
`CHANGELOG.md` agree, from v0.2.0), smoke-tests it (the smoke test and scenarios in
the image, not the full test workflow, which ran when it was released) and re-pushes
`:X.Y.Z`, and `:latest` if it is still the newest release when it pushes: the same
code on newer Debian and pi packages, so those tags' digests change weekly. Older
releases aren't rebuilt; a manual run of the workflow on an older tag republishes its
`:X.Y.Z` but never `:latest`. The image smoke tests also check that `10km version` in
the image works and isn't `(unknown)` (from v0.2.0), and that the image's
`/opt/10km/.git/config` holds no git credentials: the workflow checks out without
persisting its token (`persist-credentials: false`), since `.git` ships in the image.

A tag that fails the check publishes nothing: delete it (`git push origin :vX.Y.Z`,
`git tag -d vX.Y.Z`), fix `main`, and tag again. Loops get a release by merging 10km's
`main` (or the tag) into their branch in an operator session; `10km version` then
shows the 10km commit they include.

## Commits and branches

- `main` holds the product only: requirements, code, prompts, tests, docs.
- Planning, progress and project-specific files stay on working branches.
- One topic per commit. Subject in the imperative, under 72 characters; the body
  says why.
