extends Node2D
var score = 0
func _input(event):
	if event.is_action_pressed("ui_accept"):
		score += 1
		queue_redraw()
func _draw():
	draw_rect(Rect2(20 + score * 10, 20, 60, 60), Color.BLUE)
