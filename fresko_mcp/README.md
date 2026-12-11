# Fresko MCP server (AI assistant connector)

Lets an AI assistant read Fresko reports and prepare drafts. **It can never approve,
verify, reject, reverse or post anything.** People do that in Fresko. The server
refuses to start if such a tool is ever added.

- Standard library only: Python 3.10 or newer, nothing to install.
- Runs on the user's own computer and talks to the Fresko site over HTTPS.
- Uses the user's **own Frappe API key**, so the assistant can see and do exactly
  what that person can, and no more.

## Tools

| Tool | What it does | Writes? |
|---|---|---|
| `today_todo` | What is waiting for you today | No |
| `list_containers` | Containers you may read | No |
| `container_report` | Stock, sales, receivables, debtor statement, sale sheet or expense sheet for one container | No |
| `debtor_statement` | One debtor (for example SNS) across all containers, with total | No |
| `payment_sheet` | One debtor's numbered receipts, their container splits, set-offs and totals | No |
| `debtor_cycle` | One debtor's cycle per container: rates asked, sheet shared, payment asked, queries | No |
| `preview_payment_split` | Payment-queue split preview for one receipt (rates-final order, optional priority) | No |
| `draft_payment_split` | Creates that split as allocations **waiting for approval** | Draft only |
| `draft_rate_sheet` | Proposes rates from one rate sheet **waiting for approval** | Draft only |

## Setup

1. In Fresko, open your user, go to **Settings**, then **API Access**, and generate
   your API key and secret. Keep them private; never commit them.
2. Copy `fresko_mcp/server.py` to your computer.
3. Add the server to your assistant, replacing the placeholders.

**Claude Desktop** (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "fresko": {
      "command": "python",
      "args": ["C:/path/to/fresko_mcp/server.py"],
      "env": {
        "FRESKO_URL": "https://your-fresko-site",
        "FRESKO_API_KEY": "<your api key>",
        "FRESKO_API_SECRET": "<your api secret>"
      }
    }
  }
}
```

**Gemini CLI** (`~/.gemini/settings.json`): add the same `mcpServers` block.

**ChatGPT** connects only to MCP servers hosted on the internet, not to programs on
your computer. That needs a hosted version of this server behind HTTPS and login,
which is planned with the live server setup.

## Safety

- `FRESKO_URL` must be `https://`; `http://localhost` is accepted for testing only.
- Unknown tools, unexpected arguments and missing arguments are refused before any
  network call.
- Server refusals (for example `STALE_VERSION`, `BANK_PENDING_INELIGIBLE`) are passed
  back as text. Credentials are never echoed.
- Draft results always say `draft_only: true` and that a different person must
  approve.

Tests: `python -m unittest discover -s fresko_mcp -p "test_server.py"`.
