import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from app.main import app


@patch.dict(os.environ, APP_USERNAME="user", APP_PASSWORD="pass", OPENAI_API_KEY="test")
class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.payload = {"url": "https://www.reddit.com/r/DotA2/comments/abc123/matches/"}

    def request(self):
        return self.client.post("/api/review", json=self.payload, auth=("user", "pass"))

    def test_guards(self):
        self.assertEqual(self.client.post("/api/review", json=self.payload).status_code, 401)
        with patch.dict(os.environ, OPENAI_API_KEY=""):
            self.assertEqual(self.request().status_code, 503)
        self.payload["url"] = "invalid"
        self.assertEqual(self.request().status_code, 400)

    @patch("app.review.httpx.post")
    @patch("app.review.init_reddit_client")
    def test_review(self, client, api):
        post = client.return_value.submission.return_value
        post.id, post.title, post.num_comments = "abc123", "Final", 2
        def comment(id, parent, stamp):
            return SimpleNamespace(id=id, parent_id=parent, created_utc=stamp,
                                   body="clip", author="somebody", stickied=False, score=1)
        a, b = comment("aaa", "t3_abc123", 1), comment("bbb", "t1_aaa", 2)
        post.comments.list.return_value = [b, a, a]
        post.comments.replace_more.return_value = []
        api.return_value.json.return_value = {"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "Watch [bbb]"}]}]}
        response = self.request()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["count"], 2)
        self.assertEqual(list(response.json()["links"]), ["bbb"])
        payload = api.call_args.kwargs["json"]
        self.assertFalse(payload["store"])
        self.assertNotIn("somebody", payload["input"])
        self.assertEqual(json.loads(payload["input"])["rows"][1][:3],
                         ["bbb", "t1_aaa", "1970-01-01 00:00:02"])
        api.return_value.status_code = 429
        self.assertEqual(self.request().status_code, 429)
