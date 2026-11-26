from battery_health_mcp import server

def test_battery_tools_are_safe_on_desktops():
    for fn in (
        server.get_battery_status,
        server.get_battery_health,
        server.get_power_source,
        server.get_power_profile,
    ):
        assert fn()["success"] is True

def test_summary():
    result = server.get_battery_summary()
    assert result["success"] is True
    assert "status" in result["data"]
