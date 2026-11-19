"""Separate MCP process that owns the sandbox ticket database."""

import argparse
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP

from ticket_store import TicketStore


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    args = parser.parse_args()
    store = TicketStore(args.database)
    server = FastMCP("Sandbox Ticket Server")

    @server.tool()
    def read_ticket(ticket_id: str) -> dict[str, str | int]:
        """Return a ticket from the upstream database."""
        return store.read(ticket_id)

    @server.tool()
    def update_ticket(
        operation_id: str, ticket_id: str,
        status: Literal["Open", "In progress", "Resolved"],
        expected_revision: int, expires_at: float,
    ) -> dict[str, str | int]:
        """Apply one revision-checked ticket update."""
        return store.apply_upstream(operation_id, ticket_id, status, expected_revision, expires_at)

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
