"""Font-explicit caption rasterization; no platform font substitution. 显式字体字幕栅格化，不替换平台字体。"""


def caption_image(processor, caption, spec, output):
	from PIL import Image, ImageDraw, ImageFont

	style = caption.style or spec.caption_style
	if style.font_path is None:
		raise ValueError("Burned captions require an explicit workspace font_path")
	font = ImageFont.truetype(str(processor._path(style.font_path)), style.font_size)
	image = Image.new("RGBA", (spec.width, spec.height))
	draw = ImageDraw.Draw(image)
	lines = _wrap(caption.text, font, spec.width - 2 * style.margin, style.max_chars)
	height = (style.font_size + 6) * len(lines)
	y = {"top": style.margin, "center": (spec.height - height) // 2, "bottom": spec.height - style.margin - height}[
		style.position
	]
	if y < 0 or height > spec.height:
		raise ValueError("Caption does not fit the output frame; reduce font size or resegment")
	for line in lines:
		width = draw.textlength(line, font=font)
		x = (spec.width - width) / 2
		background = style.background + f"{round(style.background_opacity * 255):02x}"
		draw.rounded_rectangle((x - 4, y, x + width + 4, y + style.font_size + 6), radius=3, fill=background)
		draw.text((x, y), line, font=font, fill=style.color, anchor="lt")
		if style.highlight and style.highlight in line:
			position = line.index(style.highlight)
			draw.text(
				(x + draw.textlength(line[:position], font=font), y),
				style.highlight,
				font=font,
				fill=style.highlight_color,
				anchor="lt",
			)
		y += style.font_size + 6
	image.save(output)


def _wrap(text, font, width, max_chars):
	if width <= 0:
		raise ValueError("Caption margins leave no text area")
	lines = []
	for paragraph in text.splitlines():
		line = ""
		for character in paragraph:
			if font.getlength(character) > width:
				raise ValueError("Caption character is wider than the output area")
			if line and (len(line) >= max_chars or font.getlength(line + character) > width):
				lines.append(line)
				line = ""
			line += character
		lines.append(line)
	return lines
