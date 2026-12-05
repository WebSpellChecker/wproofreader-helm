#!/usr/bin/env python3
"""Exercise release pushes against a local authenticated Git HTTP remote."""

import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from urllib.parse import urlsplit


SCRIPT = Path(__file__).with_name("push-development.sh").resolve()


class ReleasePushTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "checkout"
        self.repo.mkdir()
        self.remote = self.root / "remote.git"
        self.env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }
        self.git("init", "--quiet")
        self.git("config", "user.name", "Release test")
        self.git("config", "user.email", "release@example.invalid")
        self.git("commit", "--quiet", "--allow-empty", "-m", "Initial")
        self.initial = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("init", "--bare", "--quiet", str(self.remote))
        self.git("--git-dir", str(self.remote), "config", "http.receivepack", "true")
        self.git("push", "--quiet", str(self.remote), "HEAD:refs/heads/development")
        self.git("checkout", "--quiet", "-b", "feature")
        self.git("commit", "--quiet", "--allow-empty", "-m", "Release")
        self.release = self.git("rev-parse", "HEAD").stdout.strip()
        self.headers = []
        expected = "basic " + base64.b64encode(b"x-access-token:test-app-token").decode()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.serve_git()

            def do_POST(self):
                self.serve_git()

            def log_message(self, *args):
                pass

            def serve_git(self):
                headers = self.headers.get_all("Authorization", [])
                owner.headers.append(headers)
                if headers != [expected]:
                    self.send_response(401)
                    self.end_headers()
                    return
                url = urlsplit(self.path)
                env = {
                    **owner.env,
                    "GIT_PROJECT_ROOT": str(owner.root),
                    "GIT_HTTP_EXPORT_ALL": "1",
                    "PATH_INFO": url.path,
                    "QUERY_STRING": url.query,
                    "REQUEST_METHOD": self.command,
                    "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                    "REMOTE_USER": "release-test",
                }
                size = int(self.headers.get("Content-Length", "0"))
                env["CONTENT_LENGTH"] = str(size)
                result = subprocess.run(
                    ["git", "http-backend"], input=self.rfile.read(size),
                    env=env, capture_output=True, check=True,
                )
                raw_headers, body = result.stdout.split(b"\r\n\r\n", 1)
                parsed = [line.decode().split(": ", 1) for line in raw_headers.split(b"\r\n")]
                status = next((int(v.split()[0]) for k, v in parsed if k == "Status"), 200)
                self.send_response(status)
                for key, value in parsed:
                    if key != "Status":
                        self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.git("remote", "add", "origin", f"{self.url}/remote.git")
        # checkout v6+ keeps its auth in an included file under RUNNER_TEMP.
        included = self.root / "checkout-auth.config"
        self.git("config", "--file", str(included), f"http.{self.url}/.extraheader",
                 "AUTHORIZATION: basic checkout-token")
        self.git("config", "include.path", str(included))
        self.config_before = included.read_bytes()
        self.included = included

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, env=self.env,
                              capture_output=True, text=True, check=True)

    def push(self, token, commit="HEAD"):
        env = {**self.env, "GITHUB_SERVER_URL": self.url, "PUSH_TOKEN": token}
        return subprocess.run(["bash", str(SCRIPT), commit], cwd=self.repo,
                              env=env, capture_output=True, text=True)

    def remote_head(self):
        return self.git("--git-dir", str(self.remote), "rev-parse",
                        "refs/heads/development").stdout.strip()

    def test_missing_token_fails_without_using_checkout_credentials(self):
        result = self.push("")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("A release App token is required", result.stdout)
        self.assertEqual(self.headers, [])
        self.assertEqual(self.remote_head(), self.initial)

    def test_push_replaces_checkout_auth_and_rejects_non_fast_forward(self):
        result = self.push("test-app-token")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.remote_head(), self.release)
        self.assertTrue(self.headers)
        self.assertTrue(all(len(headers) == 1 for headers in self.headers))
        self.assertEqual(self.included.read_bytes(), self.config_before)
        self.assertNotIn("test-app-token", self.git("config", "--list").stdout)
        self.assertEqual(self.git("--git-dir", str(self.remote), "for-each-ref",
                                  "--format=%(refname)").stdout.strip(),
                         "refs/heads/development")
        self.git("reset", "--hard", self.initial)
        self.git("commit", "--quiet", "--allow-empty", "-m", "Diverged")
        result = self.push("test-app-token")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.remote_head(), self.release)

    def test_invalid_token_does_not_fall_back_to_checkout_credentials(self):
        result = self.push("invalid-app-token")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.remote_head(), self.initial)
        self.assertTrue(self.headers)
        self.assertTrue(all("checkout-token" not in str(h) for h in self.headers))


if __name__ == "__main__":
    unittest.main(verbosity=2)
