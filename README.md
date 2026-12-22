# MCP Ticket Approval Demo

A local prototype that lets an MCP client propose a sandbox ticket change for human review. Approval covers one ticket, one proposed status, the ticket revision, and the demo caller. A successful write consumes the approval and records the execution in the same SQLite transaction.

## Run locally

Install Python 3.11 or newer. From the project directory on Windows, create a virtual environment and install the dependency:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Use that interpreter for the commands below, either directly or by activating the environment. On macOS or Linux, the interpreter is `.venv/bin/python`.

```sh
python gateway.py serve
```

Configure your MCP client to launch the second command over stdio. Use absolute paths for the Python interpreter and script if your client starts in a different directory. The server seeds ticket `DEV-42` with status `Open`.

1. Call `read_ticket` for `DEV-42`.
2. Call `propose_ticket_status` for `DEV-42` with status `Resolved`. Copy the returned approval ID.
3. In a separate terminal, run `python gateway.py review APPROVAL_ID`. Review the values and type `approve` or `reject`.
4. Call `apply_ticket_status` with the same approval ID, ticket, and proposed status. A second application is denied.

The approval demo uses one local identity and an embedded ticket store. The reviewer runs in a trusted local terminal.

## Run a read through two MCP connections

```sh
python gateway.py --upstream-database upstream.sqlite3 review-tools
python demo_client.py
```

Review the displayed definitions and type `approve` to establish the approved baseline. If an upstream definition changes, the gateway blocks calls to that tool. Run the review command again to see the old and new definitions and approve the change if appropriate. The gateway advertises its own fixed tool descriptions and checks the upstream before dispatch.

The Python client launches the gateway. The gateway launches a separate ticket MCP server, which reads from its own `upstream.sqlite3` database. The ticket result travels back through both MCP connections.

To use the approval workflow through an MCP client, configure it to launch `python gateway.py --upstream-database upstream.sqlite3 serve` from the project directory. Use the same review command as in the standalone demo. The gateway keeps the approval locally and sends the approved write to the upstream database. The upstream checks the ticket revision and records each operation ID once.

`python -m unittest -v` verifies the standalone and connected approval flows and checks that a changed tool definition is blocked until reapproved.

## Review a ticket change in the browser

After approving the upstream tool definitions, run `python review_web.py` in a second terminal and open [Ticket approvals](http://127.0.0.1:8765). In the first terminal, run `python demo_client.py --propose-status Resolved` for a ticket with a different current status. Refresh the browser, review the change, and choose Approve or Reject. Press Enter in the client terminal to request execution. An approval allows the write and a rejection blocks it.

The browser screen is a trusted local demo bound to loopback and shares the gateway database. Tool-definition review stays in the terminal. User authentication is planned.

## Demonstrate a changed tool definition

Run `python demo_tool_change.py` from the project directory. This scripted walkthrough uses temporary files and databases. It approves the original catalog, changes the upstream read tool's description, confirms the gateway blocks it, prints the diff, and verifies that the same ticket can be read after reapproval.

## Connect an MCP client to the gateway

Approve the upstream catalog first. Configure the client to launch the installed Python interpreter with absolute paths for the gateway script and both databases. For Codex, a stdio server entry uses this shape:

```toml
[mcp_servers.ticket_gateway]
command = "C:/path/to/.venv/Scripts/python.exe"
args = [
  "C:/path/to/project/gateway.py",
  "--database", "C:/path/to/project/demo.sqlite3",
  "--upstream-database", "C:/path/to/project/upstream.sqlite3",
  "serve",
]
```

Ask the client to read ticket `DEV-42` using the gateway. For a write, have it propose a new status, review the pending action in the browser, then ask the client to apply that approval. Use the same gateway database for the browser and the client.

To start with fresh demo data, choose two new database paths and approve the upstream catalog for those paths before running the demo.

### Approval history

The local review page shows the caller on each pending request. Below it, a read-only table shows the latest 25 reviewed or expired proposals in reverse creation order. Reload to refresh. Expiry is computed when viewing the page. Only local executions have recorded timestamps. Forwarded writes are identified separately. This is a snapshot of current request states, not a complete event log.
