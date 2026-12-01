"""The first LangGraph slice stays inactive and does not persist."""

import os

from app.orchestration.graph import GRAPH_ACTIVE, build_chat_graph, invoke_chat_graph
from app.orchestration.module_inventory import inventory, pipeline_modules


def test_pipeline_inventory_covers_every_module():
    import importlib

    from app.orchestration.module_inventory import BUCKETS, SHARED

    rows = inventory()
    names = [row["module"] for row in rows]
    on_disk = pipeline_modules()
    assert names == on_disk
    assert len(names) == len(set(names))
    listed = [name for group in BUCKETS.values() for name in group]
    assert len(listed) == len(set(listed))
    assert set(listed) == set(on_disk)
    assert set(SHARED) <= set(on_disk)
    assert all(row["bucket"] != "unassigned" for row in rows)
    for module, target in SHARED.items():
        owner = importlib.import_module(f"app.pipeline.{module[:-3]}")
        assert hasattr(owner, target.split(".", 1)[1])
    shared = set(SHARED)
    assert all(row["status"] == "NOT_MIGRATED" for row in rows if row["module"] not in shared)
    assert all(row["status"] == "SHARED" for row in rows if row["module"] in shared)
    assert next(row for row in rows if row["module"] == "service.py")["caller_count"] > 0
    compiled = build_chat_graph()
    assert set(compiled.nodes) >= {
        "local_safety", "blocked", "route_and_plan", "join_classifier", "specialised",
        "source_execution", "retrieve_context", "generate", "persist",
    }


def test_graph_is_not_the_production_path():
    assert GRAPH_ACTIVE is False
    compiled = build_chat_graph()
    assert compiled.checkpointer is None
    source = open("app/api/routes/chat.py", encoding="utf-8").read()
    assert "invoke_chat_graph" not in source
    assert "build_chat_graph" not in source


def test_emergency_exits_before_the_unmigrated_node(monkeypatch):
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    result = invoke_chat_graph("I have severe chest pain and can't breathe")
    assert result["safety_blocked"] is True
    assert result["graph_status"] == "blocked"
    assert result["persisted"] is False
    assert result["node_visits"] == ["local_safety", "blocked"]
    assert os.environ["LANGCHAIN_TRACING_V2"] == "false"


def test_ordinary_question_stops_after_the_plan():
    result = invoke_chat_graph("What does HbA1c measure?")
    assert result["safety_blocked"] is False
    assert result["graph_status"] == "validated"
    assert result["persisted"] is False
    assert isinstance(result["answer"], str) and result["answer"]
    assert result["node_visits"] == ["local_safety", "route_and_plan", "join_classifier", "retrieve_context", "generate"]
    assert result["intent"]
    assert result["needs_personal_data"] is False
    assert result["context_facts"]["markers"] == []
