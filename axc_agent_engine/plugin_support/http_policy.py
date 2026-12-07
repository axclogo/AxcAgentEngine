"""Shared HTTP URL and SSRF policy. 共享 HTTP URL 与 SSRF 策略。"""

import asyncio
import ipaddress
import socket
from urllib.parse import urlparse

BLOCKED_HTTP_HOSTS = frozenset({"localhost", "metadata.google.internal"})


def is_blocked_ip(ip: str) -> bool:
	"""Return True for local, private, metadata, or otherwise unsafe IP ranges. 识别本机、私网、元数据服务等受限地址。"""
	try:
		addr = ipaddress.ip_address(ip)
	except ValueError:
		return True
	return not addr.is_global


def resolve_host_ips(hostname: str) -> list[str]:
	"""Resolve host to IP strings for SSRF checks. 将主机名解析为 IP 地址以检查 SSRF 风险。"""
	infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
	return sorted({str(info[4][0]) for info in infos})


class HttpUrlPolicy:
	async def validate_url(self, url: str) -> str | None:
		"""Return a validation error for an unsafe HTTP URL. 返回不安全 HTTP URL 的校验错误。"""
		try:
			parsed = urlparse(url)
			hostname = parsed.hostname
		except ValueError as exc:
			return f"Invalid URL: {exc}"
		if parsed.scheme not in {"http", "https"}:
			return "Only http and https URLs are allowed"
		if not hostname:
			return "URL hostname is required"
		hostname = hostname.rstrip(".").lower()
		if hostname in BLOCKED_HTTP_HOSTS or hostname.endswith(".local"):
			return f"Blocked unsafe host: {parsed.hostname}"
		try:
			ip_obj = ipaddress.ip_address(hostname)
			if is_blocked_ip(str(ip_obj)):
				return f"Blocked unsafe IP address: {hostname}"
			return None
		except ValueError:
			pass
		try:
			ips = await asyncio.to_thread(resolve_host_ips, hostname)
		except socket.gaierror:
			return f"Failed to resolve host: {parsed.hostname}"
		except OSError as e:
			return f"Failed to validate host: {e}"
		for resolved_ip in ips:
			if is_blocked_ip(resolved_ip):
				return f"Blocked unsafe resolved IP address: {resolved_ip}"
		return None
