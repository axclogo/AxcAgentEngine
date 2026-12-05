"""Render and verify local media through public services. 通过公开服务渲染并检查本地媒体。"""

import argparse
import asyncio
import json
from pathlib import Path

from axc_agent_engine.host import create_host
from axc_agent_engine.plugins.media.media_processing.host import (
	PROCESSING,
	TRANSFORMS,
	ExportBundleRequest,
	FFmpegProcessor,
	RenderClip,
	RenderSpec,
	processing_plugin,
	transforms_plugin,
)
from axc_agent_engine.plugins.media.media_review.host import REVIEW, ReviewRules, review_plugin


async def main(workspace: Path, source: str, duration: float):
	processor = FFmpegProcessor(workspace)
	try:
		host = create_host(
			runtime_plugins=(processing_plugin(processor), transforms_plugin(processor), review_plugin())
		)
		try:
			processing = host.capabilities.require(PROCESSING)
			info = await processing.probe(source)
			spec = RenderSpec(
				clips=(RenderClip(path=source, duration=duration),),
				output="film.mp4",
				width=320,
				height=180,
				fps=24,
			)
			media = await processing.render(spec)
			report = await host.capabilities.require(REVIEW).review(
				media.path,
				ReviewRules(duration=duration, width=320, height=180),
			)
			if not report.passed:
				raise RuntimeError(report.model_dump_json())
			await processing.thumbnail(media.path, "preview.png")
			bundle = await host.capabilities.require(TRANSFORMS).export_bundle(
				ExportBundleRequest(spec=spec, output="editable.zip"),
			)
			if (await processing.probe(source)).sha256 != info.sha256:
				raise RuntimeError("Source changed during processing")
			result = {
				"media": media.model_dump(mode="json"),
				"review": report.model_dump(mode="json"),
				"bundle": bundle.path,
			}
			with (workspace / "result.json").open("x") as stream:
				json.dump(result, stream, ensure_ascii=False, indent=2)
			return result
		finally:
			await host.close()
	finally:
		await processor.close()


if __name__ == "__main__":
	parser = argparse.ArgumentParser(description="Render local media without a model or generation account")
	parser.add_argument("--workspace", required=True, type=Path)
	parser.add_argument("--source", required=True)
	parser.add_argument("--duration", required=True, type=float)
	args = parser.parse_args()
	print(json.dumps(asyncio.run(main(args.workspace, args.source, args.duration)), ensure_ascii=False, indent=2))
