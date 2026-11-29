"""The first LangGraph slice stays inactive and does not persist."""

import os

from app.orchestration.graph import GRAPH_ACTIVE, build_chat_graph, invoke_chat_graph
from app.orchestration.module_inventory import inventory, pipeline_modules


def test_pipeline_inventory_covers_every_module():
    rows = inventory()
    names = [row["module"] for row in rows]
    assert names == pipeline_modules()
    assert len(names) >= 125
    assert all(row["bucket"] != "unassigned" for row in rows)
    assert all(row["status"] == "NOT_MIGRATED" for row in rows if row["module"] != "safety_gate.py")
    assert next(row for row in rows if row["module"] == "safety_gate.py")["status"] == "SHARED"
    assert next(row for row in rows if row["module"] == "service.py")["caller_count"] > 0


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


def test_ordinary_question_stops_before_retrieval():
    result = invoke_chat_graph("What does HbA1c measure?")
    assert result["safety_blocked"] is False
    assert result["graph_status"] == "inactive"
    assert result["persisted"] is False
    assert "not_migrated" in result["node_visits"]
    assert "ChatService" not in "".join(result["node_visits"])
