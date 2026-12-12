"""Tests for modular tool schemas, handler registry, and group filtering."""

from __future__ import annotations

import asyncio

from deepin_computer_use.server import MCPServer
from deepin_computer_use.tool_handlers import TOOL_HANDLERS
from deepin_computer_use.tool_schemas import TOOL_GROUPS, TOOLS_DEFINITIONS, get_enabled_tools


def test_tool_groups_partition_all_definitions_without_gaps_or_duplicates():
    schema_names = [t["name"] for t in TOOLS_DEFINITIONS]
    assert len(schema_names) == len(set(schema_names)), "Duplicate tool names in TOOLS_DEFINITIONS"

    grouped_names = []
    for grp, names in TOOL_GROUPS.items():
        assert len(names) > 0, f"Empty tool group: {grp}"
        grouped_names.extend(names)

    assert len(grouped_names) == len(set(grouped_names)), "Tool appears in multiple groups"
    assert set(grouped_names) == set(schema_names)


def test_tool_handlers_match_definitions_one_to_one():
    schema_names = {t["name"] for t in TOOLS_DEFINITIONS}
    handler_names = set(TOOL_HANDLERS.keys())
    assert handler_names == schema_names


def test_dcu_tool_groups_include_filtering(monkeypatch):
    monkeypatch.setenv("DCU_TOOL_GROUPS", "capture,vision")
    monkeypatch.delenv("DCU_DISABLED_TOOL_GROUPS", raising=False)

    server = MCPServer()
    resp = asyncio.run(server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}))
    listed_names = {t["name"] for t in resp["result"]["tools"]}
    expected = set(TOOL_GROUPS["capture"]) | set(TOOL_GROUPS["vision"])
    assert listed_names == expected

    # Calling a tool outside enabled groups returns -32601 Method not found
    call_resp = asyncio.run(
        server.handle_request({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "mouse_click", "arguments": {"x": 10, "y": 10}},
        })
    )
    assert call_resp["error"]["code"] == -32601


def test_dcu_disabled_tool_groups_filtering(monkeypatch):
    monkeypatch.delenv("DCU_TOOL_GROUPS", raising=False)
    monkeypatch.setenv("DCU_DISABLED_TOOL_GROUPS", "isolation,atspi,unknown_group")

    enabled = get_enabled_tools()
    enabled_names = {t["name"] for t in enabled}
    removed = set(TOOL_GROUPS["isolation"]) | set(TOOL_GROUPS["atspi"])
    assert enabled_names.isdisjoint(removed)
    assert len(enabled_names) == len(TOOLS_DEFINITIONS) - len(removed)
