"""
Stage bodies.

Importing this package registers every stage into
`orchestrator.state_machine.STAGE_REGISTRY`. Anything that drives a pipeline
must import it first, or `resume_run` will find no body for a stage name and
dead-letter the run.
"""

from orchestrator.stages import tracer_stages  # noqa: F401  (import for side effect)
from orchestrator.stages import generation_stage  # noqa: F401  (import for side effect)
from orchestrator.stages import research_stage  # noqa: F401  (import for side effect)
from orchestrator.stages import strategy_stage  # noqa: F401  (import for side effect)
from orchestrator.stages import learning_stage  # noqa: F401  (import for side effect)
