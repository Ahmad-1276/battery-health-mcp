"""Battery health MCP server."""

from __future__ import annotations

import os
import platform
import re
import shutil
from typing import Any

import psutil
from mcp.server.fastmcp import FastMCP

from .common import err, ok, read_text, run, to_float, to_int

mcp = FastMCP("battery-health")


def _battery_dir() -> str | None:
    base = "/sys/class/power_supply"
    try:
        for name in sorted(os.listdir(base)):
            if name.startswith("BAT"):
                return os.path.join(base, name)
    except OSError:
        return None
    return None


def _sysfs(name: str) -> str | None:
    directory = _battery_dir()
    if not directory:
        return None
    return read_text(os.path.join(directory, name))


def _status_data() -> dict[str, Any]:
    battery = psutil.sensors_battery()
    if battery is None:
        return {"available": False, "reason": "No battery detected"}

    seconds_left = None
    if battery.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN):
        seconds_left = int(battery.secsleft)

    data: dict[str, Any] = {
        "available": True,
        "percent": round(battery.percent, 1),
        "plugged": battery.power_plugged,
        "seconds_left": seconds_left,
        "time_left_human": None,
    }
    if seconds_left is not None:
        hours, remainder = divmod(seconds_left, 3600)
        minutes, seconds = divmod(remainder, 60)
        data["time_left_human"] = f"{hours}h {minutes}m {seconds}s"

    linux_fields = {
        "status": "status",
        "capacity": "capacity",
        "power_now_uw": "power_now",
        "voltage_now_uv": "voltage_now",
        "energy_now_uw": "energy_now",
        "energy_full_uw": "energy_full",
        "cycle_count": "cycle_count",
        "technology": "technology",
        "model_name": "model_name",
        "manufacturer": "manufacturer",
        "serial_number": "serial_number",
    }
    for key, filename in linux_fields.items():
        value = _sysfs(filename)
        if value is None:
            continue
        data[key] = to_int(value) if key not in {"status", "technology", "model_name", "manufacturer", "serial_number"} else value

    return data


def _health_data() -> dict[str, Any]:
    full = to_float(_sysfs("energy_full"))
    design = to_float(_sysfs("energy_full_design"))
    if full is None:
        full = to_float(_sysfs("charge_full"))
        design = to_float(_sysfs("charge_full_design"))

    health_percent = None
    if full and design and design > 0:
        health_percent = round(full / design * 100, 1)

    if health_percent is not None or _sysfs("cycle_count") is not None:
        return {
            "available": True,
            "health_percent": health_percent,
            "full_charge": full,
            "design_capacity": design,
            "cycle_count": to_int(_sysfs("cycle_count")),
            "capacity_percent": to_float(_sysfs("capacity")),
            "status": _sysfs("status"),
            "technology": _sysfs("technology"),
            "model_name": _sysfs("model_name"),
            "manufacturer": _sysfs("manufacturer"),
            "source": "linux-sysfs",
        }

    if platform.system() == "Darwin":
        result = run(["system_profiler", "SPPowerDataType"], timeout=20)
        if result is not None and result.returncode == 0:
            output = result.stdout
            health = re.search(r"Maximum Capacity:\s*(\d+)%", output)
            cycles = re.search(r"Cycle Count:\s*(\d+)", output)
            condition = re.search(r"Condition:\s*(.+)", output)
            return {
                "available": bool(health or cycles),
                "health_percent": int(health.group(1)) if health else None,
                "cycle_count": int(cycles.group(1)) if cycles else None,
                "condition": condition.group(1).strip() if condition else None,
                "source": "system_profiler",
            }

    return {
        "available": False,
        "reason": "Detailed battery health is not available on this platform",
    }


def _source_data() -> dict[str, Any]:
    battery = psutil.sensors_battery()
    if battery is None:
        return {"available": False, "source": "ac", "battery_present": False}

    source = "ac" if battery.power_plugged else "battery"
    data: dict[str, Any] = {
        "available": True,
        "source": source,
        "battery_present": True,
        "plugged": battery.power_plugged,
    }

    base = "/sys/class/power_supply"
    supplies = []
    try:
        for name in sorted(os.listdir(base)):
            online = read_text(os.path.join(base, name, "online"))
            if online is not None:
                supplies.append({"name": name, "online": online == "1"})
    except OSError:
        pass
    data["ac_supplies"] = supplies
    return data


def _profile_data() -> dict[str, Any]:
    system = platform.system()
    if shutil.which("powerprofilesctl"):
        result = run(["powerprofilesctl", "get"], timeout=5)
        if result is not None and result.returncode == 0:
            return {"available": True, "profile": result.stdout.strip(), "source": "power-profiles-daemon"}

    governor_path = "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"
    governor = read_text(governor_path)
    if governor:
        return {"available": True, "profile": governor, "source": "cpufreq"}

    if system == "Darwin":
        result = run(["pmset", "-g"], timeout=5)
        if result is not None and result.returncode == 0:
            low = re.search(r"lowpowermode\s+(\d+)", result.stdout)
            return {
                "available": True,
                "profile": "low-power" if low and low.group(1) == "1" else "normal",
                "source": "pmset",
            }

    if psutil.WINDOWS:
        result = run(["powercfg", "/getactivescheme"], timeout=5)
        if result is not None and result.returncode == 0:
            return {"available": True, "profile": result.stdout.strip(), "source": "powercfg"}

    return {"available": False, "reason": "Power profile is not exposed on this platform"}


@mcp.tool()
def get_battery_status() -> dict[str, Any]:
    """Return charge percentage, plugged state, and estimated time left."""
    try:
        return ok(_status_data())
    except Exception as exc:  # noqa: BLE001
        return err(str(exc))


@mcp.tool()
def get_battery_health() -> dict[str, Any]:
    """Return design capacity, current capacity, health percentage, and cycle count."""
    try:
        return ok(_health_data())
    except Exception as exc:  # noqa: BLE001
        return err(str(exc))


@mcp.tool()
def get_power_source() -> dict[str, Any]:
    """Return whether the machine is running on AC or battery."""
    try:
        return ok(_source_data())
    except Exception as exc:  # noqa: BLE001
        return err(str(exc))


@mcp.tool()
def get_power_profile() -> dict[str, Any]:
    """Return the active power/performance profile or CPU governor."""
    try:
        return ok(_profile_data())
    except Exception as exc:  # noqa: BLE001
        return err(str(exc))


@mcp.tool()
def get_battery_summary() -> dict[str, Any]:
    """Return a combined battery, health, power source, and profile report."""
    try:
        return ok(
            {
                "status": _status_data(),
                "health": _health_data(),
                "power_source": _source_data(),
                "power_profile": _profile_data(),
            }
        )
    except Exception as exc:  # noqa: BLE001
        return err(str(exc))


def main() -> None:
    """Run the MCP server over stdio."""
    mcp.run()


if __name__ == "__main__":
    main()
