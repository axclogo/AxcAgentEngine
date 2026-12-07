"""HTML cleanup and conversion for webfetch. webfetch 的 HTML 清理与转换。"""

import re

_REMOVED_TAGS = ("script", "style", "noscript", "iframe", "object", "embed", "meta", "link", "template", "head")
MAX_HTML_DEPTH = 10_000


def _soup(html: str):
	"""Build a cleaned BeautifulSoup tree with optional dependencies loaded lazily. 延迟加载可选依赖并构造清理后的 HTML 树。"""
	try:
		from bs4 import BeautifulSoup
	except ImportError as exc:
		raise RuntimeError("Install axc-agent-engine[webfetch] to use HTML conversion") from exc
	soup = BeautifulSoup(html, "html.parser")
	for tag in soup(list(_REMOVED_TAGS)):
		tag.decompose()
	for tag in soup.find_all(True):
		if tag.attrs is None:
			continue
		if "hidden" in tag.attrs or str(tag.get("aria-hidden", "")).lower() == "true":
			tag.decompose()
	_replace_complex_tables(soup)
	_emphasize_definition_terms(soup)
	_check_depth(soup)
	return soup


def _emphasize_definition_terms(soup) -> None:
	"""Keep definition-list terms visually distinct in Markdown. 让 Markdown 中的定义列表术语保持醒目。"""
	for term in soup.find_all("dt"):
		if term.find("strong") is not None:
			continue
		wrapper = soup.new_tag("strong")
		for child in list(term.contents):
			wrapper.append(child.extract())
		term.append(wrapper)


def _replace_complex_tables(soup) -> None:
	"""Fallback to plain rows for tables that cannot be represented safely. 将无法安全表示的表格降级为纯文本行。"""
	for table in soup.find_all("table"):
		complex_cell = table.find(
			lambda tag: tag.name in {"td", "th"} and ("rowspan" in tag.attrs or "colspan" in tag.attrs)
		)
		if complex_cell is None:
			continue
		rows = []
		if caption := table.find("caption"):
			rows.append(caption.get_text(" ", strip=True))
		for row in table.find_all("tr"):
			cells = row.find_all(["td", "th"], recursive=False)
			if cells:
				rows.append(" | ".join(cell.get_text(" ", strip=True) for cell in cells))
		table.replace_with("\n".join(rows))


def _check_depth(soup) -> None:
	"""Reject HTML nesting beyond the parser limit. 拒绝超过解析器深度限制的 HTML 嵌套。"""
	stack = [(soup, 0)]
	while stack:
		node, depth = stack.pop()
		if depth > MAX_HTML_DEPTH:
			raise ValueError(f"HTML nesting exceeds {MAX_HTML_DEPTH} levels")
		stack.extend((child, depth + 1) for child in node.children if getattr(child, "name", None) is not None)


def html_to_text(html: str) -> str:
	"""Extract visible text from HTML. 提取 HTML 中的可见文本。"""
	text = re.sub(r"\s+", " ", _soup(html).get_text(" ")).strip()
	return re.sub(r"\s+([.,;:!?])", r"\1", text)


def html_to_markdown(html: str) -> str:
	"""Convert cleaned HTML to Markdown. 将清理后的 HTML 转换为 Markdown。"""
	try:
		from markdownify import markdownify
	except ImportError as exc:
		raise RuntimeError("Install axc-agent-engine[webfetch] to use Markdown conversion") from exc
	markdown = markdownify(
		str(_soup(html)),
		heading_style="ATX",
		bullets="-",
		autolinks=True,
		code_language_callback=_code_language,
	)
	return _normalize_markdown(markdown)


def _normalize_markdown(markdown: str) -> str:
	"""Normalize table headers, link text, and trailing whitespace. 规范表头、链接文本和行尾空白。"""
	lines = _drop_empty_table_header(markdown.splitlines())
	lines = _escape_link_text(lines)
	text = "\n".join(lines)
	return re.sub(r"\n{3,}", "\n\n", text).strip()


def _drop_empty_table_header(lines: list[str]) -> list[str]:
	"""Remove a synthetic empty header row before a real table row. 删除真实表头行之前的合成空表头。"""
	index = 0
	while index < len(lines) - 2:
		if not re.fullmatch(r"\|(?:\s*\|)+", lines[index]):
			index += 1
			continue
		if not re.fullmatch(r"\|(?:\s*:?-+:?\s*\|)+", lines[index + 1]):
			index += 1
			continue
		if lines[index + 2].strip(" |"):
			separator = lines[index + 1]
			del lines[index : index + 2]
			lines.insert(index + 1, separator)
			continue
		index += 1
	return lines


def _escape_link_text(lines: list[str]) -> list[str]:
	"""Escape Markdown-sensitive characters in link labels. 转义链接文本中的 Markdown 敏感字符。"""

	def escape(match: re.Match) -> str:
		label = match.group(1)
		label = re.sub(r"(?<!\\)([<>|#])", r"\\\1", label)
		return f"[{label}]({match.group(2)})"

	return [re.sub(r"\[([^\]\n]+)\]\(([^)\n]+)\)", escape, line) for line in lines]


def _code_language(tag) -> str:
	"""Read a fenced code language from common CSS classes. 从常见 CSS class 读取代码块语言。"""
	for node in (tag, tag.find("code")):
		if node is None:
			continue
		for name in node.get("class", []):
			if name.startswith("language-"):
				return name.removeprefix("language-")
			if name.startswith("lang-"):
				return name.removeprefix("lang-")
	return ""
