from app.mcp import server as mcp_server


def test_mcp_tools_discoverable():
    tools = mcp_server.mcp._tool_manager.list_tools()
    names = {t.name for t in tools}
    expected = {
        "book_appointment", "cancel_appointment", "reschedule_appointment", "add_participant",
        "remove_participant", "get_appointment", "list_appointments", "check_availability",
    }
    assert expected <= names
