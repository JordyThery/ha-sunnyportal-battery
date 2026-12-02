<p align="center">
  <img src="docs/icon.png" width="128" alt="Sunny Portal Battery icon">
</p>

# Sunny Portal Battery

*Charge or hold your home battery overnight, from Home Assistant.*

[![Latest release](https://img.shields.io/github/v/release/JordyThery/ha-sunnyportal-battery?label=release)](https://github.com/JordyThery/ha-sunnyportal-battery/releases/latest)
[![HACS: custom repository](https://img.shields.io/badge/HACS-custom-orange)](https://hacs.xyz/docs/faq/custom_repositories)
![Home Assistant 2025.1+](https://img.shields.io/badge/Home%20Assistant-2025.1%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A Home Assistant integration for SMA systems managed by a **Sunny Home Manager 2.0** in Sunny Portal powered by ennexOS. It sets the battery’s time-controlled charging windows, so you can charge the battery at a cheap night tariff, or keep it from emptying into an electric car, without opening Sunny Portal.

## What it does

Sunny Portal’s time-controlled battery charging (Configuration › Energy management › Battery) charges the battery at a set power during a time window: from solar first, from the grid for the rest. A window at 0 W keeps the battery from charging and from discharging. The Sunny Home Manager carries the windows out; this integration sets them.

- **Charge battery tonight:** charging for the coming night (01:00–07:00 by default) at the *Overnight charging power*, set as one-hour windows (01:00–02:00, 02:00–03:00 and so on). They are removed again a minute after the night ends, so they apply to one night only.
- **Hold battery tonight:** the same windows at 0 W. The battery keeps its charge overnight, for example while an electric car charges from the grid.
- **Cancel tonight:** removes the windows one of these buttons added. The Sunny Home Manager finishes a window it has already started, so during the night normal operation resumes at the next full hour.
- **Clear all charging windows:** removes every window and turns time-controlled charging off.
- **Time-controlled battery charging** (switch): turns the feature on or off in Sunny Portal and keeps the windows.
- **Overnight charging power** (number): the power *Charge battery tonight* uses. 4000 W by default, up to the maximum your system allows.
- **Charging windows** (sensor): how many windows are set, with each window in the attributes.
- **Tonight** (sensor): `off`, `charge` or `hold` for the coming night.
- **Services** for automations and scripts: `charge_tonight` (with an optional power), `hold_tonight`, `cancel_tonight`, `clear_windows`, `add_window` and `set_windows`. Times are `HH:MM` in 5-minute steps; a window can’t cross midnight, so split it in two. Up to 12 windows per week.
- **Apple Home:** the buttons and the switch can be added to Apple Home through Home Assistant’s HomeKit Bridge.

“Tonight” is the next night that hasn’t ended yet: pressing at 22:00 on Monday sets Tuesday 01:00–07:00, and so does pressing at 00:30 on Tuesday. Windows you set yourself in Sunny Portal are left alone: if one overlaps tonight, the buttons don’t add anything. With fewer free windows than hours in the night, the windows get longer (two or three hours) so they still fit in Sunny Portal’s 12.

The one-hour windows make it possible to end the night early from an automation, for example *Cancel tonight* once the battery reaches 90% or once the car has stopped charging. The Sunny Home Manager takes a few minutes to pick up a change.

## Requirements

- Home Assistant 2025.1 or later
- An SMA system with a Sunny Home Manager 2.0 and a battery, in [Sunny Portal powered by ennexOS](https://ennexos.sunnyportal.com) (not Sunny Portal Classic)
- The SMA ID you use to sign in to Sunny Portal

## Installation

With HACS: **HACS › ⋮ › Custom repositories**, add `https://github.com/JordyThery/ha-sunnyportal-battery` as an **Integration**, download **Sunny Portal Battery** and restart Home Assistant.

By hand: copy `custom_components/sunnyportal_battery` into the `custom_components` folder of your Home Assistant configuration and restart Home Assistant.

Then go to **Settings › Devices & services › Add integration › Sunny Portal Battery** and sign in with your SMA ID. If your SMA ID has several systems, choose one. The overnight start, end and default power are in the integration’s **Configure** options.

## Changes to your system

The integration changes only Sunny Portal’s time-controlled battery charging, and only when you press a button, use the switch or the number, or call a service. Forecast-based and prioritized battery charging, peak load shaving and the optimization target are sent back as they were. It never changes your inverter’s own parameters.

## Network use

- SMA ID (`login.sma.energy`), to sign in.
- Sunny Portal’s web API (`uiapi.sunnyportal.com`), to read and change the battery settings: a read every 15 minutes, and a write when you change something.

This is the same web API the Sunny Portal website uses. SMA doesn’t publish it, so a change on SMA’s side can stop the integration from working until it is updated.

## Where data is stored

- Your SMA ID and password in Home Assistant’s configuration entry, like any other integration’s sign-in.
- The overnight charging power and the windows *Charge* or *Hold battery tonight* added, in Home Assistant’s `.storage`, so they are still removed on time after a restart.

## Development

```sh
pip install pytest-homeassistant-custom-component
pytest                                                                        # the integration in Home Assistant
pytest -c /dev/null --rootdir . -p no:homeassistant -p no:socket tests        # the sign-in and the window rules
```

The tests make no network calls: Sunny Portal and SMA ID are replaced by local fakes.

## Credits

The SMA ID sign-in follows [SMA-ennexOS-cloud](https://github.com/MauroDruwel/SMA-ennexOS-cloud) by Mauro Druwel (MIT).

## Support

If Sunny Portal Battery saves you time, you can [buy me a coffee](https://buymeacoffee.com/jordythery). ☕️

## Disclaimer

This integration is provided as-is, without warranty of any kind. Use it at your own risk. This is a personal project. It is not affiliated with or endorsed by my employer, SMA or Home Assistant. Issues and pull requests are appreciated. Support is best-effort.

## License

[MIT](LICENSE)
