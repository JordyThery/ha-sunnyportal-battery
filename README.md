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

- **Charge battery tonight:** charging for the coming night (01:00–07:00 by default) at the *Overnight charging power*, set as one window. It is removed again a minute after the night ends, so it applies to one night only.
- **Hold battery tonight:** the same window at 0 W. The battery keeps its charge overnight, for example while an electric car charges from the grid.
- **Hold battery today:** a 0 W window for today’s daytime hours (11:00–17:00 by default), for example while an electric car charges during cheap weekend hours. It is removed again a minute after it ends. While the battery is held it doesn’t store solar power either.
- **Cancel tonight** and **Cancel today:** remove the window these buttons added, also while it is running. Normal operation resumes within about a minute.
- **Clear all charging windows:** removes every window and turns time-controlled charging off.
- **Time-controlled battery charging** (switch): turns the feature on or off in Sunny Portal and keeps the windows.
- **Overnight charging power** (number): the power *Charge battery tonight* uses. 4000 W by default, up to the maximum your system allows.
- **Charging windows** (sensor): how many windows are set, with each window in the attributes.
- **Tonight** (sensor): *Off*, *Charge* or *Hold* for the coming night (`off`, `charge`, `hold` in automations), with the start, end, power and day in the attributes. It reads *Off* while time-controlled charging is switched off, and stays available when a Sunny Portal read fails.
- **Today** (sensor): *Off* or *Hold* for today’s daytime window, with the same attributes.
- **Services** for automations and scripts: `charge_tonight` (with an optional power), `hold_tonight`, `cancel_tonight`, `hold_today`, `cancel_today`, `clear_windows`, `add_window` and `set_windows`. Times are `HH:MM` in 5-minute steps, in quotes in YAML; a window can’t cross midnight, so split it in two. Up to 12 windows per week.
- **Apple Home:** the buttons and the switch can be added to Apple Home through Home Assistant’s HomeKit Bridge.

Pressing *Charge* while *Hold* is set (or the other way round) replaces the night in one change: if Sunny Portal refuses it, the night that was set stays. Sunny Portal sometimes reports an error and still saves the change minutes later; *Tonight* then follows at the next read, and the windows are removed in the morning as usual. After the night, time-controlled charging goes back to how it was before, unless you switched it off during the night or added a window of your own.

“Tonight” is the next night that hasn’t ended yet: pressing at 22:00 on Monday sets Tuesday 01:00–07:00, and so does pressing at 00:30 on Tuesday. Windows you set yourself in Sunny Portal are left alone: if one overlaps tonight, the buttons don’t add anything. Sunny Portal has one on/off switch for all windows, so if time-controlled charging is off and one of your own windows would run before the night’s windows are removed, the buttons don’t add anything either and tell you which window it is. “Today” is the current day only: once today’s daytime window has ended, *Hold battery today* adds nothing. The night and the daytime window can’t both be set: while one is set, the buttons for the other refuse and tell you to cancel it first or wait until it has ended.

Sunny Portal allows 12 windows in total. A night or a daytime window takes one of them.

**Switching off takes five minutes.** The Sunny Home Manager doesn’t notice when time-controlled charging is switched off in Sunny Portal: it goes on with the last windows it got, and repeats them every week. So when the last window is removed or the switch is turned off, the integration first replaces the windows with a harmless one (03:00–03:05 at 0 W, three days later) and switches time-controlled charging off five minutes after that, with your own windows put back. During those minutes Sunny Portal shows only the harmless window. Home Assistant already shows time-controlled charging as off. The Sunny Home Manager may keep that harmless window until the next change and hold the battery for those five minutes a week.

You can also end the night early from an automation, for example *Cancel tonight* once the battery reaches 90% or once the car has stopped charging (see [Example automations](#example-automations)).

## Requirements

- Home Assistant 2025.1 or later
- An SMA system with a Sunny Home Manager 2.0 and a battery, in [Sunny Portal powered by ennexOS](https://ennexos.sunnyportal.com) (not Sunny Portal Classic)
- The SMA ID you use to sign in to Sunny Portal

## Installation

With HACS: **HACS › ⋮ › Custom repositories**, add `https://github.com/JordyThery/ha-sunnyportal-battery` as an **Integration**, download **Sunny Portal Battery** and restart Home Assistant.

By hand: copy `custom_components/sunnyportal_battery` into the `custom_components` folder of your Home Assistant configuration and restart Home Assistant.

Then go to **Settings › Devices & services › Add integration › Sunny Portal Battery** and sign in with your SMA ID. If your SMA ID has several systems, choose one. The overnight and daytime start and end are in the integration’s **Configure** options; the charging power is the *Overnight charging power* number.

## Example automations

Two examples of ending the night early. Replace the entity IDs with your own: `sunny_portal_my_home` is the name of your system in Sunny Portal, and the battery level and charger entities come from other integrations (for example your inverter’s and your EV charger’s).

**Stop overnight charging at a battery level.** Add a number helper *Overnight charge target* (50–100%). Once *Charge battery tonight* is set, this cancels it when the battery reaches the target, and also just before 01:00 or after a restart if the battery is already there.

```yaml
alias: Overnight charge – stop at target
mode: single
triggers:
  - trigger: template
    value_template: >-
      {{ states('sensor.inverter_battery_level') | float(0)
         >= states('input_number.overnight_charge_target') | float(100) }}
  - trigger: time
    at: "00:56:00"
  - trigger: homeassistant  # also check after a restart
    event: start
conditions:
  - condition: state
    entity_id: sensor.sunny_portal_my_home_tonight
    state: charge
  - condition: time
    after: "00:55:00"
    before: "07:00:00"
  - condition: template
    value_template: >-
      {{ states('sensor.inverter_battery_level') | float(0)
         >= states('input_number.overnight_charge_target') | float(100) }}
actions:
  - action: button.press
    target:
      entity_id: button.sunny_portal_my_home_cancel_tonight
```

**Charge the car overnight without emptying the battery.** A script holds the battery tonight and then switches the charger to a mode that charges from the grid; a second script ends it and puts the charger back in its previous mode; an automation runs that second script once the car has stopped charging or is unplugged (or in the morning). Add a toggle helper *EV charging tonight* and a text helper *EV previous charging mode*. The charging modes below are those of a Smappee charger; use your charger’s own.

```yaml
# Script: Charge EV tonight (script.charge_ev_tonight)
alias: Charge EV tonight
mode: single
sequence:
  # Hold first: if Sunny Portal fails, the script stops before the charger is changed.
  - action: button.press
    target:
      entity_id: button.sunny_portal_my_home_hold_battery_tonight
  - action: input_text.set_value
    target:
      entity_id: input_text.ev_previous_charging_mode
    data:
      value: "{{ states('select.ev_charger_charging_mode') }}"
  - if:
      - condition: template
        value_template: "{{ not is_state('select.ev_charger_charging_mode', 'standard') }}"
    then:
      - action: select.select_option
        target:
          entity_id: select.ev_charger_charging_mode
        data:
          option: standard
  - action: input_boolean.turn_on
    target:
      entity_id: input_boolean.ev_charging_tonight
```

```yaml
# Script: Stop EV tonight (script.stop_ev_tonight)
alias: Stop EV tonight
mode: single
sequence:
  - if:
      - condition: state
        entity_id: sensor.sunny_portal_my_home_tonight
        state: hold
    then:
      - action: button.press
        continue_on_error: true  # still restore the charger if Sunny Portal doesn’t answer
        target:
          entity_id: button.sunny_portal_my_home_cancel_tonight
  - if:
      - condition: template
        value_template: >-
          {{ states('input_text.ev_previous_charging_mode') in ['standard', 'smart', 'solar']
             and states('input_text.ev_previous_charging_mode') != states('select.ev_charger_charging_mode') }}
    then:
      - action: select.select_option
        target:
          entity_id: select.ev_charger_charging_mode
        data:
          option: "{{ states('input_text.ev_previous_charging_mode') }}"
  - action: input_boolean.turn_off
    target:
      entity_id: input_boolean.ev_charging_tonight
```

```yaml
# Automation: EV tonight – end
alias: EV tonight – end
mode: single
triggers:
  - trigger: numeric_state
    entity_id: sensor.ev_charger_power
    below: 100
    for:
      minutes: 10
    id: car_done
  - trigger: state  # unplugged: use your charger’s “car connected” sensor
    entity_id: binary_sensor.ev_charger_car_connected
    to: "off"
    for:
      minutes: 2
    id: unplugged
  - trigger: time
    at: "07:05:00"
    id: morning
conditions:
  - condition: state
    entity_id: input_boolean.ev_charging_tonight
    state: "on"
  - condition: or
    conditions:
      - condition: trigger
        id: morning
      - condition: time
        after: "01:00:00"
        before: "07:00:00"
actions:
  - action: script.stop_ev_tonight
```

The hold ends within about a minute.

**Charge the car during cheap weekend hours.** The same idea by day, for a tariff with cheap daytime hours: *Hold battery today* instead of *Hold battery tonight*. Set the daytime window in the integration’s **Configure** options and give your charger’s own schedule the same hours. Add a toggle helper *EV charging today*; the text helper is the one from the night example. Change the days and times below to your tariff’s.

```yaml
# Script: Charge EV today (script.charge_ev_today)
alias: Charge EV today
mode: single
sequence:
  - if:
      - condition: not
        conditions:
          - condition: time
            weekday: [sat, sun]
            after: "07:05:00"
            before: "17:00:00"
    then:
      - stop: Only on Saturday and Sunday, between 07:05 and 17:00
        error: true
  - action: button.press
    target:
      entity_id: button.sunny_portal_my_home_hold_battery_today
  - if:
      - condition: state
        entity_id: input_boolean.ev_charging_today
        state: "off"
    then:
      - action: input_text.set_value
        target:
          entity_id: input_text.ev_previous_charging_mode
        data:
          value: "{{ states('select.ev_charger_charging_mode') }}"
  - action: input_boolean.turn_on
    target:
      entity_id: input_boolean.ev_charging_today
  - action: select.select_option
    target:
      entity_id: select.ev_charger_charging_mode
    data:
      option: standard
```

```yaml
# Script: Stop EV today (script.stop_ev_today)
alias: Stop EV today
mode: single
sequence:
  - if:
      - condition: state
        entity_id: sensor.sunny_portal_my_home_today
        state: hold
    then:
      - action: button.press
        continue_on_error: true  # still restore the charger if Sunny Portal doesn’t answer
        target:
          entity_id: button.sunny_portal_my_home_cancel_today
  - if:
      - condition: template
        value_template: >-
          {{ states('input_text.ev_previous_charging_mode') in ['standard', 'smart', 'solar']
             and states('input_text.ev_previous_charging_mode') != states('select.ev_charger_charging_mode') }}
    then:
      - action: select.select_option
        target:
          entity_id: select.ev_charger_charging_mode
        data:
          option: "{{ states('input_text.ev_previous_charging_mode') }}"
  - action: input_boolean.turn_off
    target:
      entity_id: input_boolean.ev_charging_today
```

```yaml
# Automation: EV today – end
alias: EV today – end
mode: single
triggers:
  - trigger: numeric_state
    entity_id: sensor.ev_charger_power
    below: 100
    for:
      minutes: 10
    id: car_done
  - trigger: state  # unplugged: use your charger’s “car connected” sensor
    entity_id: binary_sensor.ev_charger_car_connected
    to: "off"
    for:
      minutes: 2
    id: unplugged
  - trigger: time
    at: "17:05:00"
    id: end
  - trigger: homeassistant  # Home Assistant was off at 17:05
    event: start
    id: start
conditions:
  - condition: state
    entity_id: input_boolean.ev_charging_today
    state: "on"
  - condition: or
    conditions:
      - condition: trigger
        id: end
      - condition: and
        conditions:
          - condition: trigger
            id: [car_done, unplugged]
          - condition: time
            after: "13:00:00"  # the start of the daytime window
            before: "17:00:00"
      - condition: and
        conditions:
          - condition: trigger
            id: start
          - condition: not
            conditions:
              - condition: time
                weekday: [sat, sun]
                after: "07:05:00"
                before: "17:05:00"
actions:
  - action: script.stop_ev_today
```

If you use both, *Charge EV tonight* pressed on a weekend morning would let the charger’s daytime schedule start the car that same afternoon, without the battery being held. Switch the charger to its scheduled mode only after 17:00 in that case.

**Switches that show what’s on tonight.** Buttons and scripts have no state, so a dashboard or Apple Home can’t show whether one is on. Template switches can: each one is on when its mode is set for tonight, and switching one on first ends Charge EV tonight if that was on. You can also create them in the UI as *Template › Switch* helpers.

```yaml
template:
  - switch:
      - name: Charge battery tonight
        state: "{{ is_state('sensor.sunny_portal_my_home_tonight', 'charge') }}"
        turn_on:
          - if:
              - condition: state
                entity_id: input_boolean.ev_charging_tonight
                state: "on"
            then:
              - action: script.stop_ev_tonight
          - action: button.press
            target:
              entity_id: button.sunny_portal_my_home_charge_battery_tonight
        turn_off:
          - action: button.press
            target:
              entity_id: button.sunny_portal_my_home_cancel_tonight
      - name: Hold battery tonight
        state: >-
          {{ is_state('sensor.sunny_portal_my_home_tonight', 'hold')
             and is_state('input_boolean.ev_charging_tonight', 'off') }}
        turn_on:
          - if:
              - condition: state
                entity_id: input_boolean.ev_charging_tonight
                state: "on"
            then:
              - action: script.stop_ev_tonight
          - action: button.press
            target:
              entity_id: button.sunny_portal_my_home_hold_battery_tonight
        turn_off:
          - action: button.press
            target:
              entity_id: button.sunny_portal_my_home_cancel_tonight
      - name: Charge EV tonight
        state: "{{ is_state('input_boolean.ev_charging_tonight', 'on') }}"
        turn_on:
          - action: script.charge_ev_tonight
        turn_off:
          - action: script.stop_ev_tonight
```

**Back to normal, whatever is set.** A *Cancel tonight* script that also ends Charge EV tonight:

```yaml
# Script: Cancel tonight (script.cancel_tonight_all)
alias: Cancel tonight
mode: single
sequence:
  - if:
      - condition: state
        entity_id: input_boolean.ev_charging_tonight
        state: "on"
    then:
      - action: script.stop_ev_tonight
        continue_on_error: true
  - action: button.press
    target:
      entity_id: button.sunny_portal_my_home_cancel_tonight
```

## Changes to your system

The integration changes only Sunny Portal’s time-controlled battery charging, and only when you press a button, use the switch or call a service. Forecast-based and prioritized battery charging, peak load shaving and the optimization target are sent back as they were. It never changes your inverter’s own parameters.

## Network use

- SMA ID (`login.sma.energy`), to sign in.
- Sunny Portal’s web API (`uiapi.sunnyportal.com`), to read and change the battery settings: a read every 15 minutes, and a write when you change something.

This is the same web API the Sunny Portal website uses. SMA doesn’t publish it, so a change on SMA’s side can stop the integration from working until it is updated.

## Where data is stored

- Your SMA ID and password in Home Assistant’s configuration entry, like any other integration’s sign-in.
- The overnight charging power and the windows *Charge battery tonight*, *Hold battery tonight* or *Hold battery today* added, in Home Assistant’s `.storage`, so they are still removed on time after a restart. While time-controlled charging is being switched off, your own windows are kept there too until they are put back. Removing the integration deletes this file; press **Cancel tonight** or **Cancel today** first and wait five minutes, or the windows that are set stay in Sunny Portal and repeat every week until you remove it there.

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
