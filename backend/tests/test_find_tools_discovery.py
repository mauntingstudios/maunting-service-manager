"""Tests fuer aktive Werkzeugsuche (`find_tools`) im Agenten-Loop."""

from __future__ import annotations

import json

from services.ai_tools.tool_discovery import (
    append_discovered_tools,
    extract_discovered_tool_names,
)


def test_extract_discovered_tool_names_reads_untrusted_envelope():
    messages = [
        {
            "role": "tool",
            "tool_call_id": "call_1",
            "content": json.dumps({
                "untrusted": True,
                "tool": "find_tools",
                "data": {
                    "ok": True,
                    "tool_names": ["read_blueprint", "read_node_capacity", "propose_server_create"],
                },
            }),
        }
    ]
    assert extract_discovered_tool_names(messages, allowed_call_ids={"call_1"}) == [
        "read_blueprint",
        "read_node_capacity",
        "propose_server_create",
    ]
    assert extract_discovered_tool_names(messages, allowed_call_ids={"other"}) == []


def test_extract_discovered_tool_names_ignores_other_tools():
    messages = [
        {
            "role": "tool",
            "tool_call_id": "call_2",
            "content": json.dumps({
                "untrusted": True,
                "tool": "web_search",
                "data": {"tool_names": ["propose_server_delete"]},
            }),
        }
    ]
    assert extract_discovered_tool_names(messages) == []


def test_append_discovered_tools_is_append_only_and_rbac_filtered():
    base = [{"type": "function", "function": {"name": "find_tools"}}]
    all_defs = [
        *base,
        {"type": "function", "function": {"name": "read_blueprint"}},
        {"type": "function", "function": {"name": "propose_server_delete"}},
    ]
    updated, added = append_discovered_tools(
        base,
        ["read_blueprint", "propose_server_delete", "find_tools"],
        allowed_names={"find_tools", "read_blueprint"},
        all_tool_defs=all_defs,
    )
    assert added == ["read_blueprint"]
    assert [t["function"]["name"] for t in updated] == ["find_tools", "read_blueprint"]
