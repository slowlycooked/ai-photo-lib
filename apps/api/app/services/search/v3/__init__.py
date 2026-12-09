"""Search Engine V3: LLM-driven compositional semantic search.

Package layout (grows with the milestones):

    contracts       QueryPlan V3 data contract and boolean expression tree
    limits          resource limits and schema whitelists (single source)
    plan_validator  structural and limit validation with stable error codes
    planner_prompt  planner prompt templates (full / compact) and version
    planner_transport  OpenAI-compatible call returning usage and timings
    planner         LLM-first QueryPlan V3 planner, cache, failure handling
    grounding       binding of entity and fact conditions to real data
    benchmark       engine-agnostic evaluation dataset, metrics and reports

Nothing in this package may reinterpret a query with a static semantic
dictionary, a rule pack or the V2 intent/term model.
"""
