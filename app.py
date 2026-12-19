import os
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit

import redis

r = redis.Redis(
    host=os.environ.get("REDIS_HOST", "redis"),
    port=int(os.environ.get("REDIS_PORT", "6379")),
    socket_timeout=5,
    socket_connect_timeout=5,
)

# Which deployment color this container belongs to (blue/green).
APP_VERSION = os.environ.get("APP_VERSION", "unknown")
APP_RELEASE = os.environ.get("APP_RELEASE", "dev")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if urlsplit(self.path).path != "/":
            self.send_error(404)
            return
        try:
            count = r.incr("counter")
        except redis.RedisError:
            self.send_error(503, "Redis unavailable")
            return
        body = (
            f"<h1>This is V{escape(APP_RELEASE)}</h1>\n"
            f"<p>Counter: {count} (version: {escape(APP_VERSION)}, release: {escape(APP_RELEASE)})</p>\n"
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
