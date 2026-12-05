"""Resolve immutable recipe bindings and invoke existing public services. 解析固定配方绑定并调用现有公开服务。"""

from pathlib import Path

from axc_agent_engine.plugins.media.media_processing.contracts import (
	CaptionFileRequest,
	ContactSheetRequest,
	ImageRequest,
	RenderSpec,
)


def resolve(value, record):
	if isinstance(value, dict):
		if "$input" in value:
			return record.inputs[value["$input"]]
		if "$step" in value:
			outputs = record.completed[value["$step"]].outputs
			if value["output"] >= len(outputs):
				raise ValueError("Recipe referenced a nonexistent output index")
			return outputs[value["output"]]
		return {name: resolve(item, record) for name, item in value.items()}
	if isinstance(value, list):
		return [resolve(item, record) for item in value]
	return value


def input_paths(operation, args):
	if operation == "render":
		spec = RenderSpec.model_validate(args)
		paths = {clip.path for clip in spec.clips}
		if spec.timeline is not None:
			paths.update(clip.source for clip in spec.timeline.visible_clips if clip.source is not None)
			paths.update(
				clip.style.font_path for clip in spec.timeline.visible_clips if clip.style and clip.style.font_path
			)
		paths.update(caption.style.font_path for caption in spec.captions if caption.style and caption.style.font_path)
		paths.update(path for path in (spec.music, spec.subtitles, spec.caption_style.font_path) if path)
		return paths
	if operation == "generate":
		return set(args.get("references", []))
	return {args["path"]}


def expected_outputs(operation, args):
	path = Path(args["output"])
	if operation == "image":
		request = ImageRequest.model_validate(args)
		if request.rows * request.columns > 1:
			return tuple(
				str(path.with_stem(f"{path.stem}-{index + 1}")) for index in range(request.rows * request.columns)
			)
	return (str(path),)


async def execute(step, args, services):
	processing, transforms = services.processing, services.transforms
	if step.operation == "render":
		return (await processing.render(RenderSpec.model_validate(args)),)
	if step.operation == "image":
		return await transforms.process_image(ImageRequest.model_validate(args))
	if step.operation == "contact_sheet":
		return (await transforms.contact_sheet(ContactSheetRequest.model_validate(args)),)
	if step.operation == "captions":
		return (await transforms.caption_file(CaptionFileRequest.model_validate(args)),)
	if step.operation == "preview":
		return (await transforms.preview(**args),)
	if step.operation == "thumbnail":
		return (await processing.thumbnail(**args),)
	if step.operation == "extract_audio":
		return (await processing.extract_audio(**args),)
	raise ValueError(f"Unknown local operation: {step.operation}")
