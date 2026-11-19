"""Stdio MCP entry point for the local ticket approval demo."""

import argparse
import asyncio
from datetime import timedelta
from difflib import unified_diff
import json
import os
from pathlib import Path
import sys
from typing import Any, Literal

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp import FastMCP

from ticket_store import TicketStore


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, default=Path(__file__).with_name("demo.sqlite3"))
    parser.add_argument("--upstream-database", type=Path)
    parser.add_argument("command", choices=["serve", "review", "review-tools"])
    parser.add_argument("approval_id", nargs="?")
    args = parser.parse_args()
    if (args.command == "review") != bool(args.approval_id):
        parser.error("Supply an approval ID only with the review command.")
    if args.command == "review-tools" and args.upstream_database is None:
        parser.error("Tool review requires --upstream-database.")
    store = TicketStore(args.database)

    if args.command == "review":
        print(json.dumps(store.approval(args.approval_id), indent=2))
        decision = input("Type approve or reject, or press Enter to leave pending: ").strip()
        if decision in {"approve", "reject"}:
            store.review(args.approval_id, approved=decision == "approve")
            print(json.dumps(store.approval(args.approval_id), indent=2))
        return

    server = FastMCP("Ticket Approval Demo")
    caller = "local-demo-client"
    if args.upstream_database is not None:
        if args.upstream_database.resolve() == args.database.resolve():
            parser.error("Use separate databases for the gateway and ticket server.")
        caller += "|upstream:" + str(args.upstream_database.resolve())
    status_type = Literal["Open", "In progress", "Resolved"]

    def upstream_parameters():
        return StdioServerParameters(
            command=sys.executable,
            args=[
                str(Path(__file__).with_name("ticket_server.py").resolve()),
                "--database", str(args.upstream_database.resolve()),
            ],
            env={"PYTHONPATH": os.environ.get("PYTHONPATH", "")},
        )
    async def catalog(client):
        definitions = {}
        cursor = None
        seen_cursors = set()
        while True:
            page = await client.list_tools(cursor=cursor)
            for tool in page.tools:
                if tool.name not in {"read_ticket", "update_ticket"}:
                    continue
                if tool.name in definitions:
                    raise ValueError("Upstream published a duplicate tool name.")
                definitions[tool.name] = json.dumps(
                    tool.model_dump(mode="json", by_alias=True, exclude_none=True),
                    sort_keys=True, indent=2,
                )
            cursor = page.nextCursor
            if cursor is None:
                return definitions
            if cursor in seen_cursors:
                raise ValueError("Upstream repeated a tool catalog cursor.")
            seen_cursors.add(cursor)

    async def review_tools():
        async with stdio_client(upstream_parameters()) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=5)) as client:
                await client.initialize()
                observed = await catalog(client)
        if set(observed) != {"read_ticket", "update_ticket"}:
            raise ValueError("The upstream must publish both required ticket tools.")
        pinned = store.tool_definitions(caller)
        changed = {name: definition for name, definition in observed.items()
                   if pinned.get(name) != definition}
        if not changed:
            print("Both tool definitions already match the approved versions.")
            return
        for name, definition in sorted(changed.items()):
            print("\n".join(unified_diff(
                pinned.get(name, "").splitlines(), definition.splitlines(),
                fromfile=f"{name} (approved)", tofile=f"{name} (observed)", lineterm="",
            )))
        if input("Type approve to pin these definitions: ").strip() == "approve":
            store.pin_tools(caller, changed)
            print("Tool definitions approved.")

    if args.command == "review-tools":
        asyncio.run(review_tools())
        return

    async def call_upstream(tool, arguments):
        async with stdio_client(upstream_parameters()) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=5)) as client:
                await client.initialize()
                observed = (await catalog(client)).get(tool)
                approved = store.tool_definitions(caller).get(tool)
                result = None
                if observed is not None and approved == observed:
                    result = await client.call_tool(tool, arguments)
        if result is None:
            raise ValueError(f"Upstream definition for {tool} requires tool review.")
        if result.isError or result.structuredContent is None:
            detail = next((item.text for item in result.content if item.type == "text"), None)
            raise ValueError(detail or "The upstream ticket server returned no result.")
        return result.structuredContent

    @server.tool()
    async def read_ticket(ticket_id: str) -> dict[str, Any]:
        """Read the status of a sandbox ticket."""
        if args.upstream_database is None:
            return store.read(ticket_id)
        return await call_upstream("read_ticket", {"ticket_id": ticket_id})

    @server.tool()
    async def propose_ticket_status(ticket_id: str, status: status_type) -> dict[str, Any]:
        """Create a pending approval for a ticket change without changing the ticket."""
        snapshot = None
        if args.upstream_database is not None:
            snapshot = await read_ticket(ticket_id)
        return store.propose(caller, ticket_id, status, snapshot=snapshot)

    @server.tool()
    async def apply_ticket_status(approval_id: str, ticket_id: str, status: status_type) -> dict[str, Any]:
        """Apply a ticket change after a human has approved this exact request."""
        if args.upstream_database is None:
            return store.execute(approval_id, caller, ticket_id, status)
        request = store.authorize_forward(approval_id, caller, ticket_id, status)
        result = await call_upstream("update_ticket", {
            "operation_id": approval_id, "ticket_id": ticket_id, "status": status,
            "expected_revision": request["previous_revision"], "expires_at": request["expires_at"],
        })
        store.mark_forwarded(approval_id)
        return result
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
