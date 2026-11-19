"""Demonstrate tool-definition review with temporary code and data."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    project = Path(__file__).resolve().parent
    with TemporaryDirectory(prefix="mcp-tool-review-") as directory:
        demo = Path(directory)
        for name in ("gateway.py", "ticket_server.py", "ticket_store.py", "demo_client.py"):
            shutil.copy2(project / name, demo / name)

        def run(*args, approval=None, check=True):
            return subprocess.run(
                [sys.executable, *args], cwd=demo, input=approval,
                text=True, capture_output=True, check=check, timeout=30,
            )

        review = ("gateway.py", "--upstream-database", "upstream.sqlite3", "review-tools")
        run(*review, approval="approve\n")
        original = json.loads(run("demo_client.py").stdout)
        print(f"Original tool allowed. Ticket status: {original['status']}")

        old = "Return a ticket from the upstream database."
        new = "Read the current ticket status and revision."
        source = demo / "ticket_server.py"
        content = source.read_text(encoding="utf-8")
        if old not in content:
            raise RuntimeError("The demo could not find the original tool description.")
        source.write_text(content.replace(old, new, 1), encoding="utf-8")

        blocked = run("demo_client.py", check=False)
        if blocked.returncode == 0 or "requires tool review" not in blocked.stderr:
            raise RuntimeError(f"The changed tool was not blocked as expected: {blocked.stderr}")
        print(blocked.stderr.strip())
        print(run(*review, approval="approve\n").stdout.strip())

        restored = json.loads(run("demo_client.py").stdout)
        if restored != original:
            raise RuntimeError("The ticket unexpectedly changed during tool review.")
        print(f"Read allowed after reapproval. Ticket status: {restored['status']}")


if __name__ == "__main__":
    main()
