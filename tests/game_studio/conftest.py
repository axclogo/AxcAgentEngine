"""Low-concurrency real runtime fixtures. 低并发真实运行时测试资源。"""

import os
import socket
from pathlib import Path

import pytest

from axc_agent_engine.host import WorkspaceCommandExecutor, create_host
from axc_agent_engine.plugins.game.godot.host import GODOT, godot_plugin
from axc_agent_engine.plugins.general.development.app_runtime.host import RUNTIME, LocalProcessDriver, runtime_plugin


@pytest.fixture
def godot_binary():
	value = os.environ.get("AXC_TEST_GODOT")
	if not value:
		pytest.skip("AXC_TEST_GODOT must name a real Godot 4 editor")
	assert Path(value).is_file()
	return value


@pytest.fixture
def free_port():
	with socket.socket() as sock:
		sock.bind(("127.0.0.1", 0))
		return sock.getsockname()[1]


@pytest.fixture
async def runtime(tmp_path):
	if os.environ.get("AXC_TEST_PROCESSES") != "1":
		pytest.skip("Application process tests require explicit AXC_TEST_PROCESSES=1")
	host = create_host(
		runtime_plugins=(
			runtime_plugin(tmp_path / "runtime", LocalProcessDriver(), WorkspaceCommandExecutor(str(tmp_path))),
		)
	)
	try:
		yield host, host.capabilities.require(RUNTIME)
	finally:
		await host.close()


@pytest.fixture
async def godot(tmp_path, godot_binary):
	host = create_host(
		runtime_plugins=(
			runtime_plugin(tmp_path / "runtime", LocalProcessDriver(), WorkspaceCommandExecutor(str(tmp_path))),
			godot_plugin(godot_binary, tmp_path / "evidence"),
		)
	)
	try:
		yield host, host.capabilities.require(GODOT)
	finally:
		await host.close()


@pytest.fixture
def godot_project(tmp_path):
	root = tmp_path / "game"
	root.mkdir()
	(root / "project.godot").write_text(
		'config_version=5\n[application]\nconfig/name="Fixture"\n'
		'run/main_scene="res://main.tscn"\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
	)
	(root / "main.tscn").write_text(
		"[gd_scene load_steps=2 format=3]\n"
		'[ext_resource type="Script" path="res://main.gd" id="1"]\n'
		'[node name="Main" type="Node2D"]\nscript = ExtResource("1")\n'
	)
	(root / "main.gd").write_text(
		"extends Node2D\nvar score = 0\n"
		'func _input(event):\n\tif event.is_action_pressed("ui_accept"):\n\t\tscore += 1\n'
		"func _draw():\n\tdraw_rect(Rect2(10, 10, 100, 100), Color.BLUE)\n"
	)
	(root / "export_presets.cfg").write_text(
		'[preset.0]\nname="Pack"\nplatform="Web"\nrunnable=true\n'
		'export_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\n'
		'[preset.0.options]\ncustom_template/debug=""\n'
	)
	return root


@pytest.fixture
async def browser():
	value = os.environ.get("AXC_TEST_BROWSER")
	if not value:
		pytest.skip("AXC_TEST_BROWSER must name an isolated browser executable")
	from playwright.async_api import async_playwright

	async with async_playwright() as playwright:
		instance = await playwright.chromium.launch(executable_path=value, headless=True)
		try:
			yield instance
		finally:
			await instance.close()
