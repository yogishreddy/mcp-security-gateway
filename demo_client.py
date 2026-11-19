"""Run a ticket read or an interactive approval through both MCP connections."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def read_ticket(ticket_id, upstream_database, gateway_database, *, propose_status=None):
    gateway = StdioServerParameters(
        command=sys.executable,
        args=[
            str(Path(__file__).with_name("gateway.py").resolve()),
            "--database", str(gateway_database.resolve()),
            "--upstream-database", str(upstream_database.resolve()),
            "serve",
        ],
        env={"PYTHONPATH": os.environ.get("PYTHONPATH", "")},
    )
    async with stdio_client(gateway) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            result = await client.call_tool("read_ticket", {"ticket_id": ticket_id})
            if propose_status is not None and not result.isError:
                request = {"ticket_id": ticket_id, "status": propose_status}
                result = await client.call_tool("propose_ticket_status", request)
                if not result.isError and result.structuredContent is not None:
                    request["approval_id"] = result.structuredContent["id"]
                    await asyncio.to_thread(
                        input, "Review the proposal in your browser, then press Enter here to apply: "
                    )
                    result = await client.call_tool("apply_ticket_status", request)
    if result.isError or result.structuredContent is None:
        detail = next((item.text for item in result.content if item.type == "text"), None)
        raise RuntimeError(detail or "The gateway could not return the ticket.")
    return result.structuredContent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ticket", default="DEV-42")
    parser.add_argument("--propose-status", choices=["Open", "In progress", "Resolved"])
    parser.add_argument("--upstream-database", type=Path, default=Path("upstream.sqlite3"))
    parser.add_argument("--gateway-database", type=Path, default=Path("demo.sqlite3"))
    args = parser.parse_args()
    try:
        ticket = asyncio.run(read_ticket(
            args.ticket, args.upstream_database, args.gateway_database,
            propose_status=args.propose_status,
        ))
    except RuntimeError as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(ticket, indent=2))


if __name__ == "__main__":
    main()
