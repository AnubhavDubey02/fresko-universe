"""Offline tests for the Fresko MCP server (no network, no Frappe)."""
import io
import json
import pathlib
import sys
import unittest
import urllib.error

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import server  # noqa: E402


class FakeClient:
    def __init__(self, result=None, error=None):
        self.calls, self.result, self.error = [], result, error

    def call(self, method, http, args):
        self.calls.append((method, http, args))
        if self.error:
            raise self.error
        return self.result


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TestFreskoMcp(unittest.TestCase):
    def rpc(self, message, client=None):
        return server.handle(message, lambda: client or FakeClient({"ok": True}))

    def test_catalog_has_no_approval_or_posting_tool(self):
        server.assert_safe_catalog()
        names = {t["name"] for t in server.tool_list()}
        self.assertEqual(names, set(server.TOOLS))
        for spec in server.TOOLS.values():
            leaf = spec["method"].rsplit(".", 1)[-1]
            self.assertFalse(any(w in leaf for w in server.FORBIDDEN_WORDS), leaf)
            if spec["http"] == "POST":
                self.assertTrue(spec.get("draft"))
                self.assertIn("DRAFT ONLY", spec["description"])

    def test_unsafe_catalog_refuses_to_start(self):
        for bad in ({"m": {"method": "fresko_universe.money.approve_payment_allocation", "http": "POST", "draft": True}},
                    {"m": {"method": "fresko_universe.commercial.propose_rate_sheet", "http": "POST"}},
                    {"m": {"method": "frappe.client.set_value", "http": "POST", "draft": True}},
                    {"m": {"method": "fresko_universe.money.create_collection", "http": "POST", "draft": True}}):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                server.assert_safe_catalog(bad)

    def test_initialize_and_list(self):
        init = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "fresko-universe")
        self.assertIn("tools", init["result"]["capabilities"])
        self.assertIsNone(self.rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        tools = self.rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        statement = next(t for t in tools if t["name"] == "debtor_statement")
        self.assertEqual(statement["inputSchema"]["required"], ["debtor"])
        self.assertFalse(statement["inputSchema"]["additionalProperties"])

    def test_read_tool_calls_the_authorized_method(self):
        client = FakeClient({"rows": []})
        reply = self.rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                          "params": {"name": "debtor_statement", "arguments": {"debtor": "SNS"}}}, client)
        self.assertFalse(reply["result"]["isError"])
        self.assertEqual(client.calls, [("fresko_universe.reporting_engine.execute_debtor_master", "GET", {"debtor": "SNS"})])
        self.assertEqual(json.loads(reply["result"]["content"][0]["text"]), {"rows": []})

    def test_draft_tool_is_labelled_and_needs_approval(self):
        client = FakeClient({"allocations": []})
        reply = self.rpc({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
            "name": "draft_payment_split", "arguments": {"collection": "COLL-1", "evidence": "EV-1", "source_event_id": "ai:1"}}}, client)
        body = json.loads(reply["result"]["content"][0]["text"])
        self.assertTrue(body["draft_only"])
        self.assertIn("approve", body["approval_required"])
        self.assertEqual(client.calls[0][1], "POST")

    def test_unknown_tool_extra_or_missing_arguments_are_refused(self):
        client = FakeClient()
        for params in ({"name": "approve_sale", "arguments": {}},
                       {"name": "debtor_statement", "arguments": {"debtor": "SNS", "company": "Other"}},
                       {"name": "debtor_statement", "arguments": {}}):
            reply = self.rpc({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": params}, client)
            self.assertTrue(reply["result"]["isError"], params)
        self.assertEqual(client.calls, [])

    def test_server_refusal_is_reported_without_secrets(self):
        client = FakeClient(error=server.ToolError("Fresko refused (417): STALE_VERSION"))
        reply = self.rpc({"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                          "params": {"name": "preview_payment_split", "arguments": {"collection": "C"}}}, client)
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("STALE_VERSION", reply["result"]["content"][0]["text"])

    def test_client_requires_https_and_credentials(self):
        for url in ("http://fresko.example", "ftp://fresko.example", "", None):
            with self.subTest(url=url), self.assertRaises(RuntimeError):
                server.FreskoClient(url, "k", "s")
        with self.assertRaises(RuntimeError):
            server.FreskoClient("https://fresko.example", "", "s")
        server.FreskoClient("http://localhost:8000", "k", "s")

    def test_client_sends_token_auth_and_parses_message(self):
        seen = {}

        def opener(request, timeout):
            seen.update(url=request.full_url, method=request.get_method(), auth=request.get_header("Authorization"), body=request.data)
            return FakeResponse(json.dumps({"message": {"ok": 1}}).encode())
        client = server.FreskoClient("https://fresko.example/", "key", "secret", opener=opener)
        self.assertEqual(client.call("fresko_universe.reporting_engine.execute_debtor_master", "GET", {"debtor": "SNS & Co"}), {"ok": 1})
        self.assertEqual(seen["url"], "https://fresko.example/api/method/fresko_universe.reporting_engine.execute_debtor_master?debtor=SNS+%26+Co")
        self.assertEqual(seen["auth"], "token key:secret")
        client.call("fresko_universe.commercial.propose_rate_sheet", "POST", {"rows": [{"sale": "S"}]})
        self.assertEqual(seen["method"], "POST")
        self.assertEqual(json.loads(seen["body"]), {"rows": [{"sale": "S"}]})

    def test_http_error_surfaces_server_text(self):
        body = json.dumps({"_server_messages": json.dumps([json.dumps({"message": "BANK_PENDING_INELIGIBLE"})])}).encode()

        def opener(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 417, "Expectation Failed", {}, io.BytesIO(body))
        client = server.FreskoClient("https://fresko.example", "key", "secret", opener=opener)
        with self.assertRaisesRegex(server.ToolError, "BANK_PENDING_INELIGIBLE"):
            client.call("fresko_universe.money.plan_oldest_first_allocation", "GET", {"collection": "C"})

    def test_stdio_loop_answers_and_ignores_notifications(self):
        lines = "\n".join([json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                           json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                           "not json",
                           json.dumps({"jsonrpc": "2.0", "id": 2, "method": "unknown/method"})]) + "\n"
        out = io.StringIO()
        server.serve(io.StringIO(lines), out, client_factory=lambda: FakeClient())
        replies = [json.loads(l) for l in out.getvalue().splitlines()]
        self.assertEqual([r.get("id") for r in replies], [1, None, 2])
        self.assertEqual(replies[1]["error"]["code"], -32700)
        self.assertEqual(replies[2]["error"]["code"], -32601)


if __name__ == "__main__":
    unittest.main()
