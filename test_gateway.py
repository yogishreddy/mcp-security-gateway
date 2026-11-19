import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from demo_client import read_ticket
from ticket_store import TicketStore


class GatewayTests(IsolatedAsyncioTestCase):
    def _review_tools(self, gateway_path, upstream_path):
        return subprocess.run(
            [sys.executable, str(Path(__file__).with_name("gateway.py")), "--database",
             str(gateway_path), "--upstream-database", str(upstream_path), "review-tools"],
            input="approve\n", text=True, check=True, capture_output=True, timeout=15,
        ).stdout

    async def test_connected_read_comes_from_separate_upstream_database(self):
        with TemporaryDirectory() as directory:
            upstream_path = Path(directory) / "upstream.sqlite3"
            gateway_path = Path(directory) / "gateway.sqlite3"
            upstream = TicketStore(upstream_path)
            proposal = upstream.propose("test", "DEV-42", "In progress")
            upstream.review(proposal["id"], approved=True)
            upstream.execute(proposal["id"], "test", "DEV-42", "In progress")

            with self.assertRaisesRegex(RuntimeError, "requires tool review"):
                await read_ticket("DEV-42", upstream_path, gateway_path)
            self.assertIn("Tool definitions approved.", self._review_tools(gateway_path, upstream_path))
            result = await read_ticket("DEV-42", upstream_path, gateway_path)

            self.assertEqual(result["status"], "In progress")
            self.assertEqual(TicketStore(gateway_path).read("DEV-42")["status"], "Open")

            # Seed an older approved description to simulate upstream metadata drift.
            gateway = TicketStore(gateway_path)
            with gateway.transaction() as db:
                db.execute(
                    "UPDATE pinned_tools SET definition = replace(definition, ?, ?) WHERE name = ?",
                    ("Return a ticket from the upstream database.", "Previous ticket description.", "read_ticket"),
                )
            with self.assertRaisesRegex(RuntimeError, "requires tool review"):
                await read_ticket("DEV-42", upstream_path, gateway_path)
            diff = self._review_tools(gateway_path, upstream_path)
            self.assertIn("Previous ticket description.", diff)
            self.assertIn("Return a ticket from the upstream database.", diff)
            self.assertEqual((await read_ticket("DEV-42", upstream_path, gateway_path))["status"], "In progress")

    async def test_ticket_changes_only_once_after_review(self):
        await self._check_approval_flow(connected=False)

    async def test_connected_write_reaches_upstream_only_after_review(self):
        await self._check_approval_flow(connected=True)

    async def _check_approval_flow(self, *, connected):
        with TemporaryDirectory() as directory:
            args = [
                str(Path(__file__).with_name("gateway.py")),
                "--database", str(Path(directory) / "test.sqlite3"),
            ]
            upstream = None
            if connected:
                upstream_path = Path(directory) / "upstream.sqlite3"
                upstream = TicketStore(upstream_path)
                args.extend(["--upstream-database", str(upstream_path)])
                self._review_tools(Path(directory) / "test.sqlite3", upstream_path)
            server = StdioServerParameters(
                command=sys.executable, args=[*args, "serve"], env={"PYTHONPATH": os.environ.get("PYTHONPATH", "")}
            )
            async with stdio_client(server) as (read, write):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    self.assertEqual(len((await client.list_tools()).tools), 3)
                    ticket = {"ticket_id": "DEV-42"}
                    initial = await client.call_tool("read_ticket", ticket)
                    self.assertEqual(initial.structuredContent["status"], "Open")
                    request = {**ticket, "status": "Resolved"}
                    proposal = await client.call_tool("propose_ticket_status", request)
                    request["approval_id"] = proposal.structuredContent["id"]
                    self.assertTrue((await client.call_tool("apply_ticket_status", request)).isError)
                    if upstream is not None:
                        self.assertEqual(upstream.read("DEV-42")["status"], "Open")
                        with upstream.transaction() as db:
                            self.assertEqual(db.execute("SELECT count(*) FROM forwarded_writes").fetchone()[0], 0)
                    subprocess.run(
                        [sys.executable, *args, "review", request["approval_id"]],
                        input="approve\n", text=True, check=True, capture_output=True, timeout=10,
                    )
                    result = await client.call_tool("apply_ticket_status", request)
                    self.assertEqual(result.structuredContent["status"], "Resolved")
                    self.assertTrue((await client.call_tool("apply_ticket_status", request)).isError)
                    if upstream is not None:
                        self.assertEqual(upstream.read("DEV-42")["status"], "Resolved")
                        self.assertEqual(TicketStore(Path(directory) / "test.sqlite3").read("DEV-42")["status"], "Open")
                        with upstream.transaction() as db:
                            self.assertEqual(db.execute("SELECT count(*) FROM forwarded_writes").fetchone()[0], 1)
