from datetime import datetime, timedelta

import pytest
from sunnyportal_battery.model import (
    BatteryConfig,
    ChargingWindow,
    WindowError,
    next_window_end,
    next_window_weekday,
    normalize_days,
    normalize_time,
    parting_window,
)

# The shape GET /plants/{id}/energymanagement returns for a system without windows.
REAL_CONFIG = {
    "priorityBasedBatteryCharging": {"isActive": False},
    "forecastBasedBatteryCharging": {
        "isActive": False,
        "minimumStateOfCharge": 0,
        "reducedRange": False,
        "hasHybridInverterWithInitialConfiguration": False,
    },
    "timeframeBasedBatteryCharging": {"isActive": False, "maxChargingPower": 15000, "timeframes": []},
}

# Captured (and blocked, never sent) from the Sunny Portal web app's Save button.
CAPTURED_PUT = {
    "priorityBasedBatteryCharging": {"isActive": False},
    "timeframeBasedBatteryCharging": {
        "isActive": True,
        "timeframes": [
            {
                "isNominalChargingPower": False,
                "chargingPower": 0,
                "timestampStartLocal": "01:00",
                "timestampEndLocal": "07:00",
                "validDays": ["Monday", "Wednesday"],
            }
        ],
    },
    "forecastBasedBatteryCharging": REAL_CONFIG["forecastBasedBatteryCharging"],
}


def test_put_body_matches_web_app():
    cfg = BatteryConfig(REAL_CONFIG)
    window = ChargingWindow.build("01:00", "07:00", 0, ["Mon", "wednesday"], cfg.max_charging_power)
    assert cfg.put_body(active=True, windows=[window]) == CAPTURED_PUT


def test_restore_original_body():
    cfg = BatteryConfig(REAL_CONFIG)
    body = cfg.put_body(active=False, windows=[])
    assert body["timeframeBasedBatteryCharging"] == {"isActive": False, "timeframes": []}
    assert body["forecastBasedBatteryCharging"] == REAL_CONFIG["forecastBasedBatteryCharging"]


def test_read_format_with_seconds():
    # As returned by GET .../energymanagement after the live test on 2026-12-01.
    read = {
        "isNominalChargingPower": False,
        "chargingPower": 4000,
        "timestampStartLocal": "01:00:00",
        "timestampEndLocal": "07:00:00",
        "validDays": ["Wednesday"],
    }
    window = ChargingWindow.from_api(read)
    assert (window.start, window.end) == ("01:00", "07:00")
    assert window.same_slot(ChargingWindow.build("01:00", "07:00", 4000, ["Wednesday"]))
    assert window.to_api()["timestampStartLocal"] == "01:00"


def test_roundtrip_and_nominal():
    w = ChargingWindow.build("22:00", "24:00", None, None)
    assert w.days == ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    api = w.to_api()
    assert api["isNominalChargingPower"] is True and api["chargingPower"] == 0
    assert ChargingWindow.from_api(api) == w
    assert w.describe() == "daily 22:00-24:00 @ nominal"


@pytest.mark.parametrize(
    "start,end,power,days",
    [
        ("07:00", "01:00", 1000, None),  # crosses midnight
        ("01:03", "07:00", 1000, None),  # not a 5-minute step
        ("01:00", "07:00", -1, None),
        ("01:00", "07:00", 20000, None),  # above maxChargingPower
        ("24:00", "24:00", 1000, None),
        ("01:00", "07:00", 1000, ["Funday"]),
    ],
)
def test_invalid(start, end, power, days):
    with pytest.raises(WindowError):
        ChargingWindow.build(start, end, power, days, max_power=15000)


def test_too_many_windows():
    cfg = BatteryConfig(REAL_CONFIG)
    windows = [ChargingWindow.build("01:00", "02:00", 100, ["Monday"])] * 13
    with pytest.raises(WindowError):
        cfg.put_body(active=True, windows=windows)
    with pytest.raises(WindowError):
        cfg.put_body(active=True, windows=[])


def test_normalizers():
    assert normalize_time("1:00") == "01:00"
    assert normalize_time("07:00:00") == "07:00"
    assert normalize_time("24:00") == "24:00"
    assert normalize_days("daily")[0] == "Monday"
    assert normalize_days(["sun", "Mon"]) == ["Monday", "Sunday"]


@pytest.mark.parametrize(
    "now,expected_day,expected_end",
    [
        (datetime(2026, 11, 30, 22, 0), "Tuesday", datetime(2026, 12, 1, 7, 0)),  # Mon evening
        (datetime(2026, 12, 1, 0, 30), "Tuesday", datetime(2026, 12, 1, 7, 0)),  # after midnight
        (datetime(2026, 12, 1, 3, 0), "Tuesday", datetime(2026, 12, 1, 7, 0)),  # while running
        (datetime(2026, 12, 1, 8, 0), "Wednesday", datetime(2026, 12, 2, 7, 0)),  # morning after
        (datetime(2026, 12, 6, 23, 0), "Monday", datetime(2026, 12, 7, 7, 0)),  # Sunday -> Monday
    ],
)
def test_next_window(now, expected_day, expected_end):
    assert next_window_weekday(now, "07:00") == expected_day
    assert next_window_end(now, "07:00") == expected_end


def test_parting_window():
    sunday = datetime(2026, 12, 27, 16, 0)
    window = parting_window(sunday)
    assert (window.power, window.days) == (0, ["Wednesday"])
    assert not window.runs_between(sunday, sunday + timedelta(days=2))


def test_with_windows_keeps_the_rest():
    window = ChargingWindow("01:00", "07:00", 4000, ["Monday"])
    raw = {"forecastBasedBatteryCharging": {"isActive": True}, "timeframeBasedBatteryCharging": {"maxChargingPower": 9000}}
    config = BatteryConfig(raw).with_windows(active=False, windows=[window])
    assert (config.is_active, config.windows, config.max_charging_power) == (False, [window], 9000)
    assert config.raw["forecastBasedBatteryCharging"] == {"isActive": True}



def test_overlaps():
    night = ChargingWindow.build("01:00", "07:00", 0, ["Wednesday"])
    assert ChargingWindow.build("03:00", "05:00", 2000, ["Wednesday"]).overlaps(night)
    assert not ChargingWindow.build("07:00", "08:00", 2000, ["Wednesday"]).overlaps(night)
    assert not ChargingWindow.build("03:00", "05:00", 2000, ["Thursday"]).overlaps(night)


def test_unknown_window_fields_are_kept():
    raw = {
        "isNominalChargingPower": True,
        "chargingPower": 5000,
        "timestampStartLocal": "13:00:00",
        "timestampEndLocal": "15:00:00",
        "validDays": ["Monday"],
        "futureField": 7,
    }
    window = ChargingWindow.from_api(raw)
    assert window.power is None
    assert window.to_api() == {
        "futureField": 7,
        "isNominalChargingPower": True,
        "chargingPower": 5000,
        "timestampStartLocal": "13:00",
        "timestampEndLocal": "15:00",
        "validDays": ["Monday"],
    }
