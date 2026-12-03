"""Identifiers and user text have distinct semantic validators. 标识与用户文本使用不同语义的校验器。"""

import pytest

from axc_agent_engine.extensions.run_request import require_identifier, require_text
from axc_agent_engine.host import InvalidArgumentError


@pytest.mark.parametrize("validate", [require_identifier, require_text])
@pytest.mark.parametrize("value", [None, 123, "", " \t\n"])
def test_nonempty_inputs_reject_invalid_values(validate, value):
	with pytest.raises(InvalidArgumentError):
		validate(value, "field")


def test_text_preserves_unicode_multiline_and_whitespace():
	text = "  原始消息\n取消原因：用户要求  "
	assert require_text(text, "message") is None
	assert text == "  原始消息\n取消原因：用户要求  "
	assert require_identifier("opaque id", "run_id") is None
