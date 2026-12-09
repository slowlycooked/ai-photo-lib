"""Architecture boundaries of the V3 package.

These fail when someone wires V3 back to the V2 semantic stack, puts a
benchmark query into production code, or starts a semantic dictionary inside
the schema module.
"""
from __future__ import annotations

import ast
from pathlib import Path

from app.services.search.v3 import limits
from app.services.search.v3.benchmark import load_query_set

API_ROOT = Path(__file__).resolve().parents[1]
V3_ROOT = API_ROOT / "app" / "services" / "search" / "v3"

FORBIDDEN_MODULES = (
    "app.services.query_understanding_service",
    "app.services.query_understanding_rule_packs",
    "app.services.query_understanding_packs",
    "app.services.query_understanding_dictionaries",
    "app.services.search.query_planner",  # V2 planner: mapper, schema, fallback, presets
    "app.services.search.search_plan_builder",
    "app.services.search.pipeline_runner",
    "app.services.search.orchestrator",
    "app.services.search.app_service",
    "app.services.search.fusion",
    "app.services.search.filter_policy",
    "app.services.search.post_fusion_pipeline",
    "app.services.search.recall_pipeline",
)


def _module_parts(path: Path) -> tuple:
    parts = path.relative_to(API_ROOT).with_suffix("").parts
    return parts[:-1] if parts[-1] == "__init__" else parts


def _resolve_import(path: Path, node: ast.ImportFrom) -> str:
    parts = _module_parts(path)
    if node.level == 0:
        return node.module or ""
    base = parts[: len(parts) - node.level]
    tail = node.module.split(".") if node.module else []
    return ".".join(tuple(base) + tuple(tail))


def _imported_modules(path: Path) -> list:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = _resolve_import(path, node)
            modules.append(module)
            # ``from x import name`` may import a submodule.
            modules.extend(f"{module}.{alias.name}" for alias in node.names)
    return modules


def _v3_sources() -> list:
    return sorted(V3_ROOT.rglob("*.py"))


def test_v3_never_imports_the_v2_semantic_stack() -> None:
    offenders = []
    for path in _v3_sources():
        for module in _imported_modules(path):
            if any(module == bad or module.startswith(bad + ".") for bad in FORBIDDEN_MODULES):
                offenders.append(f"{path.relative_to(API_ROOT)} -> {module}")

    assert offenders == [], offenders


def test_v3_does_import_real_data_layers_only() -> None:
    imported = set()
    for path in _v3_sources():
        imported.update(_imported_modules(path))

    # Real data (ORM models, place aliases) is allowed; it is not semantics.
    assert "app.models.face" in imported
    assert "app.services.tag_localization" in imported
    # Nothing outside the standard library, pydantic, sqlalchemy, httpx and the app.
    external = {
        module.split(".")[0]
        for module in imported
        if module and not module.startswith(("app.", "sqlalchemy", "pydantic", "httpx"))
    }
    allowed = set(standard_library_names())
    assert external <= allowed, sorted(external - allowed)


def standard_library_names() -> list:
    return sorted(
        {
            "__future__", "abc", "ast", "collections", "contextlib", "copy", "dataclasses", "datetime",
            "enum", "functools", "hashlib", "itertools", "json", "logging", "math", "os", "pathlib",
            "random", "re", "sys", "threading", "time", "typing", "unicodedata", "zoneinfo",
        }
    )


def test_no_benchmark_query_is_hardcoded_in_v3_production_code() -> None:
    sources = {path: path.read_text(encoding="utf-8") for path in _v3_sources()}
    hits = []

    for query in load_query_set().queries:
        for path, text in sources.items():
            if query.query in text:
                hits.append(f"{path.name}: {query.query_id}")

    assert hits == [], hits


def test_schema_module_holds_structure_not_vocabulary() -> None:
    text = (V3_ROOT / "limits.py").read_text(encoding="utf-8")
    cjk = [char for char in text if "\u4e00" <= char <= "\u9fff"]

    # The single allowed character is the documented self reference token 我.
    assert set(cjk) <= {"\u6211"}, "limits.py must not contain natural-language vocabulary"
    assert limits.DEFAULT_SEMANTIC_FACET == "general"
    assert limits.MAX_CONDITIONS == 16 and limits.MAX_EXPRESSION_DEPTH == 5
    assert limits.MAX_QUERIES_PER_CONDITION == 3 and limits.MAX_TOTAL_EMBEDDING_QUERIES == 24
