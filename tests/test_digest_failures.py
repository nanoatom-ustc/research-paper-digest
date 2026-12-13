import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from crossref_fetcher import CrossrefFetchError
from main import PaperDailyDigest, main
from sent_history import SentHistory, paper_keys


PAPER = {"id": "paper-1", "title": "Quantum paper", "published": "2026-10-07", "source": "APS"}


def source(name, papers=None, error=None):
    fetcher = Mock(source_name=name)
    fetcher.fetch_recent_papers.return_value = papers or []
    fetcher.fetch_recent_papers.side_effect = error
    return fetcher


class DigestFailureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = temporary.name + "/sent.json"
        env = patch.dict(os.environ, {"SENT_HISTORY_PATH": self.path})
        env.start()
        self.addCleanup(env.stop)

    def make_digest(self, fetchers):
        with patch("main.Config.SEARCH_SOURCES", []):
            digest = PaperDailyDigest()
        digest.fetchers = fetchers
        return digest

    @patch("smtplib.SMTP.connect")
    @patch("main.Config.SEARCH_SOURCES", ["arxiv"])
    @patch("main.ArxivFetcher")
    def test_cli_updates_index_without_email(self, arxiv, connect):
        arxiv.return_value = source("arXiv", [PAPER])
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "SENT_HISTORY_PATH": self.path}, clear=True):
            self.assertEqual(main(), 0)
        self.assertEqual(SentHistory(self.path).keys, paper_keys(PAPER))
        connect.assert_not_called()

    def test_empty_success_is_successful(self):
        digest = self.make_digest([source("arXiv")])
        self.assertTrue(digest.run())
        self.assertEqual(SentHistory(self.path).keys, set())

    def test_failed_source_returns_failure(self):
        digest = self.make_digest([source("arXiv", error=RuntimeError("429"))])
        self.assertFalse(digest.run())
        self.assertEqual(digest.failed_sources, ["arXiv"])

    def test_mixed_sources_continue_after_failure(self):
        healthy = source("APS", [PAPER])
        digest = self.make_digest([source("arXiv", error=RuntimeError("429")), healthy])
        self.assertFalse(digest.run())
        healthy.fetch_recent_papers.assert_called_once()
        self.assertEqual(SentHistory(self.path).keys, paper_keys(PAPER))
        self.assertEqual(digest.failed_sources, ["arXiv"])

    def test_failed_sources_reset_after_recovery(self):
        fetcher = source("arXiv", error=RuntimeError("429"))
        digest = self.make_digest([fetcher])
        self.assertFalse(digest.run())
        fetcher.fetch_recent_papers.side_effect = None
        self.assertTrue(digest.run())
        self.assertEqual(digest.failed_sources, [])

    def test_multiple_failed_sources_are_reported(self):
        digest = self.make_digest([source(name, error=RuntimeError("offline")) for name in ("arXiv", "APS")])
        self.assertFalse(digest.run())
        self.assertEqual(digest.failed_sources, ["arXiv", "APS"])

    def test_partial_crossref_results_retained_and_reported(self):
        fetcher = source("APS", error=CrossrefFetchError("one keyword failed", [PAPER]))
        digest = self.make_digest([fetcher, source("Nature")])
        self.assertFalse(digest.run())
        self.assertEqual(SentHistory(self.path).keys, paper_keys(PAPER))
        self.assertEqual(digest.failed_sources, ["APS"])

    @patch("main.Config.validate")
    @patch.dict("os.environ", {"RUN_MODE": "ci"})
    def test_cli_failure_exit_status(self, validate):
        digest = self.make_digest([source("arXiv", error=RuntimeError("429"))])
        with patch("main.PaperDailyDigest", return_value=digest):
            self.assertEqual(main(), 1)


if __name__ == "__main__":
    unittest.main()
