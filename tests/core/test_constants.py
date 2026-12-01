"""Tests for constants module."""

from axc_agent_engine.extensions.constants import (
	COMPRESS_MARKER_MICRO,
	COMPRESS_MARKER_SNIP,
	PLUGIN_CONTEXT_TAG,
	STREAM_MAX_CHUNKS,
)


class TestConstants:
	def test_plugin_context_tag(self):
		assert PLUGIN_CONTEXT_TAG == "[插件上下文]"

	def test_compress_markers(self):
		assert "已压缩" in COMPRESS_MARKER_SNIP
		assert "已压缩" in COMPRESS_MARKER_MICRO

	def test_stream_max_chunks(self):
		assert STREAM_MAX_CHUNKS == 20_000
