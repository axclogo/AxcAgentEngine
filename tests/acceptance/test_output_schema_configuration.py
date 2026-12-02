"""Validate configured schemas before running real agents. 真实 Agent 运行前校验宿主配置的 Schema。"""

import json

import pytest
import yaml

from axc_agent_engine.host import (
	AgentModels,
	HostServices,
	InMemoryAuditSink,
	OutputFormatPlugin,
	PluginRegistry,
	ReActPlugin,
	SchemaError,
	create_host,
)
from tests.docs.models import ScriptedModel

NESTED_SCHEMA = {
	"$schema": "https://json-schema.org/draft/2020-12/schema",
	"type": "object",
	"required": ["items"],
	"additionalProperties": False,
	"$defs": {
		"entry": {
			"type": "object",
			"required": ["name", "count"],
			"additionalProperties": False,
			"properties": {"name": {"type": "string", "minLength": 2}, "count": {"type": "integer", "minimum": 1}},
		}
	},
	"properties": {"items": {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/entry"}}},
}


def configured_host(tmp_path, schema, *, auto_repair=True):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, OutputFormatPlugin])
	audit = InMemoryAuditSink()
	host = create_host(plugin_registry=registry, services=HostServices(audit_sink=audit))
	config = tmp_path / "agent.yaml"
	config.write_text(
		yaml.safe_dump(
			{
				"name": "structured",
				"plugins": {
					"react": {"enabled": True},
					"output_format": {
						"enabled": True,
						"type": "json_schema",
						"schema": schema,
						"auto_repair": auto_repair,
						"repair_attempts": 2,
						"strict": True,
					},
				},
			}
		)
	)
	return host, host.load_agent_template(config), audit


@pytest.mark.parametrize(
	"schema",
	[
		{"type": "bogus"},
		{"type": "object", "properties": {"count": {"minimum": "invalid"}}},
		{"type": "array", "items": 123},
	],
)
async def test_invalid_schema_is_configuration_failure_before_model_or_repair(tmp_path, schema):
	host, template, audit = configured_host(tmp_path, schema)
	model, utility = ScriptedModel(["{}"]), ScriptedModel(["{}", "{}"])
	try:
		with pytest.raises(SchemaError, match="output_format") as error:
			await template.instantiate(models=AgentModels(default=model, utility=utility))
		assert error.value.__cause__ is not None
		assert not model.requests and not utility.requests
		assert host.find_agent("structured") is None
		assert await audit.list_events() == []
	finally:
		await host.close()


async def test_nested_schema_repairs_invalid_model_output_and_records_full_validation(tmp_path):
	host, template, audit = configured_host(tmp_path, NESTED_SCHEMA)
	model = ScriptedModel([json.dumps({"items": [{"name": "x", "count": 0}]})])
	repaired = json.dumps({"items": [{"name": "valid", "count": 2}]})
	utility = ScriptedModel([repaired])
	try:
		agent = await template.instantiate(models=AgentModels(default=model, utility=utility))
		assert await agent.run("Produce a structured result") == repaired
		assert len(model.requests) == len(utility.requests) == 1
		events = await audit.list_events("output_format_validated")
		assert len(events) == 1 and events[0].metadata["valid"] is True
		assert events[0].metadata["repair_attempts"] == 1
		assert "degraded" not in events[0].metadata
	finally:
		await host.close()


@pytest.mark.parametrize("reference", ["https://schema.invalid/external.json", "#/$defs/missing"])
async def test_schema_reference_failure_never_fetches_network_or_repairs_output(tmp_path, monkeypatch, reference):
	from io import BytesIO

	requests = []

	def controlled_urlopen(request):
		requests.append(request)
		return BytesIO(b'{"type":"object"}')

	monkeypatch.setattr("urllib.request.urlopen", controlled_urlopen)
	host, template, audit = configured_host(tmp_path, {"$ref": reference})
	model, utility = ScriptedModel(["{}"]), ScriptedModel(["{}", "{}"])
	try:
		agent = await template.instantiate(models=AgentModels(default=model, utility=utility))
		with pytest.raises(SchemaError, match="schema reference"):
			await agent.run("structured")
		assert not requests and not utility.requests
		assert len(model.requests) == 1
		assert await audit.list_events("output_format_failed") == []
	finally:
		await host.close()


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
@pytest.mark.parametrize("auto_repair", [False, True])
async def test_non_json_constants_are_rejected_or_explicitly_repaired(tmp_path, constant, auto_repair):
	from axc_agent_engine.plugins.general.output.output_format.host import OutputContractError

	host, template, audit = configured_host(tmp_path, {"type": "number"}, auto_repair=auto_repair)
	model, utility = ScriptedModel([constant]), ScriptedModel(["0"])
	try:
		agent = await template.instantiate(models=AgentModels(default=model, utility=utility))
		if auto_repair:
			assert await agent.run("Return a JSON number") == "0"
		else:
			with pytest.raises(OutputContractError, match="Non-JSON numeric constant"):
				await agent.run("Return a JSON number")
		event_type = "output_format_validated" if auto_repair else "output_format_failed"
		events = await audit.list_events(event_type)
		assert len(events) == 1 and events[0].metadata["valid"] is auto_repair
		assert events[0].metadata["repair_attempts"] == int(auto_repair)
		assert len(model.requests) == 1 and len(utility.requests) == int(auto_repair)
		if not auto_repair:
			assert constant in str(events[0].metadata["errors"])
	finally:
		await host.close()


@pytest.mark.parametrize("number", ["1e400", "-1e400", "5e-324", "-0", "9" * 1000])
async def test_extreme_legal_json_numbers_are_not_treated_as_non_json_constants(tmp_path, number):
	host, template, audit = configured_host(tmp_path, {"type": "number"}, auto_repair=False)
	model, utility = ScriptedModel([number]), ScriptedModel([])
	try:
		agent = await template.instantiate(models=AgentModels(default=model, utility=utility))
		assert await agent.run("Return a JSON number") == number
		assert not utility.requests
		events = await audit.list_events("output_format_validated")
		assert len(events) == 1 and events[0].metadata["valid"] is True
	finally:
		await host.close()
