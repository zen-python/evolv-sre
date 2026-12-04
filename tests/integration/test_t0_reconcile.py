"""T0 calls bypass the broker: prove they are GET-only, offline and live.

Offline: a fake API server records every request the MCP client's server makes.
Live: compare `mcp.call` lines with the API server's own audit log. Without
`agent-lab` the live test reports `skipped: needs agent-lab`, and a skipped test is
never counted as passing in the definition of done.
"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest


def test_the_k8s_ro_client_path_is_get_only(tmp_path):
    """Covers the client path the agent controls, not the Go MCP server itself.

    What this pins is that the HTTP client the sandbox uses for T0-shaped reads can
    only emit GET. The server is exercised by the live tests below.
    """
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append("GET")
            body = json.dumps({"items": []}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            seen.append("POST")
            self.send_error(405)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        from evolv.sandbox.k8s_ro import _TcpHTTPConnection

        conn = _TcpHTTPConnection(f"http://127.0.0.1:{server.server_port}", "cap", tool="pods_list")
        status, body = conn.request("/api/v1/pods")
        assert status == 200 and b"items" in body
    finally:
        server.shutdown()
    assert seen == ["GET"], f"a T0 read must never be anything but GET: {seen}"


@pytest.mark.live
@pytest.mark.skip(reason="needs agent-lab")
def test_mcp_call_lines_match_the_api_server_audit(tmp_path):
    """Live comparison: every mcp.call line has a matching GET in the API server's log."""
    raise AssertionError(
        "run with agent-lab: compare audit.jsonl mcp.call lines with "
        "/var/log/kubernetes/audit.log for the same window"
    )


@pytest.mark.live
@pytest.mark.skip(reason="needs the pinned Go MCP server: skipped: needs agent-lab")
def test_the_pinned_mcp_server_registers_no_mutating_tool():
    """v3 definition of done: the baseline server registers no mutating tool."""
    raise AssertionError(
        "start EVOLV_MCP_COMMAND, list its tools, assert is_read_only() for every one"
    )


@pytest.mark.live
@pytest.mark.skip(reason="needs agent-lab: skipped: needs agent-lab")
def test_resource_version_test_op_against_a_drifted_object():
    """Record what the API server says about a `test` op on metadata.resourceVersion.

    Until this runs, the report says the resourceVersion guard is unverified. If the
    server rejects the test op, the guard becomes a merge patch carrying
    metadata.resourceVersion, which the server conflict-checks.
    """
    raise AssertionError(
        'kubectl patch deploy/x -n default --type json -p \'[{"op":"test",'
        '"path":"/metadata/resourceVersion","value":"<stale>"}]\' --dry-run=server; '
        "record the status and message"
    )
