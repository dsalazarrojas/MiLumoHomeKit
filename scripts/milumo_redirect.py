#!/usr/bin/env python3
"""Redirect the hostname-only MiLumo URL to the local UI port."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class RedirectHandler(BaseHTTPRequestHandler):
    server_version = "MiLumoRedirect/1.0"

    def _redirect(self):
        location = f"http://{self.server.target_host}:{self.server.target_port}{self.path or '/'}"
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    do_GET = _redirect
    do_HEAD = _redirect

    def log_message(self, _format, *_args):
        return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen-host", default="0.0.0.0")
    parser.add_argument("--listen-port", type=int, default=80)
    parser.add_argument("--target-host", default="raspberrypi.local")
    parser.add_argument("--target-port", type=int, default=8081)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.listen_host, args.listen_port), RedirectHandler)
    server.target_host = args.target_host
    server.target_port = args.target_port
    server.serve_forever()


if __name__ == "__main__":
    main()
