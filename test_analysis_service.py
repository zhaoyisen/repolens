"""Service contract tests. External HTTP is replaced with recorded-shaped responses."""
import json
import os
import socket
import unittest
from test_environment import LocalTestCase
from unittest.mock import patch
from urllib.parse import urlsplit

import requests

try:
    import analysis_service as svc
except ModuleNotFoundError:
    svc = None


SHA = "a" * 40
TREE = "b" * 40
OLD = "c" * 40


class Response(requests.Response):
    def __init__(self, data, status=200):
        super().__init__()
        self.status_code = status
        self._content = data.encode() if isinstance(data, str) else json.dumps(data).encode()
        self._content_consumed = True
        self.headers["Content-Type"] = "text/plain" if isinstance(data, str) else "application/json"


class AnalysisTests(LocalTestCase):
    def setUp(self):
        self.assertIsNotNone(svc, "Repository analysis service must exist")
        self.requests = []
        self.documents = {
            "README.md": "# Atlas\nA map viewer. [Guide](https://acme.github.io/atlas/guide)\n[Ignore](http://localhost/internal)",
            "skills/draw/SKILL.md": "---\nname: draw\ndescription: Draw a contour from coordinates.\n---",
            "examples/city.py": "draw_contour(city)",
            ".codex/INSTALL.md": "Install with the official marketplace.",
            "docs/uninstall.md": "Remove the plugin from Settings.",
        }
        self.model = {"provider": "OpenAI", "endpoint": "https://api.openai.com/v1", "model": "atlas", "key": "test-only"}
        self.summary = "项目用于绘制地图。[1]"

    def handle(self, method, url, **kwargs):
        self.requests.append((url, kwargs))
        self.assertFalse(kwargs["allow_redirects"])
        path = urlsplit(url).path
        if url.startswith("https://api.github.com/repos/acme/atlas"):
            if path.endswith("/atlas"):
                return Response({"full_name": "acme/atlas", "default_branch": "trunk", "description": "Map tool",
                                 "language": "Python", "stargazers_count": 12, "private": False})
            if path.endswith("/commits/trunk"):
                return Response({"sha": SHA, "commit": {"tree": {"sha": TREE}}})
            if "/git/trees/" in path:
                return Response({"truncated": False, "tree": [
                    {"type": "blob", "mode": "100644", "size": len(content), "path": p}
                    for p, content in self.documents.items()]})
            if path.endswith("/compare/" + OLD + "..." + SHA):
                return Response({"status": "ahead", "ahead_by": 1, "behind_by": 0,
                                 "commits": [{"commit": {"message": "Support contours"}}],
                                 "files": [{"filename": "skills/draw/SKILL.md", "status": "added"}]})
        if url.startswith("https://raw.githubusercontent.com/acme/atlas/" + SHA + "/"):
            return Response(self.documents[path.split("/" + SHA + "/")[1]])
        if url == "https://acme.github.io/atlas/guide":
            return Response("<p>Guide: use the color selector to change the map.</p>")
        if path.endswith("/chat/completions"):
            return Response({"choices": [{"message": {"content": self.summary}}]})
        if path.endswith("/messages"):
            return Response({"content": [{"type": "text", "text": self.summary}]})
        if path.endswith(":generateContent"):
            return Response({"candidates": [{"content": {"parts": [{"text": self.summary}]}}]})
        self.fail("Unexpected outbound URL " + url)

    def test_generates_from_pinned_real_files_and_compare_with_sources(self):
        with patch("analysis_service.requests.request", self.handle):
            run = svc.generate("acme/atlas", self.model, {"slug": "acme/atlas", "version": OLD})
        self.assertEqual(SHA, run["version"])
        self.assertIn(self.summary, run["body"])
        urls = {s["url"] for s in run["sources"]}
        self.assertIn("https://github.com/acme/atlas/compare/" + OLD + "..." + SHA, urls)
        for path in self.documents:
            self.assertIn("https://github.com/acme/atlas/blob/" + SHA + "/" + path, urls)
        self.assertIn("https://acme.github.io/atlas/guide", urls)
        prompt = json.dumps(self.requests[-1][1]["json"], ensure_ascii=False)
        for content in ("draw_contour(city)", "Draw a contour", "marketplace", "Remove the plugin", "color selector", "Support contours"):
            self.assertIn(content, prompt)

    def test_info_resolves_head_from_actual_default_branch(self):
        with patch("analysis_service.requests.request", self.handle):
            info = svc.repo_info("acme/atlas")
        self.assertEqual((SHA, "Python", 12), (info["version"], info["language"], info["stars"]))

    def test_github_transport_error_identifies_host_and_reason_without_credentials(self):
        for exc, hint in [
            (requests.ConnectTimeout("secret"), "连接超时"),
            (requests.ReadTimeout("secret"), "读取超时"),
            (requests.ConnectionError(socket.gaierror("secret")), "DNS"),
            (requests.exceptions.ProxyError("secret"), "代理"),
            (requests.exceptions.SSLError("secret"), "TLS"),
            (requests.ConnectionError("secret"), "连接失败"),
        ]:
            with self.subTest(reason=hint), patch("analysis_service.requests.request", side_effect=exc):
                with self.assertRaises(svc.AnalysisError) as caught:
                    svc.repo_info("acme/atlas")
                self.assertIn("api.github.com", str(caught.exception))
                self.assertIn(hint, str(caught.exception))
                self.assertNotIn("secret", str(caught.exception))

    def test_visibility_uses_anonymous_api_when_website_connection_fails(self):
        with patch.dict(os.environ, REPOLENS_GITHUB_TOKEN="test-secret"), patch("shared_cache.client"), patch(
                "shared_cache.check_public"), patch("shared_cache.throttle") as throttle, patch(
                "analysis_service.requests.request", side_effect=[requests.ConnectTimeout(),
                Response({"private": False, "full_name": "Acme/Atlas", "visibility": "public"})]) as http:
            svc._verify_public_access("acme/atlas")
        self.assertEqual([call.args for call in http.call_args_list], [
            ("HEAD", "https://github.com/acme/atlas"), ("GET", "https://api.github.com/repos/acme/atlas")])
        for call in http.call_args_list:
            self.assertNotIn("Authorization", call.kwargs["headers"])
            self.assertFalse(call.kwargs["allow_redirects"])
        throttle.assert_not_called()

    def test_visibility_rejects_unconfirmed_fallback_and_does_not_retry_website_denial(self):
        for answers in [
            [Response("gone", 404)], [Response("forbidden", 403)], [Response("moved", 301)],
            [requests.ConnectTimeout(), Response({"private": True, "full_name": "acme/atlas"})],
            [requests.ConnectTimeout(), Response({"private": False, "full_name": "other/repo"})],
            [requests.ConnectTimeout(), Response({"private": False, "full_name": "acme/atlas", "visibility": "internal"})],
            [requests.ConnectTimeout(), Response("invalid JSON")],
            [requests.ConnectTimeout(), Response("limited", 429)], [requests.ConnectTimeout(), requests.ReadTimeout()],
        ]:
            with self.subTest(answers=answers), patch.dict(os.environ, REPOLENS_GITHUB_TOKEN="test-secret"), patch(
                    "shared_cache.client"), patch("shared_cache.check_public"), patch("shared_cache.hide"), patch(
                    "shared_cache.throttle") as throttle, patch("analysis_service.requests.request", side_effect=answers) as http:
                with self.assertRaises(svc.AnalysisError):
                    svc._verify_public_access("acme/atlas")
                self.assertEqual(len(answers), http.call_count)
                throttle.assert_not_called()

    def test_provider_protocols_authenticate_and_reject_unsafe_endpoints(self):
        cases = [
            ("OpenAI", "https://api.openai.com/v1", "/v1/chat/completions", "Authorization"),
            ("Claude", "https://api.anthropic.com", "/v1/messages", "x-api-key"),
            ("Gemini", "https://generativelanguage.googleapis.com", "/v1beta/models/atlas:generateContent", "x-goog-api-key"),
            ("DeepSeek", "https://api.deepseek.com", "/chat/completions", "Authorization"),
            ("自定义", "http://127.0.0.1:8989/v1", "/v1/chat/completions", "Authorization"),
        ]
        with patch.dict(os.environ, {"REPOLENS_MODEL_ENDPOINTS": "http://127.0.0.1:8989/v1"}), patch("analysis_service.requests.request", self.handle):
            for provider, endpoint, suffix, header in cases:
                svc.test_model(dict(self.model, provider=provider, endpoint=endpoint))
                url, kwargs = self.requests[-1]
                self.assertTrue(url.endswith(suffix), url)
                self.assertIn(self.model["key"], kwargs["headers"][header])
            for endpoint in ("http://127.0.0.1:8990/v1", "http://evil.invalid", "https://api.openai.com@evil.invalid/v1"):
                count = len(self.requests)
                with self.assertRaises(svc.AnalysisError):
                    svc.test_model(dict(self.model, endpoint=endpoint))
                self.assertEqual(count, len(self.requests))

    def test_redirect_error_omits_secret_and_upstream_response(self):
        with patch("analysis_service.requests.request", return_value=Response("private text test-only", 307)):
            with self.assertRaises(svc.AnalysisError) as caught:
                svc.test_model(self.model)
        self.assertNotIn("test-only", str(caught.exception))

    def test_github_token_never_grants_access_to_private_repo(self):
        with patch.dict(os.environ, {"REPOLENS_GITHUB_TOKEN": "not-for-model"}), patch(
                "analysis_service.requests.request", return_value=Response({"private": True})) as http:
            with self.assertRaises(svc.AnalysisError):
                svc.generate("acme/atlas", self.model)
        self.assertEqual(1, http.call_count)

    def test_invalid_slug_never_fetches(self):
        with patch("analysis_service.requests.request") as http:
            for slug in ("acme/..", "x/%2f", "../host", "a/b/c", "example.com"):
                with self.assertRaises(svc.AnalysisError):
                    svc.repo_info(slug)
        http.assert_not_called()

    def test_large_tree_falls_back_to_pinned_readme_and_reports_gap(self):
        def oversize(method, url, **kwargs):
            if "/git/trees/" in url:
                return Response("x" * 10_000_001)
            if "/readme?ref=" + SHA in url:
                return Response({"type": "file", "path": "README.md", "size": 160})
            return self.handle(method, url, **kwargs)

        with patch("analysis_service.requests.request", oversize):
            run = svc.generate("acme/atlas", self.model)
        self.assertTrue(any(s["label"] == "README.md" for s in run["sources"]))
        self.assertIn("目录树", run["body"])

    def test_model_omits_invented_destructive_command_but_keeps_valid_report(self):
        with patch("analysis_service.requests.request", self.handle):
            self.summary = "项目用于绘图。[1]\n卸载：执行 rm -rf /invented/plugin [1]"
            run = svc.generate("acme/atlas", self.model)
            self.assertIn("项目用于绘图", run["body"])
            self.assertNotIn("/invented", run["body"])
            self.documents["docs/uninstall.md"] += "\n`rm -r ~/.example/plugin`"
            self.summary = "项目用于绘图。[1]\n卸载：执行 `rm -r ~/.example/plugin`。"
            run = svc.generate("acme/atlas", self.model)
            self.assertIn("rm -r ~/.example/plugin", run["body"])

    def test_invalid_reference_rejected(self):
        self.summary = "详情参见 [9999]。"
        with patch("analysis_service.requests.request", self.handle), self.assertRaises(svc.AnalysisError):
            svc.generate("acme/atlas", self.model)

    def test_all_discovered_skill_paths_include_read_status(self):
        for i in range(29):
            self.documents[f"skills/z{i:02d}/SKILL.md"] = f"Skill {i}"
        with patch("analysis_service.requests.request", self.handle):
            run = svc.generate("acme/atlas", self.model)
        self.assertIn("未读取", run["body"])
        for path in self.documents:
            if path.endswith("SKILL.md"):
                self.assertIn(path, run["body"])

    def test_extra_official_doc_hosts_must_match_exactly(self):
        import socket
        page = "https://docs.acme.org/setup"
        self.documents["README.md"] = f"[manual]({page}) [other](https://acme.org/private)"
        with patch.dict(os.environ, {"REPOLENS_DOC_HOSTS": "docs.acme.org"}), patch(
                "analysis_service.requests.request", self.handle), patch(
                "urllib3.HTTPSConnectionPool") as pool, patch(
                "socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]):
            response = pool.return_value.__enter__.return_value.urlopen.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b"<p>Linked manual</p>"
            run = svc.generate("acme/atlas", self.model)
            self.assertEqual("93.184.216.34", pool.call_args.args[0])
            self.assertEqual("docs.acme.org", pool.call_args.kwargs["assert_hostname"])
        self.assertIn(page, [s["url"] for s in run["sources"]])

    def test_token_limit_cannot_save_a_silently_cut_off_report(self):
        def clipped(method, url, **kwargs):
            if url.endswith("/chat/completions"):
                return Response({"choices": [{"finish_reason": "length", "message": {"content": "项目分析 [1]"}}]})
            return self.handle(method, url, **kwargs)

        with patch("analysis_service.requests.request", clipped):
            with self.assertRaises(svc.AnalysisError):
                svc.generate("acme/atlas", self.model)

    def test_deepseek_distinguishes_empty_truncated_and_incompatible_responses(self):
        model = dict(self.model, provider="DeepSeek", endpoint="https://api.deepseek.com", model="deepseek-flash")
        reasoning = {"content": "", "reasoning_content": "test-only-private-reasoning"}
        cases = [
            ({"choices": [{"finish_reason": "length", "message": reasoning}]}, "length"),
            ({"choices": [{"finish_reason": "content_filter"}]}, "content_filter"),
            ({"choices": [{"finish_reason": "stop", "message": reasoning}]}, "推理内容"),
            ({"choices": [{"finish_reason": "stop", "message": {"content": " "}}]}, "正文为空"),
            ({"choices": [{"message": {"content": {"text": "test-only-private-body"}}}]}, "正文格式"),
            ({"output": []}, "choices[0].message"),
            ({"error": {"message": "test-only-private-error"}}, "含 error"),
        ]
        for payload, hint in cases:
            with self.subTest(hint=hint), patch("analysis_service.requests.request", return_value=Response(payload)) as http:
                with self.assertRaises(svc.AnalysisError) as caught:
                    svc._model_text(model, "system", "prompt")
                self.assertIn(hint, str(caught.exception))
                self.assertNotIn("test-only", str(caught.exception))
                http.assert_called_once()

    def test_readme_relative_platform_guides_are_read_at_same_commit(self):
        self.documents["README.md"] += "\n" + "A" * 12000 + "\n[Codex](./docs/codex.md#install)"
        self.documents["docs/codex.md"] = "# Codex\nThe Codex setup guide."
        with patch("analysis_service.requests.request", self.handle):
            run = svc.generate("acme/atlas", self.model)
        self.assertIn("https://github.com/acme/atlas/blob/" + SHA + "/docs/codex.md", [s["url"] for s in run["sources"]])

    def test_public_catalog_pins_each_skill_and_marks_partial_trees(self):
        def catalog(method, url, **kwargs):
            if "/git/trees/" in url:
                return Response({"truncated": True, "tree": [
                    {"path": "skills/地图 #1/SKILL.md", "type": "blob", "mode": "100644"},
                    {"path": "SKILL.md", "type": "blob", "mode": "100644"},
                    {"path": "skills/link/SKILL.md", "type": "blob", "mode": "120000"}]})
            return self.handle(method, url, **kwargs)
        self.assertTrue(hasattr(svc, "public_skill_catalog"), "public catalogue must be implemented")
        with patch("analysis_service.requests.request", catalog):
            result = svc.public_skill_catalog("acme/atlas")
        self.assertEqual(SHA, result["version"])
        self.assertTrue(result["truncated"])
        self.assertEqual(["atlas", "地图 #1"], [s["name"] for s in result["skills"]])
        self.assertEqual("https://github.com/acme/atlas/blob/" + SHA + "/skills/%E5%9C%B0%E5%9B%BE%20%231/SKILL.md",
                         result["skills"][1]["url"])

    def test_allowlisted_loopback_gateway_bypasses_ambient_proxy(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        class Gateway(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                valid = self.path == "/v1/chat/completions" and body["model"] == "atlas"
                payload = b'{"choices":[{"message":{"content":"OK"}}]}'
                self.send_response(200 if valid else 400)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        with ThreadingHTTPServer(("127.0.0.1", 0), Gateway) as server:
            endpoint = "http://127.0.0.1:%d/v1" % server.server_port
            values = {"REPOLENS_MODEL_ENDPOINTS": endpoint, "HTTP_PROXY": "http://127.0.0.1:1",
                      "NO_PROXY": "", "ALL_PROXY": "http://127.0.0.1:1"}
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with patch.dict(os.environ, values):
                    svc.test_model(dict(self.model, provider="自定义", endpoint=endpoint))
            finally:
                server.shutdown()

    def test_public_custom_model_uses_checked_ip_with_original_tls_hostname(self):
        import socket
        endpoint = "https://ai.example.org:8443/compatible/v1"
        with patch.dict(os.environ, {"REPOLENS_MODEL_ENDPOINTS": ""}), patch(
                "urllib3.HTTPSConnectionPool") as pool, patch(
                "socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 8443))]):
            request = pool.return_value.__enter__.return_value.urlopen
            response = request.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b'{"choices":[{"message":{"content":"OK"}}]}'
            svc.test_model(dict(self.model, provider="自定义", endpoint=endpoint))
            self.assertEqual("93.184.216.34", pool.call_args.args[0])
            self.assertEqual(8443, pool.call_args.kwargs["port"])
            self.assertEqual("ai.example.org", pool.call_args.kwargs["server_hostname"])
            self.assertEqual(("POST", "/compatible/v1/chat/completions"), request.call_args.args)
            self.assertEqual("ai.example.org:8443", request.call_args.kwargs["headers"]["Host"])
            self.assertFalse(request.call_args.kwargs["redirect"])
            self.assertEqual("Bearer test-only", request.call_args.kwargs["headers"]["Authorization"])
            self.assertEqual("atlas", json.loads(request.call_args.kwargs["body"])["model"])

    def test_custom_model_refuses_mixed_public_and_private_dns(self):
        import socket
        with patch.dict(os.environ, {"REPOLENS_MODEL_ENDPOINTS": ""}), patch("urllib3.HTTPSConnectionPool") as pool, patch(
                "socket.getaddrinfo", return_value=[
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))]):
            with self.assertRaises(svc.AnalysisError):
                svc.test_model(dict(self.model, provider="自定义", endpoint="https://mixed.example.org/v1"))
            pool.assert_not_called()
