extends SceneTree

var checks = []
var snapshots = []
var output = ""
var game: Node

# Run native input and property assertions without an editor UI. 无编辑器界面执行原生输入和属性断言。
func _initialize():
	call_deferred("execute")

func execute():
	output = OS.get_cmdline_user_args()[0]
	var plan = JSON.parse_string(FileAccess.get_file_as_string(output.path_join("plan.json")))
	var scene_path = plan["scene"]
	if scene_path == "":
		scene_path = ProjectSettings.get_setting("application/run/main_scene", "")
	var scene = load(scene_path)
	if not scene is PackedScene:
		fatal("Main scene is missing or invalid")
		return
	game = scene.instantiate()
	root.add_child(game)
	current_scene = game
	await process_frame
	for index in range(plan["steps"].size()):
		if not await step(plan["steps"][index], index):
			return
	var stream = FileAccess.open(output.path_join("result.json"), FileAccess.WRITE)
	stream.store_string(JSON.stringify({"checks": checks, "snapshots": snapshots}))
	stream.close()
	quit()

func fatal(message):
	push_error(message)
	quit(2)

func frames(count):
	for index in range(count):
		await process_frame

func step(item, index):
	match item["kind"]:
		"wait":
			await frames(item["frames"])
		"seed":
			seed(int(item["value"]))
		"assert":
			var node = game.get_node_or_null(NodePath(item["target"]))
			if node == null or item["property"] == "":
				fatal("Assertion requires an existing node and property")
				return false
			var found = false
			for property_info in node.get_property_list():
				if property_info["name"] == item["property"].split(":")[0]:
					found = true
			if not found:
				fatal("Assertion property does not exist")
				return false
			var value = node.get_indexed(NodePath(item["property"]))
			checks.append({"step": index, "target": item["target"], "property": item["property"],
				"expected": item["value"], "actual": value, "passed": value == item["value"]})
		"call":
			var node = game.get_node_or_null(NodePath(item["target"]))
			if node == null or not node.has_method(item["name"]):
				fatal("Requested test hook does not exist")
				return false
			node.callv(item["name"], item["value"] if item["value"] is Array else [])
			await frames(item["frames"])
		"snapshot":
			await RenderingServer.frame_post_draw
			var path = output.path_join("frame-%03d.png" % index)
			if root.get_texture().get_image().save_png(path) != OK:
				fatal("Cannot save rendered frame")
				return false
			snapshots.append(path)
		_:
			if not await input_step(item):
				return false
	return true

func input_step(item):
	var event: InputEvent
	match item["kind"]:
		"action":
			if not InputMap.has_action(item["name"]):
				fatal("Unknown input action: " + item["name"])
				return false
			event = InputEventAction.new()
			event.action = item["name"]
			event.pressed = true
		"key":
			event = InputEventKey.new()
			event.keycode = OS.find_keycode_from_string(item["name"])
			if event.keycode == 0:
				fatal("Unknown keyboard key")
				return false
			event.pressed = true
		"click":
			event = InputEventMouseButton.new()
			event.position = Vector2(item["x"], item["y"])
			event.global_position = event.position
			event.button_index = MOUSE_BUTTON_LEFT
			event.pressed = true
		_:
			fatal("Unknown test step")
			return false
	Input.parse_input_event(event)
	await frames(item["frames"])
	event.pressed = false
	Input.parse_input_event(event)
	await process_frame
	return true
