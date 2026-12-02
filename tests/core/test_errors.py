"""Tests for error hierarchy."""

import pytest

from axc_agent_engine.extensions.errors import (
	AxcError,
	ConfigError,
	ErrorEnvelope,
	ExecutionCancelledError,
	ExecutionError,
	LLMTimeoutError,
	MaxRoundsError,
	PluginInitError,
	ProviderError,
	SchemaError,
)
from axc_agent_engine.host import LLMError, PluginError, PluginLoadError


class TestErrorHierarchy:
	def test_base_error(self):
		e = AxcError("base")
		assert isinstance(e, Exception)
		assert str(e) == "base"

	def test_config_errors(self):
		assert issubclass(ConfigError, AxcError)
		assert issubclass(SchemaError, ConfigError)

	def test_plugin_errors(self):
		assert issubclass(PluginError, AxcError)
		assert issubclass(PluginLoadError, PluginError)
		assert issubclass(PluginInitError, PluginError)

	def test_llm_errors(self):
		assert issubclass(LLMError, AxcError)
		assert issubclass(ProviderError, LLMError)
		assert issubclass(LLMTimeoutError, LLMError)

	def test_execution_errors(self):
		assert issubclass(ExecutionError, AxcError)
		assert issubclass(MaxRoundsError, ExecutionError)
		assert issubclass(ExecutionCancelledError, ExecutionError)

	def test_catch_by_base(self):
		with pytest.raises(AxcError):
			raise ProviderError("test")

	def test_catch_specific(self):
		with pytest.raises(ProviderError):
			raise ProviderError("test")
		# Should not catch unrelated
		with pytest.raises(ProviderError):
			try:
				raise ProviderError("x")
			except ConfigError:
				pass
			except ProviderError:
				raise

	def test_error_envelope_to_dict_copies_details(self):
		envelope = ErrorEnvelope(code="x", message="m", details={"nested": {"v": 1}})
		payload = envelope.to_dict()

		envelope.details["nested"]["v"] = 2

		assert payload["details"] == {"nested": {"v": 1}}

	def test_error_envelope_copies_details_at_creation(self):
		details = {"nested": {"v": 1}}
		envelope = ErrorEnvelope(code="x", message="m", details=details)

		details["nested"]["v"] = 2

		assert envelope.details == {"nested": {"v": 1}}
