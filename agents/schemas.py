"""
REQ-030: agents return schema-validated objects, never prose to be parsed.

Why `extra="forbid"` is the load-bearing setting
-------------------------------------------------
Pydantic's default is to ignore unexpected keys. Under that default a model that
invents a field passes validation, the orchestrator reads the fields it knows
about, and the invented one is silently discarded -- so the system proceeds on
output nobody inspected and no test noticed. `forbid` converts that into a
`ValidationError`, which `orchestrator/agent_stage.py` routes to `dead_letter`.
The point of structured output is not "the JSON parsed"; it is "the JSON was
exactly what we asked for".

Draft-07, and a correction to the phase research
-------------------------------------------------
REQ-030 names JSON Schema draft-07. `01-RESEARCH.md` §6 states that
`Model.model_json_schema()` emits draft-07 -- that was true of Pydantic v1, but
v2 (2.13.4, the pinned version) emits **2020-12**: `GenerateJsonSchema.schema_dialect`
is `https://json-schema.org/draft/2020-12/schema`, and nested models land under
`$defs` rather than `definitions`. Verified in this environment, not recalled.

`json_schema()` below closes that gap: it re-points `$ref` at `definitions` so
the emitted document is a valid draft-07 schema. For the flat models here the
two dialects are byte-identical anyway; the helper matters the moment a schema
nests, which is exactly when nobody would think to check.

The `$schema` dialect declaration is deliberately NOT stamped into the payload.
`output_format` takes a bare schema object, and an unexpected top-level keyword
is the kind of thing an API validator rejects. The dialect is asserted in tests
by keyword absence instead, which is the property that actually matters.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

DRAFT_07_DIALECT = "http://json-schema.org/draft-07/schema#"

# Keywords introduced after draft-07. A schema containing any of these is not a
# draft-07 document, whatever it claims.
POST_DRAFT_07_KEYWORDS = (
    "prefixItems",
    "dependentRequired",
    "dependentSchemas",
    "unevaluatedProperties",
    "unevaluatedItems",
    "$defs",
)


class StageOutput(BaseModel):
    """
    Base for every structured agent result in this system.

    Subclass this rather than `BaseModel` directly: it is the single place the
    `extra="forbid"` decision lives, so it cannot be forgotten on the one schema
    where it turns out to matter.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)


class TracerReport(StageOutput):
    """
    The tracer pipeline's report stage output.

    Phase 1 has no agent doing real work yet -- this is the concrete schema the
    structured-output machinery is proven against, so that the plumbing is
    already exercised before Phase 2 hangs a real agent off it.
    """

    headline: str = Field(min_length=1, description="One line summary of the run.")
    stages_observed: list[str] = Field(
        min_length=1, description="Stage names this run executed, in order."
    )
    notes: str | None = Field(
        default=None, description="Anything an operator should look at."
    )


def json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """
    Emit a draft-07-compatible JSON Schema for a Pydantic model.

    `ref_template` is what does the work: Pydantic v2 defaults to
    `#/$defs/{model}`, and draft-07 has no `$defs` keyword. Pointing refs at
    `#/definitions/{model}` and renaming the container produces a document that
    is valid under draft-07 and unchanged for models with no nesting.
    """
    schema = model.model_json_schema(ref_template="#/definitions/{model}")
    if "$defs" in schema:
        schema["definitions"] = schema.pop("$defs")
    return schema
