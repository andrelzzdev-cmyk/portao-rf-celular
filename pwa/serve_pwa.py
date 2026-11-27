"""Local HTTP server to open and install the Portao RF PWA on a smartphone over Wi-Fi."""

from __future__ import annotations

import functools
import http.server
import socket
import webbrowser
from pathlib import Path


def get_lan_ip() -> str:
    """Best-effort detection of the local Wi-Fi/LAN IPv4 address."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def main(port: int = 8080) -> None:
    pwa_dir = Path(__file__).resolve().parent
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(pwa_dir))
    server = http.server.ThreadingHTTPServer(("0.0.0.0", port), handler)
    lan_ip = get_lan_ip()
    print(f"PWA Portao RF ativo!")
    print(f"  No PC:      http://localhost:{port}")
    print(f"  No Celular: http://{lan_ip}:{port}")
    print("Pressione Ctrl+C para encerrar.")
    webbrowser.open(f"http://localhost:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor encerrado.")


if __name__ == "__main__":
    main()
