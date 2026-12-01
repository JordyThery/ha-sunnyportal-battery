# Sunny Portal Battery for Home Assistant

Control the **battery charging time windows** of a Sunny Home Manager 2.0 system in
[Sunny Portal powered by ennexOS](https://ennexos.sunnyportal.com) from Home Assistant, without
opening the SMA portal.

Sunny Portal's time-controlled battery charging (Configuration > Energy management > Battery)
charges the battery at a fixed power during a time window, from PV first and from the grid for the
rest. A window at 0 W keeps the battery from both charging and discharging. Up to 12 windows per
week are supported.

> Unofficial. This integration uses the same web API as the Sunny Portal web app and can break if
> SMA changes it.

## Entities

| Entity | What it does |
|---|---|
| **Charge battery tonight** (button) | Adds a window for the coming night (default 01:00–07:00) at the *Overnight charging power*, then removes it again after the window ends. |
| **Hold battery tonight** (button) | Same window at 0 W: the battery neither charges nor discharges overnight, e.g. while an EV charges. |
| **Cancel tonight** (button) | Removes the window added by one of the buttons above. |
| **Clear all charging windows** (button) | Removes every window and turns time-controlled charging off. |
| **Time-controlled battery charging** (switch) | Turns the feature on or off in Sunny Portal, keeping the windows. |
| **Overnight charging power** (number) | Power used by *Charge battery tonight*. Default 4000 W. |
| **Charging windows** (sensor) | Number of windows; the windows are in the attributes. |
| **Tonight** (sensor) | `off`, `charge` or `hold` for the coming night. |

"Tonight" means the next occurrence of the window that has not ended yet: pressing at 22:00 on
Monday targets Tuesday 01:00–07:00; pressing at 00:30 on Tuesday also targets Tuesday.
Windows you created yourself in Sunny Portal are left alone.

All buttons and the switch can be exposed to Apple Home through the HomeKit Bridge integration.

## Services

`sunnyportal_battery.charge_tonight` (optional `power`), `hold_tonight`, `cancel_tonight`,
`clear_windows`, `add_window` (`start`, `end`, `power`, `days`) and `set_windows` (`windows`: a list
of `{start, end, power, days}`). Times are `HH:MM` in 5-minute steps; a window cannot cross
midnight (split it in two). Omit `power` for the battery's nominal charging power.

## Installation

Copy `custom_components/sunnyportal_battery` into your Home Assistant `config/custom_components`
folder (or add this repository to HACS as a custom repository) and restart Home Assistant. Then go to
Settings > Devices & services > Add integration > **Sunny Portal Battery** and sign in with your
SMA ID. The overnight start, end and default power are in the integration's options.

## Credits

The SMA ID login follows the approach of
[MauroDruwel/SMA-ennexOS-cloud](https://github.com/MauroDruwel/SMA-ennexOS-cloud) (MIT).

## Development

```sh
pytest -c /dev/null tests                          # client and window logic, no Home Assistant needed
pip install pytest-homeassistant-custom-component
pytest                                             # Home Assistant integration tests (tests_ha)
```
