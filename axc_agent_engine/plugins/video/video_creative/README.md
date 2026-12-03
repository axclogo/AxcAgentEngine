# Creative drafts using the selected model

`VideoCreativePlugin`, explicitly exported by [host.py](host.py), uses the existing host-selected `AgentModels.default` and `runtime.auxiliary_model` service. No provider selector, client, credential registry or model fallback is added. Calls use existing execution guards, accounting and hooks. Manifest `video_creative` is an optional behavior only; YAML accepts `enabled`, and tools require `video_creative_generate`.

Register this class alongside the selected reasoning plugin, enable it in Agent YAML, and instantiate the Agent with existing `AgentModels`. The tool `video_creative_draft` supports prompt refinement, structured storyboard drafts, descriptive asset extraction and timed-caption translation. Supply original content, instruction, constraints and style; model output is strictly parsed as JSON. Storyboards validate project IDs/references; translation count and timing remain unchanged. It returns the source plus draft, never overwrites a project, authorizes generation or claims acceptance. Save chosen work through the project plugin.

The host owns the selected model. Missing model/service, invalid JSON, incompatible schema or model errors raise directly. A model-generated draft still needs review. [Public-host tests](../../../../tests/video_workstation/test_batches_creative.py) verify routing with deterministic replies, not live-model quality. The public project schema is reused without requiring the project runtime for a draft.

Registration metadata and interface dependencies are owned by [manifest.json](manifest.json).
