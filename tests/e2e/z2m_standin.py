# SPDX-License-Identifier: Apache-2.0
"""TEST-ONLY stand-in for Zigbee2MQTT's frontend in tests/e2e/proxy.sh, which runs no radio.

It answers on port 8080 as `zigbee2mqtt`, where Pomerium's z2m route points: a plain GET gets a
page, and a WebSocket upgrade gets 101 Switching Protocols, one text frame (``FRAME``) and a
close. The proxy checks use it to show an upgrade crossing the operator's proxy and Pomerium.
"""

from __future__ import annotations

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FRAME = b"zigbee2mqtt stand-in"
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"  # RFC 6455, section 1.3


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        key = self.headers.get("Sec-WebSocket-Key")
        if self.headers.get("Upgrade", "").lower() != "websocket" or not key:
            body = b"zigbee2mqtt stand-in\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        accept = base64.b64encode(
            hashlib.sha1((key + GUID).encode(), usedforsecurity=False).digest()
        ).decode()
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        # An unmasked text frame, then a close frame with no status.
        self.wfile.write(bytes([0x81, len(FRAME)]) + FRAME + bytes([0x88, 0x00]))
        self.wfile.flush()
        self.close_connection = True


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), H).serve_forever()
