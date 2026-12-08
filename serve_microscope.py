import argparse
from http.server import ThreadingHTTPServer
from pathlib import Path

from viewer.http_service import initialize_database, make_handler


def main():
    parser = argparse.ArgumentParser(description="Start the microscope HTTP service")
    parser.add_argument("--host", choices=("127.0.0.1",), default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", type=Path, default=Path("microscope.sqlite3"))
    args = parser.parse_args()
    initialize_database(args.db)
    handler = make_handler(args.db)

    class ReadyHandler(handler):
        def do_GET(self):
            if self.path == "/health":
                self._json(200, {"status": "ready"})
                return
            super().do_GET()

    with ThreadingHTTPServer((args.host, args.port), ReadyHandler) as server:
        print(f"http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
