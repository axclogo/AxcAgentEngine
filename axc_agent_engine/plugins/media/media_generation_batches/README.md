# GenerationBatchesPlugin

Optional Agent behavior for generation quotes and bounded read/advance/cancel of host-authorized batches. [host.py](host.py) explicitly exports `GenerationBatchesPlugin`; identity and service requirements are defined in [manifest.json](manifest.json). It consumes `media.generation.batches.v1` and provides no runtime resources or credentials.

Mount `generation_batches_plugin(service)` from the [service plugin](../media_generation/README.md), explicitly register this behavior, enable its manifest ID in Agent YAML, and grant `media_generation_read / media_generation_write` as needed. YAML accepts `enabled` only. Read operations do not authorize spending. Missing services fail at activation; operation errors propagate. Closing releases service borrowing without closing host-owned databases, processors or providers.

Contracts, parameters and failure/ownership rules belong to the [service guide](../media_generation/README.md). See [public-host registration and execution](../../../../tests/video_workstation/test_batches_creative.py). This independent behavior package satisfies the engine's existing `behavior` entry convention without changing core registration.
