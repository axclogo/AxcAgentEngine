"""Assemble actual HTTP tool deltas as an OpenAI client does. 按 OpenAI 客户端规则拼接实际 HTTP 工具增量。"""

import json

from tests.acceptance.test_http_delivery import ModelEndpoint, application, frame, request


def collect_tool_calls(response):
	calls = {}
	for line in response.text.splitlines():
		if not line.startswith("data: ") or line == "data: [DONE]":
			continue
		for choice in json.loads(line[6:])["choices"]:
			for delta in choice["delta"].get("tool_calls", []):
				call = calls.setdefault(delta["index"], {"id": "", "name": "", "arguments": ""})
				call["id"] += delta.get("id", "")
				call["name"] += delta.get("function", {}).get("name", "")
				call["arguments"] += delta.get("function", {}).get("arguments", "")
	return calls


async def test_actual_http_tool_preview_and_execution_do_not_duplicate_arguments(tmp_path):
	endpoint = ModelEndpoint()
	async with application(tmp_path, endpoint) as client:
		response = await client.post("/v1/chat/completions", json=request("complete", stream=True))
		assert response.status_code == 200, response.text
		assert (tmp_path / "delivered.txt").read_text() == "verified delivery"
		calls = collect_tool_calls(response)
		assert list(calls) == [0]
		assert calls[0]["id"] == "write-1"
		assert calls[0]["name"] == "file_write"
		assert json.loads(calls[0]["arguments"]) == {"path": "delivered.txt", "content": "verified delivery"}


class MultiRoundEndpoint(ModelEndpoint):
	async def chunks(self, body):
		completed = sum(message["role"] == "tool" for message in body["messages"])
		if completed == 3:
			yield frame({"content": "all three delivered"}, "stop")
		else:
			notes = [0, 1] if completed == 0 else [2]
			for part in (0, 1):
				deltas = []
				for index, number in enumerate(notes):
					arguments = json.dumps({"path": f"part-{number}.txt", "content": str(number)})
					delta = {"index": index, "function": {"arguments": arguments[:12] if part == 0 else arguments[12:]}}
					if part == 0:
						delta.update(id=f"write-{index}", type="function")
						delta["function"]["name"] = "file_write"
					deltas.append(delta)
				yield frame({"tool_calls": deltas})
			yield frame({}, "tool_calls")
		yield "data: [DONE]\n\n"


async def test_parallel_tools_and_later_round_have_distinct_response_indexes(tmp_path):
	endpoint = MultiRoundEndpoint()
	async with application(tmp_path, endpoint) as client:
		response = await client.post("/v1/chat/completions", json=request("complete", stream=True))
		assert response.status_code == 200, response.text
		assert len(endpoint.requests) == 3
		calls = collect_tool_calls(response)
		assert list(calls) == [0, 1, 2]
		for index, call in calls.items():
			assert call["name"] == "file_write"
			assert json.loads(call["arguments"]) == {"path": f"part-{index}.txt", "content": str(index)}
			assert (tmp_path / f"part-{index}.txt").read_text() == str(index)
