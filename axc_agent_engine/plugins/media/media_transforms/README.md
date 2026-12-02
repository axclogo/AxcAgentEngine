# MediaTransformsPlugin

Optional Agent behavior for image transforms, H.264 previews, contact sheets, timed-caption files and portable ZIP export. [host.py](host.py) explicitly exports `MediaTransformsPlugin`; identity and service requirements are defined in [manifest.json](manifest.json). It consumes `media.transforms.v1` and provides no runtime resources or credentials.

Mount `transforms_plugin(processor)` from the [service plugin](../media_processing/README.md), explicitly register this behavior, enable its manifest ID in Agent YAML, and grant `media_processing_write` as needed. YAML accepts `enabled` only. Read operations do not authorize spending. Missing services fail at activation; operation errors propagate. Closing releases service borrowing without closing host-owned databases, processors or providers.

Contracts, parameters and failure/ownership rules belong to the [service guide](../media_processing/README.md). See [public-host registration and execution](../../../../tests/video_workstation/test_batches_creative.py). This independent behavior package satisfies the engine's existing `behavior` entry convention without changing core registration.
