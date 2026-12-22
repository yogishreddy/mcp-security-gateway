"""Local demo ticket store and single-use approval workflow."""

from contextlib import contextmanager
import sqlite3
from time import time
from uuid import uuid4


class ApprovalError(ValueError):
    """A requested transition is unavailable or no longer valid."""


class TicketStore:
    def __init__(self, path):
        self.path = path
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS tickets (
                id TEXT PRIMARY KEY, status TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 0
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS approvals (
                id TEXT PRIMARY KEY, caller TEXT NOT NULL,
                ticket_id TEXT NOT NULL REFERENCES tickets(id),
                previous_status TEXT NOT NULL, previous_revision INTEGER NOT NULL,
                proposed_status TEXT NOT NULL,
                expires_at REAL NOT NULL, state TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS executions (
                approval_id TEXT PRIMARY KEY REFERENCES approvals(id),
                ticket_id TEXT NOT NULL REFERENCES tickets(id),
                previous_status TEXT NOT NULL, new_status TEXT NOT NULL,
                executed_at REAL NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS forwarded_writes (
                operation_id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL,
                status TEXT NOT NULL, revision INTEGER NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS pinned_tools (
                upstream TEXT NOT NULL, name TEXT NOT NULL, definition TEXT NOT NULL,
                PRIMARY KEY (upstream, name)
            )""")
            db.execute("INSERT OR IGNORE INTO tickets (id, status) VALUES ('DEV-42', 'Open')")

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def read(self, ticket_id):
        with self.transaction() as db:
            return dict(self._ticket(db, ticket_id))

    def propose(self, caller, ticket_id, status, *, ttl=300, snapshot=None):
        if status not in {"Open", "In progress", "Resolved"} or not 0 < ttl <= 3600:
            raise ApprovalError("Invalid ticket status or approval lifetime.")
        with self.transaction() as db:
            ticket = self._ticket(db, ticket_id) if snapshot is None else snapshot
            if ticket["status"] == status:
                raise ApprovalError("The ticket already has that status.")
            approval_id = uuid4().hex
            db.execute(
                "INSERT INTO approvals VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')",
                (approval_id, caller, ticket_id, ticket["status"], ticket["revision"],
                 status, time() + ttl),
            )
            return dict(self._approval(db, approval_id))

    def review(self, approval_id, *, approved):
        """Called by the local reviewer interface, separate from the agent."""
        with self.transaction() as db:
            request = self._approval(db, approval_id)
            if request["state"] != "pending" or request["expires_at"] <= time():
                raise ApprovalError("This request is no longer pending.")
            state = "approved" if approved else "rejected"
            db.execute("UPDATE approvals SET state = ? WHERE id = ?", (state, approval_id))

    def approval(self, approval_id):
        with self.transaction() as db:
            return dict(self._approval(db, approval_id))

    def pending_approvals(self):
        with self.transaction() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM approvals WHERE state = 'pending' AND expires_at > ? "
                "ORDER BY expires_at, id", (time(),)
            )]

    def recent_reviews(self):
        """Latest 25 non-pending requests by insertion order. Never consume approvals."""
        with self.transaction() as db:
            now = time()
            rows = db.execute("""
                SELECT a.caller, a.ticket_id, a.previous_status, a.previous_revision,
                       a.proposed_status, e.executed_at,
                       CASE WHEN a.state = 'used' AND e.approval_id IS NULL THEN 'forwarded'
                            WHEN a.state = 'used' THEN 'executed'
                            WHEN a.state IN ('pending', 'approved') AND a.expires_at <= ?
                                THEN 'expired'
                            ELSE a.state END AS result
                FROM approvals AS a LEFT JOIN executions AS e ON e.approval_id = a.id
                WHERE a.state != 'pending' OR a.expires_at <= ?
                ORDER BY a.rowid DESC LIMIT 25
            """, (now, now))
            return [dict(row) for row in rows]

    def tool_definitions(self, upstream):
        with self.transaction() as db:
            return dict(db.execute(
                "SELECT name, definition FROM pinned_tools WHERE upstream = ?", (upstream,)
            ).fetchall())

    def pin_tools(self, upstream, definitions):
        with self.transaction() as db:
            db.executemany(
                "INSERT INTO pinned_tools VALUES (?, ?, ?) "
                "ON CONFLICT(upstream, name) DO UPDATE SET definition = excluded.definition",
                [(upstream, name, definition) for name, definition in definitions.items()],
            )

    def authorize_forward(self, approval_id, caller, ticket_id, status):
        request = self.approval(approval_id)
        self._check_approval(request, caller, ticket_id, status)
        return request

    def mark_forwarded(self, approval_id):
        with self.transaction() as db:
            db.execute("UPDATE approvals SET state = 'used' WHERE id = ?", (approval_id,))

    def apply_upstream(self, operation_id, ticket_id, status, expected_revision, expires_at):
        with self.transaction() as db:
            previous = db.execute(
                "SELECT * FROM forwarded_writes WHERE operation_id = ?", (operation_id,)
            ).fetchone()
            if previous is not None:
                if (previous["ticket_id"], previous["status"], previous["revision"]) != (
                    ticket_id, status, expected_revision + 1
                ):
                    raise ApprovalError("Operation ID already belongs to another request.")
                return {"id": ticket_id, "status": status, "revision": previous["revision"]}
            if expires_at <= time():
                raise ApprovalError("Approval expired before the write.")
            ticket = self._ticket(db, ticket_id)
            if ticket["revision"] != expected_revision:
                raise ApprovalError("The ticket changed. Request a fresh review.")
            db.execute(
                "UPDATE tickets SET status = ?, revision = revision + 1 WHERE id = ?",
                (status, ticket_id),
            )
            db.execute(
                "INSERT INTO forwarded_writes VALUES (?, ?, ?, ?)",
                (operation_id, ticket_id, status, expected_revision + 1),
            )
            return dict(self._ticket(db, ticket_id))

    @staticmethod
    def _check_approval(request, caller, ticket_id, status):
        if (request["caller"], request["ticket_id"], request["proposed_status"]) != (
            caller, ticket_id, status
        ):
            raise ApprovalError("This approval does not cover the requested action.")
        if request["state"] != "approved" or request["expires_at"] <= time():
            raise ApprovalError("A current, unused approval is required.")

    def execute(self, approval_id, caller, ticket_id, status):
        with self.transaction() as db:
            request = self._approval(db, approval_id)
            self._check_approval(request, caller, ticket_id, status)
            now = time()
            ticket = self._ticket(db, ticket_id)
            if ticket["revision"] != request["previous_revision"]:
                raise ApprovalError("The ticket changed since this action was proposed.")
            db.execute(
                "UPDATE tickets SET status = ?, revision = revision + 1 WHERE id = ?",
                (status, ticket_id),
            )
            db.execute("UPDATE approvals SET state = 'used' WHERE id = ?", (approval_id,))
            db.execute(
                "INSERT INTO executions VALUES (?, ?, ?, ?, ?)",
                (approval_id, ticket_id, request["previous_status"], status, now),
            )
            return dict(self._ticket(db, ticket_id))

    @staticmethod
    def _ticket(db, ticket_id):
        ticket = db.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if ticket is None:
            raise ApprovalError("Ticket not found.")
        return ticket

    @staticmethod
    def _approval(db, approval_id):
        request = db.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        if request is None:
            raise ApprovalError("Approval request not found.")
        return request
