"""`make conformance`: the official MCP SDK's client against `10km mcp` (M107).

Run with the SDK's Python (MCP_SDK_PYTHON, a test-only virtualenv; no network):

    "$MCP_SDK_PYTHON" tests/sdk_conformance.py

On every fixture loop of tests/mtvfixtures.py, and on a loop that has never run,
the SDK's client discovers `10km mcp` (mode "auto": it probes server/discover and
must settle on 2026-07-28, not fall back to the old handshake), lists the tools,
checks that `10km mcp --read-only` lists no write tool, and calls every read tool
(those listed both with and without --read-only) at its defaults, with the limits
mtv passes and on each of the loop's records (tests/mcpcalls.py), validating each
structuredContent against its outputSchema with the `jsonschema` package. Unknown
ids must be isError (M46); on the never-run loop, "No loop database" errors are
allowed (M76). Exits 0 when everything conforms, 1 with the reasons if not, 2 if
the SDK is missing or can't speak 2026-07-28.
"""
import asyncio
import os
import shutil
import sys
import tempfile

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TESTS)
import testenv  # noqa: E402  (test config, no caller env)
import mcpcalls  # noqa: E402  (the fixture loops and the calls; standard library only)

VERSION = "2026-07-28"
# The write tools of spec §2 and §4: none may be listed with --read-only.
WRITE_TOOLS = {
    "issues.answer", "issues.resolve", "issues.update", "issues.create", "loop.stop",
    "loop.kill", "loop.resume", "loop.start", "loop.dispatch", "budget.set",
    "sessions.start_one_shot",
    "sessions.start_interactive", "sessions.restart_interactive", "sessions.terminal_write",
    "sessions.terminal_resize", "sessions.stop_agent", "sessions.cancel", "sessions.done",
}


def die(message, code=2):
    print(f"conformance: {message}", file=sys.stderr)
    sys.exit(code)


try:
    import jsonschema
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    from mcp_types.version import MODERN_PROTOCOL_VERSIONS
except ImportError as e:
    die(f"the official MCP SDK isn't importable from {sys.executable} ({e}); set "
        "MCP_SDK_PYTHON to the Python of a virtualenv with `mcp` 2.3.0+ (and jsonschema)")
if VERSION not in MODERN_PROTOCOL_VERSIONS:
    die(f"this MCP SDK ({sys.executable}) doesn't speak {VERSION}: it knows "
        f"{', '.join(MODERN_PROTOCOL_VERSIONS) or 'no stateless revision'}")


def as_dict(schema):
    """A schema from the SDK's Tool model, as plain JSON."""
    if schema is None:
        return {}
    if hasattr(schema, "model_dump"):
        return schema.model_dump(by_alias=True, mode="json", exclude_none=True)
    return dict(schema)


def text(result):
    return result.content[0].text if result.content else ""


async def check(kind, root, failures):
    """One loop: discover, list, every read tool on its records, --read-only."""
    env = dict(testenv.clean_env(), LOOP_ROOT=root)
    command = os.path.join(testenv.BIN, "10km")
    label = kind or "never-run"

    def server(*args):
        return StdioServerParameters(command=command, args=["mcp", *args], env=env)

    def fail(message):
        failures.append(f"{label}: {message}")

    async with Client(server(), mode="auto") as client:
        if client.protocol_version != VERSION:
            fail(f"negotiated {client.protocol_version}, not {VERSION}")
        info = client.server_info
        if info is None or info.name != "10km":
            fail(f"serverInfo is {info!r}, not 10km's")
        if client.server_capabilities.tools is None:
            fail("capabilities don't include tools")
        everything = [t.name for t in (await client.list_tools()).tools]

    async with Client(server("--read-only"), mode="auto") as client:
        listed = (await client.list_tools()).tools
        names = [t.name for t in listed]
        hidden = set(everything) - set(names)
        if WRITE_TOOLS & set(names):
            fail(f"--read-only lists write tools: {sorted(WRITE_TOOLS & set(names))}")
        if hidden - WRITE_TOOLS:
            fail(f"--read-only hides tools that aren't write tools: {sorted(hidden - WRITE_TOOLS)}")
        if names != [n for n in everything if n in names]:
            fail("--read-only lists the tools in another order")
        # The read tools: listed with and without --read-only.
        schemas = {t.name: as_dict(t.output_schema) for t in listed if t.name in everything}
        missing = set(mcpcalls.READ_TOOLS) - set(schemas)
        if missing:
            fail(f"read tools not listed: {sorted(missing)}")
        calls = [(t, a) for t, a in mcpcalls.calls(root) if t in schemas]
        called = 0
        for tool, arguments in calls:
            result = await client.call_tool(tool, arguments)
            what = f"{tool} {arguments}" if arguments else tool
            if result.is_error:
                if kind is None and "No loop database" in text(result):
                    continue  # M76: a plain error on a loop that has never run
                fail(f"{what}: isError: {text(result)}")
                continue
            try:
                if not schemas[tool]:
                    raise jsonschema.ValidationError("the tool declares no outputSchema")
                jsonschema.validate(result.structured_content, schemas[tool])
            except jsonschema.ValidationError as e:
                fail(f"{what}: structuredContent fails outputSchema: {e.message}")
                continue
            called += 1
        for tool, arguments in mcpcalls.unknown_ids():  # M46
            if tool in schemas and not (await client.call_tool(tool, arguments)).is_error:
                fail(f"{tool} {arguments}: an unknown id isn't isError")
    print(f"ok   {label}: {len(everything)} tools listed, {len(schemas)} read tools, "
          f"{called} of {len(calls)} calls validated; --read-only hides "
          f"{sorted(hidden) or 'nothing'}")


def main():
    tmp = tempfile.mkdtemp(prefix="10km-conformance-")
    failures = []
    try:
        for kind in mcpcalls.kinds() + (None,):  # every fixture, and a loop that never ran
            root = mcpcalls.build(os.path.join(tmp, kind or "never-run"), kind)
            asyncio.run(check(kind, root, failures))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for failure in failures:
        print(f"FAIL {failure}", file=sys.stderr)
    print(f"conformance: {'FAILED' if failures else 'OK'} (MCP {VERSION}, SDK client "
          f"{sys.executable})")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
