"""离线回归测试，使用临时目录，不改变正式快照。"""
import json
import tempfile
import unittest
from unittest.mock import patch

import requests

from src.clients import opentargets as ot
from src.clients.http_utils import SnapshotClient


def response(status, payload):
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps(payload).encode()
    return r


class ClientTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.client = SnapshotClient(tmp.name)
        self.addCleanup(self.client.session.close)

    @patch("src.clients.http_utils.time.sleep")
    def test_backoff_and_snapshot(self, sleep):
        replies = [response(n, {}) for n in [429, 503, 500, 200]]
        with patch.object(self.client.session, "request", side_effect=replies) as send:
            snap = self.client.request_json("GET", "https://example.org")
            self.assertEqual(send.call_count, 4)
            self.assertEqual(send.call_args.kwargs["timeout"], 20)
            self.assertEqual([c.args[0] for c in sleep.call_args_list if c.args[0] >= 1], [1,2,4])
            self.assertEqual(snap, SnapshotClient(self.client.cache_dir).request_json("GET", "https://example.org"))
            self.assertEqual(set(snap), {"fetched_at","source","payload"})

    def test_graphql_errors_not_cached(self):
        with patch.object(ot, "HTTP", self.client), patch.object(
                self.client.session, "request", return_value=response(200, {"errors":[{"message":"failed"}]})):
            self.assertEqual(ot.resolve_target("PGR")["status"], "error")
            self.assertFalse(list(self.client.cache_dir.glob("*.json")))

    def test_no_fuzzy_match(self):
        with patch.object(ot, "_query", return_value=({"search":{"hits":[{"name":"PGRMC1"}]}}, "now")):
            self.assertEqual(ot.resolve_target("PGR")["status"], "not_found")

    def test_mouse_class_is_not_direct_evidence(self):
        rows = [{"modelPhenotypeLabel":"male infertility",
                 "modelPhenotypeClasses":[{"label":"reproductive system phenotype"}]},
                {"modelPhenotypeLabel":"female infertility"},
                {"modelPhenotypeLabel":"abnormal implantation"},
                {"modelPhenotypeLabel":"neonatal lethality"}]
        self.assertEqual([h["label_matches"] for h in ot.mouse_hits(rows)],
                         [[], ["female_infertility"], ["implantation"]])

    @patch("src.clients.http_utils.time.sleep")
    def test_retry_limit(self, sleep):
        with patch.object(self.client.session,"request",return_value=response(503, {})):
            with self.assertRaises(requests.HTTPError):
                self.client.request_json("GET", "https://example.org")
            self.assertEqual(self.client.attempts, 4)
            self.assertFalse(list(self.client.cache_dir.glob("*.json")))
