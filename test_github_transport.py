import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError

import requests

import analysis_service as service
import github_transport
import ranks
import test_analysis_service as fixtures
from test_environment import LocalTestCase


class GithubTransportTests(LocalTestCase):
    def test_repo_generation_routes_github_reads_and_preserves_origin_auth(self):
        fixture = fixtures.AnalysisTests()
        fixture.setUp()
        proxy = "https://proxy.example:8443"
        with patch.dict(os.environ, REPOLENS_GITHUB_TOKEN="api-only", REPOLENS_GITHUB_PROXY=proxy), patch(
                "analysis_service.requests.request", fixture.handle):
            service.generate("acme/atlas", fixture.model)
        for url, options in fixture.requests:
            if url.startswith("https://api.github.com/"):
                self.assertEqual({"https": proxy}, options["proxies"])
                self.assertEqual("Bearer api-only", options["headers"]["Authorization"])
            elif url.startswith("https://raw.githubusercontent.com/"):
                self.assertEqual({"https": proxy}, options["proxies"])
                self.assertNotIn("Authorization", options.get("headers", {}))
            else:
                self.assertIsNone(options.get("proxies"))
        with patch.dict(os.environ, REPOLENS_GITHUB_TOKEN="api-only", REPOLENS_GITHUB_PROXY=proxy), patch(
                "shared_cache.client", return_value=True), patch("shared_cache.check_public"), patch(
                "analysis_service.requests.request", return_value=fixtures.Response("")) as http:
            service._verify_public_access("acme/atlas")
            self.assertEqual("HEAD", http.call_args.args[0])
            self.assertEqual({"https": proxy}, http.call_args.kwargs["proxies"])
            self.assertNotIn("Authorization", http.call_args.kwargs["headers"])
            service._doc_page("https://docs.github.com/en/example")
            self.assertEqual({"https": proxy}, http.call_args.kwargs["proxies"])
            service._request("POST", "https://github.com/model", "model", 100)
            self.assertNotIn("proxies", http.call_args.kwargs)

    def test_proxy_is_opt_in_exact_host_and_rejects_malformed_config_without_secrets(self):
        self.assertEqual({}, github_transport.proxy_options(ranks.TRENDING))
        with patch.dict(os.environ, REPOLENS_GITHUB_PROXY="socks5://password@proxy.invalid:999"):
            for url in ("https://api.github.com.evil.example/", "https://api.github.com@evil.example/",
                        "http://api.github.com/", "https://owner.github.io/docs"):
                self.assertEqual({}, github_transport.proxy_options(url))
            with self.assertRaises(requests.exceptions.InvalidProxyURL) as caught:
                github_transport.proxy_options(ranks.TRENDING)
            self.assertNotIn("password", str(caught.exception))
        with patch("ranks.urlopen") as legacy:
            legacy.return_value.__enter__.return_value.read.return_value = b"weekly"
            self.assertEqual("weekly", ranks._read(ranks.TRENDING))
            legacy.assert_called_once()

    def test_ranking_redirect_drops_token_and_preserves_http_errors_and_cooldown(self):
        url = ranks.API + "/repos/old/name"
        redirect = fixtures.Response("", 301)
        redirect.headers["Location"] = "/repositories/123"
        limited = fixtures.Response("", 429)
        limited.headers["Retry-After"] = "15"
        with patch.dict(os.environ, REPOLENS_GITHUB_TOKEN="api-only", REPOLENS_GITHUB_PROXY="http://proxy:3128"), patch(
                "ranks.requests.get", side_effect=[redirect, limited]) as http, patch("shared_cache.throttle") as throttle:
            with self.assertRaises(HTTPError) as caught:
                ranks._read(url)
            self.assertEqual(429, caught.exception.code)
            throttle.assert_called_once_with(429, limited.headers)
            first, second = http.call_args_list
            self.assertEqual("Bearer api-only", first.kwargs["headers"]["Authorization"])
            self.assertEqual(ranks.API + "/repositories/123", second.args[0])
            self.assertNotIn("Authorization", second.kwargs["headers"])
            self.assertEqual({"https": "http://proxy:3128"}, second.kwargs["proxies"])
        redirect.headers["Location"] = "https://outside.example/"
        with patch.dict(os.environ, REPOLENS_GITHUB_PROXY="http://proxy:3128"), patch(
                "ranks.requests.get", return_value=redirect) as http:
            with self.assertRaises(HTTPError) as caught:
                ranks._read(url)
            self.assertEqual(301, caught.exception.code)
            http.assert_called_once()

    def test_real_proxy_gets_connect_without_github_token(self):
        connects = []

        class Proxy(BaseHTTPRequestHandler):
            def do_CONNECT(self):
                connects.append((self.path, self.headers.get("Authorization"),
                                 self.headers.get("Proxy-Authorization")))
                self.send_error(502)

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Proxy) as proxy:
            thread = threading.Thread(target=proxy.serve_forever, daemon=True)
            thread.start()
            try:
                address = f"http://proxy-user:proxy-pass@127.0.0.1:{proxy.server_port}"
                with patch.dict(os.environ, REPOLENS_GITHUB_PROXY=address, REPOLENS_GITHUB_TOKEN="private-token",
                                NO_PROXY="*"):
                    with self.assertRaises(service.AnalysisError) as analysis_error:
                        service.repo_info("acme/atlas")
                    with self.assertRaises(OSError) as ranking_error:
                        ranks._read(ranks.TRENDING)
                    for error in (analysis_error, ranking_error):
                        self.assertNotIn("proxy-pass", str(error.exception))
                        self.assertNotIn("private-token", str(error.exception))
            finally:
                proxy.shutdown()
                thread.join()
        self.assertEqual(["api.github.com:443", "github.com:443"], [row[0] for row in connects])
        self.assertTrue(all(auth is None and proxy_auth.startswith("Basic ") for _, auth, proxy_auth in connects))
