"""Small, closed JSON Schema subset for LedgerLens' structured Responses calls (no reference resolution)."""

_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "null": type(None),
    "array": list,
    "object": dict,
}


def _types(node):
    kind = node["type"]
    return kind if isinstance(kind, list) else [kind]


def check_schema(schema):
    """Refuse unsupported keywords rather than silently accepting an unenforced constraint."""
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError

    def visit(node, depth):
        if not isinstance(node, dict) or depth > 8:
            raise ValueError
        keys = set(node) - {"title", "description"}
        if keys == {"anyOf"}:
            if not isinstance(node["anyOf"], list) or not 1 <= len(node["anyOf"]) <= 8:
                raise ValueError
            for branch in node["anyOf"]:
                visit(branch, depth + 1)
            return
        types = _types(node)
        if not types or any(t not in _TYPES for t in types) or len(set(types)) != len(types):
            raise ValueError
        expected = {"type"}
        if "enum" in keys:
            enum = node["enum"]
            if not isinstance(enum, list) or not enum or any(isinstance(x, (dict, list)) for x in enum):
                raise ValueError
            expected.add("enum")
        if "object" in types:
            props, required = node["properties"], node["required"]
            if (
                node["additionalProperties"] is not False
                or not isinstance(props, dict)
                or not isinstance(required, list)
                or len(required) != len(props)
                or set(required) != set(props)
            ):
                raise ValueError
            expected.update(("properties", "required", "additionalProperties"))
            for child in props.values():
                visit(child, depth + 1)
        if "array" in types:
            expected.add("items")
            visit(node["items"], depth + 1)
        if keys != expected:
            raise ValueError

    visit(schema, 0)


def matches(node, value):
    if "anyOf" in node:
        return any(matches(branch, value) for branch in node["anyOf"])
    # JSON booleans are not integers; do not use coercive Python equality for enums either.
    types = _types(node)
    if not any(isinstance(value, _TYPES[t]) and not (type(value) is bool and t != "boolean") for t in types):
        return False
    if "enum" in node and not any(type(value) is type(v) and value == v for v in node["enum"]):
        return False
    if isinstance(value, dict):
        props = node["properties"]
        return value.keys() == props.keys() and all(matches(props[k], v) for k, v in value.items())
    if isinstance(value, list):
        return all(matches(node["items"], v) for v in value)
    return True
