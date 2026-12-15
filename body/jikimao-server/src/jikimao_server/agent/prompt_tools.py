"""Prompt-mode MCP requires a dedicated JSON response."""
import json


def possible_call(text: str) -> bool:
    """Release ordinary dialogue as soon as the stream cannot be a tool response."""
    head = text.lstrip(" \t\r\n")
    return not head or head.startswith("{")


def _unique_object(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("Ambiguous tool request")
    return obj


def parse_call(text: str, tools, manager):
    """At EOF accept just one intact object for a tool offered on this turn."""
    # Never strip reasoning, Markdown or a caption prefix to manufacture a request.
    try:
        request = json.loads(text, object_pairs_hook=_unique_object)
        if not isinstance(request, dict) or set(request) != {"mcp_server", "tool", "arguments"}:
            return None
        name, server, args = request["tool"], request["mcp_server"], request["arguments"]
        if not all(isinstance(value, str) and value.strip() for value in (name, server)):
            return None
        if not any(item.get("function", {}).get("name") == name for item in tools):
            return None
        if manager is not None:
            spec = manager.get_tool(name)
            if not spec or spec.related_server != server:
                return None
        # The prompt specifies an object. Older clients and ToolExecutor use JSON text.
        if isinstance(args, str):
            args = json.loads(args, object_pairs_hook=_unique_object)
        if not isinstance(args, dict):
            return None
        request["arguments"] = json.dumps(args, allow_nan=False)
        return [request]
    except (ValueError, RecursionError):
        return None
