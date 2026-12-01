"""Explicit official model services for standalone planner tests. 独立规划测试显式装配官方模型服务。"""

import pytest


@pytest.fixture(autouse=True)
def planner_model_services(auxiliary_services):
	return auxiliary_services
