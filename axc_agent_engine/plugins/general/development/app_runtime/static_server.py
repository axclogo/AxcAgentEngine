"""Loopback-only static preview with WASM and ranges. 仅监听本机的静态预览，支持 WASM 与范围读取。"""

import argparse
import mimetypes
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit


class StaticServer(HTTPServer):
	source_root: Path


class StaticHandler(BaseHTTPRequestHandler):
	server: StaticServer

	def log_message(self, format, *args):
		print(format % args, flush=True)

	def do_HEAD(self):
		self._serve(False)

	def do_GET(self):
		self._serve(True)

	def _serve(self, body):
		root = self.server.source_root
		path = (root / unquote(urlsplit(self.path).path).lstrip("/")).resolve()
		if path.is_dir():
			path = (path / "index.html").resolve()
		if not path.is_relative_to(root) or not path.is_file():
			self.send_error(404)
			return
		size = path.stat().st_size
		start, end = 0, size - 1
		range_header = self.headers.get("Range")
		if range_header:
			match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
			if not match or not any(match.groups()) or not size:
				self.send_error(416)
				return
			first, last = match.groups()
			start = int(first) if first else max(0, size - int(last))
			end = min(size - 1, int(last)) if first and last else size - 1
			if start > end:
				self.send_error(416)
				return
		self.send_response(206 if range_header else 200)
		self.send_header("Content-Type", mimetypes.guess_type(path)[0] or "application/octet-stream")
		self.send_header("Content-Length", str(max(0, end - start + 1)))
		self.send_header("Accept-Ranges", "bytes")
		self.send_header("Cross-Origin-Opener-Policy", "same-origin")
		self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
		self.send_header("Cache-Control", "no-cache")
		if range_header:
			self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
		self.end_headers()
		if body:
			with path.open("rb") as stream:
				stream.seek(start)
				remaining = end - start + 1
				while remaining > 0:
					chunk = stream.read(min(65536, remaining))
					if not chunk:
						raise EOFError("Preview file changed while being served")
					self.wfile.write(chunk)
					remaining -= len(chunk)


def main():
	parser = argparse.ArgumentParser()
	parser.add_argument("directory")
	parser.add_argument("port", type=int)
	args = parser.parse_args()
	root = Path(args.directory).resolve(strict=True)
	if not root.is_dir():
		raise NotADirectoryError(root)
	with StaticServer(("127.0.0.1", args.port), StaticHandler) as server:
		server.source_root = root
		print(f"AXC_READY:{server.server_port}", flush=True)
		server.serve_forever(poll_interval=0.2)


if __name__ == "__main__":
	main()
