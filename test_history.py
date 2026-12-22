from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from review_web import history_html
from ticket_store import TicketStore


class HistoryTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = TicketStore(Path(temp.name) / "test.sqlite3")

    def propose(self, caller):
        return self.store.propose(caller, "DEV-42", "Resolved")["id"]

    def test_review_and_execution(self):
        key = self.propose("<demo>")
        self.assertEqual(self.store.recent_reviews(), [])
        self.store.review(key, approved=True)
        self.assertEqual(self.store.recent_reviews()[0]["result"], "approved")
        self.store.execute(key, "<demo>", "DEV-42", "Resolved")
        history = self.store.recent_reviews()
        self.assertEqual([row["result"] for row in history], ["executed"])
        self.assertIsNotNone(history[0]["executed_at"])
        html = history_html(history)
        self.assertIn("&lt;demo&gt;", html)
        self.assertNotIn(key, html)
        self.assertNotIn("<form", html)

    def test_expiry_does_not_mutate_approvals(self):
        with patch("ticket_store.time", return_value=1):
            key = self.propose("demo")
            approved = self.propose("demo")
            self.store.review(approved, approved=True)
        self.assertEqual([r["result"] for r in self.store.recent_reviews()], ["expired", "expired"])
        self.assertEqual(self.store.approval(key)["state"], "pending")
        self.assertEqual(self.store.approval(approved)["state"], "approved")

    def test_limit_and_forwarding(self):
        for i in range(26):
            self.store.review(self.propose(str(i)), approved=False)
        key = self.propose("remote")
        self.store.review(key, approved=True)
        self.store.mark_forwarded(key)
        rows = self.store.recent_reviews()
        self.assertEqual(len(rows), 25)
        self.assertEqual(rows[0]["result"], "forwarded")
        self.assertIsNone(rows[0]["executed_at"])
        self.assertEqual((rows[-1]["caller"], rows[-1]["result"]), ("2", "rejected"))
