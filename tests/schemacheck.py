"""A small JSON Schema validator for the tests, standard library only (M17).

It covers what `10km mcp`'s schemas may use, and nothing else: `type` (one name or
a list, for nullable types), `properties`, `required`, `items` and `enum`.
`keywords(schema)` lists every keyword a schema uses, so tests can check that a
schema stays inside that set. It is independent of the server's own argument
checks, so a result is checked by code other than the code that produced it.

    errors = schemacheck.validate(schema, value)   # [] when value conforms
"""

ALLOWED = {"type", "properties", "required", "items", "enum"}

TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def validate(schema, value, path="$"):
    """The ways value fails schema, as messages naming the path; [] if none."""
    errors = []
    types = schema.get("type")
    if types is not None:
        types = [types] if isinstance(types, str) else types
        unknown = [t for t in types if t not in TYPES]
        if unknown:
            return [f"{path}: schema has unknown type {unknown}"]
        if not any(TYPES[t](value) for t in types):
            return [f"{path}: {value!r:.60} is not {' or '.join(types)}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r:.60} not in {schema['enum']}")
    if isinstance(value, dict):
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{path}: missing {name}")
        for name, sub in schema.get("properties", {}).items():
            if name in value:
                errors.extend(validate(sub, value[name], f"{path}.{name}"))
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            errors.extend(validate(schema["items"], item, f"{path}[{i}]"))
    return errors


def keywords(schema):
    """Every keyword used anywhere in schema (property names are not keywords)."""
    found = set(schema)
    for sub in schema.get("properties", {}).values():
        found |= keywords(sub)
    if isinstance(schema.get("items"), dict):
        found |= keywords(schema["items"])
    return found
