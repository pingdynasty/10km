"""`make conformance`: the official MCP SDK's client against `10km mcp` (M107).

Run with the SDK's Python (MCP_SDK_PYTHON, a test-only virtualenv; no network):

    "$MCP_SDK_PYTHON" tests/sdk_conformance.py

On a temporary loop, the SDK's client discovers `10km mcp` (mode "auto": it
probes server/discover and must settle on 2026-07-28, not fall back to the old
handshake), lists the tools, calls every read tool and validates each
structuredContent against its outputSchema with the `jsonschema` package; then
it checks that `10km mcp --read-only` lists no write tool. The read tools are
those `--read-only` lists. A tool with required arguments gets placeholder values
of the right types; its result is validated unless it is an error (an unknown id
on an empty loop). Exits 0 when everything conforms, 1 with the reasons if not,
2 if the SDK is missing or can't speak 2026-07-28.
"""
import asyncio
import os
import shutil
import sys
import tempfile

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TESTS)
import testenv  # noqa: E402  (test config, no caller env)

VERSION = "2026-07-28"
# The write tools of spec §2 and §4: none may be listed with --read-only.
WRITE_TOOLS = {
    "issues.answer", "issues.resolve", "issues.create_backlog", "loop.stop", "loop.kill",
    "loop.resume", "loop.start", "loop.dispatch", "sessions.start_one_shot",
    "sessions.start_interactive", "sessions.restart_interactive", "sessions.terminal_write",
    "sessions.terminal_resize", "sessions.stop_agent", "sessions.cancel", "sessions.done",
}
PLACEHOLDERS = {"string": "conformance", "integer": 0, "number": 0, "boolean": False,
                "array": [], "object": {}, "null": None}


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


def placeholder(schema):
    types = schema.get("type", "string")
    types = [types] if isinstance(types, str) else types
    if "enum" in schema:
        return schema["enum"][0]
    return PLACEHOLDERS[([t for t in types if t != "null"] or ["null"])[0]]


def as_dict(schema):
    """A schema from the SDK's Tool model, as plain JSON."""
    if schema is None:
        return {}
    if hasattr(schema, "model_dump"):
        return schema.model_dump(by_alias=True, mode="json", exclude_none=True)
    return dict(schema)


def arguments_for(tool):
    schema = as_dict(tool.input_schema)
    props = schema.get("properties", {})
    return {name: placeholder(props.get(name, {})) for name in schema.get("required", [])}


async def check(root, failures):
    env = dict(testenv.clean_env(), LOOP_ROOT=root)
    command = os.path.join(testenv.BIN, "10km")

    def server(*args):
        return StdioServerParameters(command=command, args=["mcp", *args], env=env)

    async with Client(server(), mode="auto") as client:
        if client.protocol_version != VERSION:
            failures.append(f"negotiated {client.protocol_version}, not {VERSION}")
        info = client.server_info
        if info is None or info.name != "10km":
            failures.append(f"serverInfo is {info!r}, not 10km's")
        if client.server_capabilities.tools is None:
            failures.append("capabilities don't include tools")
        everything = [t.name for t in (await client.list_tools()).tools]

    async with Client(server("--read-only"), mode="auto") as client:
        listed = (await client.list_tools()).tools
        names = [t.name for t in listed]
        hidden = set(everything) - set(names)
        if WRITE_TOOLS & set(names):
            failures.append(f"--read-only lists write tools: {sorted(WRITE_TOOLS & set(names))}")
        if hidden - WRITE_TOOLS:
            failures.append(f"--read-only hides tools that aren't write tools: "
                            f"{sorted(hidden - WRITE_TOOLS)}")
        if names != [n for n in everything if n in names]:
            failures.append("--read-only lists the tools in another order")
        for tool in listed:
            arguments = arguments_for(tool)
            result = await client.call_tool(tool.name, arguments)
            if result.is_error:
                if not arguments:
                    failures.append(f"{tool.name}: isError on an empty loop: "
                                    f"{result.content[0].text if result.content else ''}")
                else:
                    print(f"ok   {tool.name} {arguments}: isError (placeholder arguments)")
                continue
            try:
                schema = as_dict(tool.output_schema)
                if not schema:
                    raise jsonschema.ValidationError("the tool declares no outputSchema")
                jsonschema.validate(result.structured_content, schema)
            except jsonschema.ValidationError as e:
                failures.append(f"{tool.name}: structuredContent fails outputSchema: "
                                f"{e.message}")
                continue
            print(f"ok   {tool.name}")
    print(f"ok   {len(everything)} tools listed, {len(names)} read tools called; "
          f"--read-only hides {sorted(hidden) or 'nothing'}")


def main():
    tmp = tempfile.mkdtemp(prefix="10km-conformance-")
    try:
        root = os.path.join(tmp, "root")  # a loop that has never run
        os.makedirs(root)
        failures = []
        asyncio.run(check(root, failures))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for failure in failures:
        print(f"FAIL {failure}", file=sys.stderr)
    print(f"conformance: {'FAILED' if failures else 'OK'} (MCP {VERSION}, SDK client "
          f"{sys.executable})")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
