"""Fresko MCP server: lets Claude, Gemini or ChatGPT-style assistants read Fresko
reports and prepare drafts, without ever approving anything.

Standard library only (Fresko dependency policy). It speaks the Model Context
Protocol over stdio (newline-delimited JSON-RPC 2.0) and calls the Fresko Frappe
site over HTTPS with the signed-in person's own API key, so it can do exactly what
that person may do and nothing more. Approve, verify, reject and reverse are
deliberately not exposed and are refused even if requested.

Configuration (environment variables, never committed):
  FRESKO_URL         https://your-fresko-site   (HTTPS required; http://localhost allowed for testing)
  FRESKO_API_KEY     the user's Frappe API key
  FRESKO_API_SECRET  the user's Frappe API secret
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "fresko-universe", "version": "0.1.0"}
TIMEOUT_SECONDS = 60
MAX_RESPONSE_BYTES = 2_000_000
# Words that must never appear in a callable method: humans decide, AI only proposes.
FORBIDDEN_WORDS = ("approve", "verify", "reject", "reverse", "cancel", "delete", "submit", "post", "set_value", "insert", "save")

STRING = {"type": "string"}
TOOLS = {
    "today_todo": {
        "description": "What is waiting for the signed-in person today: approvals, verifications, unpriced sales, unallocated receipts and open exceptions. Read-only.",
        "method": "fresko_universe.fresko_core.services.operator_service.get_operator_action_feed",
        "http": "GET", "params": {}, "required": [],
    },
    "list_containers": {
        "description": "Company and containers the signed-in person may read, plus supported report names. Read-only.",
        "method": "fresko_universe.reporting_engine.get_report_context",
        "http": "GET", "params": {}, "required": [],
    },
    "container_report": {
        "description": "One container report: container_stock, sales, receivables, debtor_statement, sale_sheet (lot/count, qty, rate, amount by debtor) or expense_sheet (approved bills by category and who paid). UNKNOWN values are not zero. Read-only.",
        "method": "fresko_universe.reporting_engine.execute_report",
        "http": "GET",
        "params": {"report": {"type": "string", "enum": ["container_stock", "sales", "receivables", "debtor_statement", "sale_sheet", "expense_sheet"]},
                   "container": STRING, "as_of": STRING},
        "required": ["report", "container"],
    },
    "debtor_statement": {
        "description": "Statement for one debtor (for example SNS) across all containers, oldest first, with a grand total. CLEARED means covered on bank slips (bank pending); SETTLED means bank-cleared. Read-only.",
        "method": "fresko_universe.reporting_engine.execute_debtor_master",
        "http": "GET", "params": {"debtor": STRING, "as_of": STRING}, "required": ["debtor"],
    },
    "payment_sheet": {
        "description": "Numbered receipt register for one debtor (for example SNS): date, mode, reference, amount, bank state, how each receipt was split across containers, set-offs and control totals. Read-only.",
        "method": "fresko_universe.reporting_engine.execute_payment_sheet",
        "http": "GET", "params": {"debtor": STRING, "as_of": STRING}, "required": ["debtor"],
    },
    "debtor_cycle": {
        "description": "Where one debtor (for example SNS) stands on each container: rates asked, sale sheet shared, payment asked, and open or resolved queries. Read-only.",
        "method": "fresko_universe.cycle.get_debtor_cycle",
        "http": "GET", "params": {"customer": STRING}, "required": ["customer"],
    },
    "preview_payment_split": {
        "description": "Preview how one approved, attributed receipt would be split across the debtor's containers. Containers are paid in the order their rates became final; containers still waiting for rates get nothing. Optional priority lists containers to pay first. Nothing is written. Read-only.",
        "method": "fresko_universe.money.plan_oldest_first_allocation",
        "http": "GET", "params": {"collection": STRING, "priority": {"type": "array", "items": STRING}}, "required": ["collection"],
    },
    "draft_payment_split": {
        "description": "DRAFT ONLY: create the payment split for one receipt (rates-final order, optional priority containers first) as allocations waiting for a different person to verify and approve. Requires the Accounts role.",
        "method": "fresko_universe.money.propose_oldest_first_allocation",
        "http": "POST", "params": {"collection": STRING, "evidence": STRING, "source_event_id": STRING,
                                   "priority": {"type": "array", "items": STRING}},
        "required": ["collection", "evidence", "source_event_id"], "draft": True,
    },
    "draft_rate_sheet": {
        "description": "DRAFT ONLY: propose rates from one selling-agent rate sheet for one container. Each row is {sale, line_key, rate, expected_version}. Rates stay PROPOSED until Accounts verify and an Approver approves. Requires a sales maker role.",
        "method": "fresko_universe.commercial.propose_rate_sheet",
        "http": "POST",
        "params": {"container": STRING, "evidence": STRING, "source_event_id": STRING, "reason": STRING,
                   "rows": {"type": "array", "items": {"type": "object", "properties": {
                       "sale": STRING, "line_key": STRING, "rate": STRING, "expected_version": {"type": ["integer", "string"]}},
                       "required": ["sale", "line_key", "rate", "expected_version"], "additionalProperties": False}}},
        "required": ["container", "evidence", "source_event_id", "reason", "rows"], "draft": True,
    },
}


class ToolError(Exception):
    pass


def assert_safe_catalog(tools=TOOLS):
    """Refuse to start if any tool could approve, verify, post or mutate truth directly."""
    for name, spec in tools.items():
        leaf = spec["method"].rsplit(".", 1)[-1].lower()
        if any(word in leaf for word in FORBIDDEN_WORDS):
            raise RuntimeError(f"Unsafe Fresko MCP tool {name}: {spec['method']}")
        if spec["http"] == "POST" and not spec.get("draft"):
            raise RuntimeError(f"Write tool {name} must be explicitly marked draft-only")
        if not leaf.startswith(("get_", "execute_", "plan_", "propose_")):
            raise RuntimeError(f"Fresko MCP tool {name} is not a read, plan or propose method")


def tool_list():
    out = []
    for name, spec in TOOLS.items():
        out.append({"name": name, "description": spec["description"],
                    "inputSchema": {"type": "object", "properties": spec["params"],
                                    "required": spec["required"], "additionalProperties": False}})
    return out


class FreskoClient:
    def __init__(self, base_url, api_key, api_secret, opener=None):
        parsed = urllib.parse.urlparse(base_url or "")
        local = parsed.hostname in ("localhost", "127.0.0.1")
        if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
            raise RuntimeError("FRESKO_URL must use https (http only for localhost testing)")
        if not api_key or not api_secret:
            raise RuntimeError("FRESKO_API_KEY and FRESKO_API_SECRET are required")
        self.base = base_url.rstrip("/")
        self._auth = f"token {api_key}:{api_secret}"
        self._open = opener or urllib.request.urlopen

    def call(self, method, http, args):
        url = f"{self.base}/api/method/{method}"
        data = None
        if http == "GET":
            if args:
                url += "?" + urllib.parse.urlencode({k: v if isinstance(v, str) else json.dumps(v) for k, v in args.items()})
        else:
            data = json.dumps(args).encode("utf-8")
        request = urllib.request.Request(url, data=data, method=http,
                                         headers={"Authorization": self._auth, "Accept": "application/json",
                                                  "Content-Type": "application/json"})
        try:
            with self._open(request, timeout=TIMEOUT_SECONDS) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as error:
            raise ToolError(_server_message(error)) from None
        except urllib.error.URLError:
            raise ToolError("Fresko server unreachable") from None
        if len(body) > MAX_RESPONSE_BYTES:
            raise ToolError("Fresko response too large")
        try:
            return json.loads(body).get("message")
        except (ValueError, AttributeError):
            raise ToolError("Unexpected Fresko response") from None


def _server_message(error):
    # Surface the server's own refusal text (for example STALE_VERSION), never credentials.
    try:
        payload = json.loads(error.read(65536) or b"{}")
        messages = json.loads(payload.get("_server_messages") or "[]")
        text = json.loads(messages[0]).get("message") if messages else payload.get("exception")
    except (ValueError, TypeError, AttributeError, IndexError):
        text = None
    return f"Fresko refused ({error.code}): {text or 'request not allowed'}"


def call_tool(client, name, arguments):
    spec = TOOLS.get(name)
    if not spec:
        raise ToolError(f"Unknown tool {name}")
    arguments = arguments or {}
    if not isinstance(arguments, dict) or set(arguments) - set(spec["params"]):
        raise ToolError("Unexpected arguments")
    missing = [key for key in spec["required"] if arguments.get(key) in (None, "")]
    if missing:
        raise ToolError("Missing arguments: " + ", ".join(missing))
    result = client.call(spec["method"], spec["http"], arguments)
    if spec.get("draft"):
        result = {"draft_only": True, "approval_required": "A different person must verify and approve in Fresko.", "result": result}
    return result


def handle(message, client_factory):
    method, msg_id = message.get("method"), message.get("id")
    if msg_id is None:
        return None  # notifications (for example notifications/initialized) need no reply
    if method == "initialize":
        return _ok(msg_id, {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                            "serverInfo": SERVER_INFO,
                            "instructions": "Fresko ledger is the truth. You may read and prepare drafts only; people approve. UNKNOWN is not zero."})
    if method == "ping":
        return _ok(msg_id, {})
    if method == "tools/list":
        return _ok(msg_id, {"tools": tool_list()})
    if method == "tools/call":
        params = message.get("params") or {}
        try:
            result = call_tool(client_factory(), params.get("name"), params.get("arguments"))
            return _ok(msg_id, {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)}],
                                "isError": False})
        except (ToolError, RuntimeError) as error:
            return _ok(msg_id, {"content": [{"type": "text", "text": str(error)}], "isError": True})
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def _ok(msg_id, result):
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def serve(stdin=sys.stdin, stdout=sys.stdout, client_factory=None):
    assert_safe_catalog()
    cache = {}

    def default_factory():
        if "client" not in cache:
            cache["client"] = FreskoClient(os.environ.get("FRESKO_URL"), os.environ.get("FRESKO_API_KEY"),
                                           os.environ.get("FRESKO_API_SECRET"))
        return cache["client"]
    factory = client_factory or default_factory
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            reply = handle(message, factory) if isinstance(message, dict) else None
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()


if __name__ == "__main__":
    serve()
