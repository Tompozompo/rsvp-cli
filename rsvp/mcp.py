import json

SERVER_INFO = {"name": "rsvp", "version": "0.1.0"}

TOOLS = [{
    "name": "speak",
    "description": "Read text aloud through the local RSVP reader. The word display "
                   "advances on the audio clock, so the page shows what is being spoken.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "Text to read aloud."},
            "wpm": {"type": "integer", "description": "Speaking rate in words per minute."},
        },
        "required": ["text"],
    },
}]


class McpHandler:
    """Minimal MCP (JSON-RPC 2.0) handler: initialize, tools/list, tools/call, ping."""

    def __init__(self, speaker):
        self._speaker = speaker

    def handle(self, message: dict) -> dict | None:
        method = message.get("method")
        mid = message.get("id")
        if mid is None:
            return None
        if method == "initialize":
            params = message.get("params") or {}
            result = {
                "protocolVersion": params.get("protocolVersion") or "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            }
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            result = self._call(message.get("params") or {})
        elif method == "ping":
            result = {}
        else:
            return {"jsonrpc": "2.0", "id": mid,
                    "error": {"code": -32601, "message": f"unknown method {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def _call(self, params: dict) -> dict:
        name = params.get("name")
        args = params.get("arguments") or {}
        if name != "speak":
            return {"content": [{"type": "text", "text": f"unknown tool: {name}"}], "isError": True}
        text = args.get("text") or ""
        if not text.strip():
            return {"content": [{"type": "text", "text": "text is empty"}], "isError": True}
        self._speaker.say(text, args.get("wpm"))
        return {"content": [{"type": "text", "text": f"queued {len(text)} chars"}]}


def handle_jsonrpc(handler: McpHandler, payload) -> list[dict] | None:
    """Process one JSON-RPC message or batch; None when nothing should be sent."""
    messages = payload if isinstance(payload, list) else [payload]
    responses = [r for r in (handler.handle(m) for m in messages if isinstance(m, dict)) if r]
    return responses or None
