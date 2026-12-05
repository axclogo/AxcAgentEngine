"""Isolated contexts on a host-owned Playwright browser. 在宿主持有的 Playwright 浏览器上创建隔离上下文。"""

import asyncio
import hashlib
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .contracts import Capture, Observation


class BrowserSession:
	def __init__(self, identifier, context, page, folder):
		self.id, self.context, self.page, self.folder = identifier, context, page, folder
		self.errors: deque[str] = deque(maxlen=500)
		self.console: deque[str] = deque(maxlen=500)
		self.lock = asyncio.Lock()
		page.on("pageerror", lambda error: self.errors.append(str(error)))
		page.on("console", self._console)
		page.on("requestfailed", lambda request: self.errors.append(f"{request.url}: {request.failure}"))
		page.on("response", self._response)
		page.on("dialog", lambda dialog: dialog.dismiss())

	def _console(self, message):
		self.console.append(f"{message.type}: {message.text}")
		if message.type == "error":
			self.errors.append(message.text)

	def _response(self, response):
		if response.status >= 400:
			self.errors.append(f"HTTP {response.status}: {response.url}")

	async def inspect(self, state=False):
		value = await self.bridge("snapshot", None) if state else None
		return Observation(
			session_id=self.id,
			url=self.page.url,
			title=await self.page.title(),
			text=(await self.page.locator("body").inner_text())[:20000],
			state=value,
			errors=tuple(self.errors),
			console=tuple(self.console),
		)

	async def bridge(self, method, value):
		return await self.page.evaluate(
			"""async ([method, value]) => {
			const bridge = globalThis.__axcPlaytest;
			if (!bridge || typeof bridge[method] !== 'function') throw new Error('Missing playtest bridge: '+method);
			return await bridge[method](value);
		}""",
			[method, value],
		)

	def locator(self, action):
		if sum(bool(value) for value in (action.selector, action.role, action.test_id)) > 1:
			raise ValueError("Choose exactly one semantic locator")
		if action.selector:
			return self.page.locator(action.selector)
		if action.test_id:
			return self.page.get_by_test_id(action.test_id)
		if action.role:
			return self.page.get_by_role(action.role, name=action.name, exact=True)
		if action.name:
			return self.page.get_by_text(action.name, exact=True)
		return None

	async def act(self, action):
		page = self.page
		if action.kind in {"click", "tap", "fill"}:
			await self._target_action(action)
		elif action.kind == "key":
			await page.keyboard.down(action.text)
			try:
				await asyncio.sleep(action.duration_ms / 1000)
			finally:
				await page.keyboard.up(action.text)
		elif action.kind == "wait":
			await asyncio.sleep(action.duration_ms / 1000)
		elif action.kind == "resize":
			await page.set_viewport_size({"width": action.width, "height": action.height})
		elif action.kind == "move":
			await page.mouse.move(action.x, action.y)
		elif action.kind == "scroll":
			await page.mouse.wheel(action.x, action.y)
		elif action.kind == "bridge":
			await self.bridge(action.method, action.value)
		return await self.inspect(state=action.kind == "bridge")

	async def _target_action(self, action):
		locator = self.locator(action)
		if action.kind == "fill":
			if locator is None:
				raise ValueError("fill requires a locator")
			await locator.fill(action.text)
		elif locator is not None:
			await (locator.click() if action.kind == "click" else locator.tap())
		elif action.kind == "click":
			await self.page.mouse.click(action.x, action.y)
		else:
			await self.page.touchscreen.tap(action.x, action.y)

	async def capture(self):
		path = self.folder / f"{uuid4().hex}.png"
		data = await self.page.screenshot(path=str(path))
		return Capture(path=str(path), sha256=hashlib.sha256(data).hexdigest(), session_id=self.id)

	async def close(self):
		video = self.page.video
		await self.context.close()
		return {"session_id": self.id, "closed": True, "video": str(await video.path()) if video else None}


class PlaywrightDriver:
	"""Browser ownership remains with the host; sessions own only contexts. 浏览器归宿主，会话仅拥有上下文。"""

	def __init__(self, browser, *, allowed_origins: tuple[str, ...]):
		if not allowed_origins:
			raise ValueError("Explicit preview origins are required")
		self.browser, self.origins = browser, frozenset(allowed_origins)

	async def open(self, spec, folder: Path):
		origin = urlsplit(spec.url)
		if f"{origin.scheme}://{origin.netloc}" not in self.origins:
			raise ValueError("Preview URL is outside the host's allowed origins")
		options = {
			"viewport": {"width": spec.width, "height": spec.height},
			"has_touch": True,
			"accept_downloads": False,
		}
		if spec.record_video:
			options["record_video_dir"] = str(folder)
		context = await self.browser.new_context(**options)
		ready = False
		try:
			page = await context.new_page()
			page.set_default_timeout(5000)
			session = BrowserSession(folder.name, context, page, folder)
			response = await page.goto(spec.url, wait_until="load", timeout=15000)
			if response is None or response.status >= 400:
				raise RuntimeError("Preview document did not load successfully")
			ready = True
			return session
		finally:
			if not ready:
				await context.close()
