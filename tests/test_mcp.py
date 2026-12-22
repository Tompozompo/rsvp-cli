import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from rsvp.mcp import McpHandler, TOOLS, handle_jsonrpc
from rsvp.server import EventHub, make_handler


class FakeSpeaker:
    def __init__(self):
        self.said = []
        self.wpm = 300

    def say(self, text, wpm=None):
        self.said.append((text, wpm))

    def pending(self):
        return len(self.said)


def test_initialize_returns_capabilities():
    h = McpHandler(FakeSpeaker())
    r = h.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert r["result"]["capabilities"] == {"tools": {}}
    assert r["result"]["serverInfo"]["name"] == "rsvp"


def test_tools_list_exposes_speak():
    r = McpHandler(FakeSpeaker()).handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert [t["name"] for t in r["result"]["tools"]] == ["speak"]
    assert TOOLS[0]["inputSchema"]["required"] == ["text"]


def test_tools_call_speaks_text():
    speaker = FakeSpeaker()
    r = McpHandler(speaker).handle({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "speak", "arguments": {"text": "hello", "wpm": 320}},
    })
    assert speaker.said == [("hello", 320)]
    assert r["result"].get("isError") is not True


def test_tools_call_empty_text_is_error():
    r = McpHandler(FakeSpeaker()).handle({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "speak", "arguments": {"text": "  "}},
    })
    assert r["result"]["isError"] is True


def test_notification_is_not_answered():
    assert handle_jsonrpc(McpHandler(FakeSpeaker()),
                          {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_unknown_method_is_an_error():
    r = McpHandler(FakeSpeaker()).handle({"jsonrpc": "2.0", "id": 5, "method": "nope"})
    assert r["error"]["code"] == -32601


@pytest.fixture()
def server():
    speaker = FakeSpeaker()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(speaker, EventHub()))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", speaker
    httpd.shutdown()


def _post(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as resp:
        return resp.status, json.loads(resp.read() or b"null")


def test_http_mcp_roundtrip(server):
    base, speaker = server
    status, data = _post(base + "/mcp", {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                         "params": {"name": "speak", "arguments": {"text": "hi"}}})
    assert status == 200
    assert speaker.said == [("hi", None)]
    assert data["id"] == 9


def test_http_mcp_rejects_garbage(server):
    base, _ = server
    req = urllib.request.Request(base + "/mcp", data=b"not json", method="POST")
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(req)
    assert err.value.code == 400
