"""The launcher exit status must reflect browser handoff, not just Uvicorn startup."""

from contextlib import redirect_stderr
from io import StringIO
from threading import Event
import unittest
from unittest.mock import patch
from webbrowser import Error

from noticebridge.desktop import _serve_with_browser_handoff


class Server:
    def __init__(self, started=True):
        self.started = False
        self._stop = False
        self.should_start = started
        self.observed_opener = Event()
        self.response_sockets = None

    @property
    def should_exit(self):
        return self._stop

    @should_exit.setter
    def should_exit(self, value):
        self._stop = value
        self.observed_opener.set()

    def run(self, *, sockets):
        self.response_sockets = sockets
        self.started = self.should_start
        if self.started and not self.observed_opener.wait(3):
            raise AssertionError("Handoff thread did not activate")


class DesktopHandoffTests(unittest.TestCase):
    def exercise(self, outcome):
        server = Server()
        private = "http://127.0.0.1:34567/#nb-session=not-a-real-session"
        listener = object()
        logs = StringIO()

        def opener(url, *, new):
            self.assertEqual((url, new), (private, 1))
            if isinstance(outcome, Exception):
                raise outcome
            if outcome:
                server.observed_opener.set()
            return outcome

        with patch("noticebridge.desktop.webbrowser.open", side_effect=opener) as called:
            with redirect_stderr(logs):
                code = _serve_with_browser_handoff(server, listener, private)

        self.assertEqual(server.response_sockets, [listener])
        self.assertTrue(server.started)
        called.assert_called_once()
        self.assertNotIn(private, logs.getvalue())
        return server, code, logs.getvalue()

    def test_browser_opener_false_or_error_cannot_report_success(self):
        for outcome in [False, Error("no launcher"), OSError("cannot launch")]:
            with self.subTest(outcome=outcome):
                server, code, message = self.exercise(outcome)
                self.assertEqual(code, 2)
                self.assertTrue(server.should_exit)
                self.assertIn("Could not open the system browser", message)

    def test_browser_opener_success_keeps_zero_exit(self):
        server, code, message = self.exercise(True)
        self.assertEqual(code, 0)
        self.assertFalse(server.should_exit)
        self.assertEqual(message, "")

    def test_unstarted_server_does_not_open_browser(self):
        with patch("noticebridge.desktop.webbrowser.open") as opened:
            code = _serve_with_browser_handoff(Server(started=False), object(), "unused")
        self.assertEqual(code, 2)
        opened.assert_not_called()


if __name__ == "__main__":
    unittest.main()