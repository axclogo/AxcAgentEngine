extends SceneTree

# Read actual Godot settings rather than approximating its parser. 读取真实 Godot 设置，不自行模拟解析器。
func _init():
	var destination = OS.get_cmdline_user_args()[0]
	var presets = ConfigFile.new()
	var names = []
	if FileAccess.file_exists("res://export_presets.cfg"):
		var status = presets.load("res://export_presets.cfg")
		if status != OK:
			push_error("Cannot parse export_presets.cfg")
			quit(2)
			return
		for section in presets.get_sections():
			if presets.has_section_key(section, "name"):
				names.append(presets.get_value(section, "name"))
	var report = {"name": ProjectSettings.get_setting("application/config/name", ""),
		"main_scene": ProjectSettings.get_setting("application/run/main_scene", ""),
		"input_actions": InputMap.get_actions(), "export_presets": names}
	var stream = FileAccess.open(destination, FileAccess.WRITE)
	stream.store_string(JSON.stringify(report))
	stream.close()
	quit()
