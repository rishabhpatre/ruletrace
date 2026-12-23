"""Single-user, loopback-only engineering demonstration dashboard."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import json
import secrets
from urllib.parse import urlsplit

from ruletrace import ask, refresh, load


def serve(root, patterns, out, model, embed_model, port):
    # Validate initial scan before opening the dashboard.
    root = root.resolve()
    out = out.resolve()
    if not root.is_dir():
        raise ValueError("Repository directory does not exist")
    snapshot, _ = refresh(root, patterns, out)
    token = secrets.token_urlsafe(32)
    html = (Path(__file__).with_name("dashboard.html")).read_text(encoding="utf-8")
    html = html.replace("__RULETRACE_TOKEN__", token)
    host = f"127.0.0.1:{port}"

    class Handler(BaseHTTPRequestHandler):
        def reply(self, body, status=200, content_type="application/json; charset=utf-8"):
            if not isinstance(body, str):
                body = json.dumps(body, ensure_ascii=False)
            payload = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(payload)

        def safe_host(self):
            return self.headers.get("Host") == host

        def state(self):
            snap = load(out / "rules.json")
            history = load(out / "history.json") if (out / "history.json").exists() else []
            return {"snapshot": snap, "history": history[-10:][::-1], "model": model, "embed_model": embed_model,
                    "docs": (out / "RULES.md").read_text(), "project": root.name}

        def do_GET(self):
            if not self.safe_host():
                return self.reply({"error": "Invalid host"}, 403)
            if self.path == "/":
                return self.reply(html, content_type="text/html; charset=utf-8")
            return self.reply({"error": "Not found"}, 404)

        def do_POST(self):
            if not self.safe_host() or self.headers.get("Origin") not in (None, "http://" + host) or self.headers.get("X-RuleTrace-Token") != token:
                return self.reply({"error": "Invalid request"}, 403)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 <= size <= 10000:
                    return self.reply({"error": "Request too large"}, 413)
                body = json.loads(self.rfile.read(size) or b"{}")
                route = urlsplit(self.path).path
                if route == "/api/state":
                    return self.reply(self.state())
                if route == "/api/refresh":
                    refresh(root, patterns, out)
                    return self.reply(self.state())
                if route == "/api/document":
                    if not model:
                        return self.reply({"error": "Start the server with --model to generate AI documentation."}, 400)
                    refresh(root, patterns, out, model)
                    return self.reply(self.state())
                if route == "/api/ask":
                    question = body.get("question", "").strip()
                    if not question or len(question) > 2000:
                        return self.reply({"error": "Enter a question of up to 2,000 characters."}, 400)
                    # Scan immediately before answering. Preserve AI docs if the source is unchanged.
                    from ruletrace import scan
                    current = scan(root, patterns)
                    previous = load(out / "rules.json")
                    if current["warnings"] or current["snapshot_id"] != previous["snapshot_id"] or current["revision"] != previous["revision"]:
                        current, _ = refresh(root, patterns, out)
                    result = ask(current, question, model, embed_model, cache_path=out / "embeddings.json")
                    return self.reply({"result": result, "state": self.state()})
                return self.reply({"error": "Not found"}, 404)
            except (ValueError, OSError, RuntimeError, KeyError, AttributeError) as e:
                return self.reply({"error": str(e)}, 400)

        def log_message(self, format, *args):
            # No prompt content or source logged.
            pass

    print(f"RuleTrace is running at http://{host}", flush=True)
    print("Single-user local engineering demo. Raw source evidence is visible. Do not expose this port.", flush=True)
    try:
        with HTTPServer(("127.0.0.1", port), Handler) as server:
            server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped RuleTrace.")
