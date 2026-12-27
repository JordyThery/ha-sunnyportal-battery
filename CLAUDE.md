# Sunny Portal Battery: instructions for Claude

A Home Assistant custom integration (Python), not one of the Mac apps: it doesn’t use JTKit. The general way of working in JTKit’s CLAUDE.md still applies.

## What it is

Sets the Sunny Home Manager 2.0’s time-controlled battery charging windows in Sunny Portal powered by ennexOS, from Home Assistant: charge the battery tonight, hold it tonight (a 0 W window), cancel, clear all, a switch for the feature, the overnight power and sensors. It uses Sunny Portal’s own web API, which SMA doesn’t publish.

## How to work on it

- Jordy is not a programmer: explain changes in plain language, in small steps, and wait for his go before starting a planned feature.
- After merging into main, push main to origin straight away (keep GitHub in sync).
- Docs move with code, in the same commit: README (what it does, changes to your system, network use, where data is stored) and `services.yaml` with the `services` texts in `strings.json` and `translations/en.json` (keep those two files identical).
- Wording: concise and professional, American spelling, curly apostrophes in prose (doesn’t, can’t).

## Layout

- `custom_components/sunnyportal_battery/`
  - `api.py`: the SMA ID sign-in (PKCE, as the Sunny Portal web app does it) and the three calls: `GET /navigation` (systems), `GET /plants/{id}/energymanagement` (read), `PUT /plants/{id}/energymanagement/batteryConfig` (write). No Home Assistant imports.
  - `model.py`: charging windows, the PUT body, and which night “tonight” is. No Home Assistant imports.
  - `coordinator.py`: reads every 15 minutes, every write, and the one-night window (stored in `.storage/sunnyportal_battery.<entry id>`, removed one minute after it ends, also after a restart). A night is stored before its write; when the write fails it stays as unconfirmed (with the night it replaces in `previous`) until a read shows its windows, or a read more than 30 minutes later doesn’t. Never drop it earlier, also not on cancel: Sunny Portal can save a failed write minutes later, and those windows would repeat every week.
  - `__init__.py` (services), `config_flow.py` (sign-in, system choice, re-authentication, options), entity platforms `switch`, `sensor`, `button`, `number`, and `brand/` (the icon, shown from Home Assistant 2026.3).
- `tests/`: the sign-in and window rules against a local fake of SMA ID and Sunny Portal, without Home Assistant.
- `tests_ha/`: the integration inside Home Assistant (`pytest-homeassistant-custom-component`) with an in-memory fake portal.
- `docs/icon.svg` is the icon’s source; `docs/icon.png` (1024) and `brand/icon.png` (256), `brand/icon@2x.png` (512) are rendered from it.

## Verified API behavior (2026-12-01, against Jordy’s system)

- A write sends all three sections of `batteryManagementConfiguration` (`priorityBasedBatteryCharging`, `timeframeBasedBatteryCharging`, `forecastBasedBatteryCharging`); the other two are sent back exactly as read. `maxChargingPower` is read only.
- A window is `{isNominalChargingPower, chargingPower, timestampStartLocal, timestampEndLocal, validDays}`. The web app writes `"01:00"`; a read returns `"01:00:00"`. Compare windows only after normalizing (`normalize_time`).
- The portal’s form offers times in 5-minute steps from 00:00 to 24:00, weekdays as `Monday` … `Sunday`, and accepts 0 W.
- The Home Manager picks up a change within a minute while `isActive` is true, also in the middle of a window (33 to 41 seconds, 2026-12-27). It does **not** pick up `isActive: false`: it keeps running the last windows it got, also ones that hadn’t started yet. So never switch off in one write: `_switch_off` in `coordinator.py` writes `parting_window` first and switches off five minutes later (`parting` in the store, with the windows to put back). While that runs, `_view` shows the configuration as it will be.
- Sunny Portal Classic is not supported (different site and API).

## Rules

- **Only time-controlled charging changes.** Never change forecast-based or prioritized charging, peak load shaving or the optimization target, and never write the inverter’s own parameters from here.
- **One plan at a time.** A plan is a night or today’s daytime hold (`kind` in the stored `pending`, none means night). While one is in effect the other is refused, never replaced.
- **Leave Jordy’s own windows alone.** The one-time buttons add and remove only the window they created; a window with the same slot that they didn’t create is refused, not overwritten. With time-controlled charging off, a night is also refused when one of his own windows would run before the cleanup (there is one on/off flag for all windows).
- **No real identifiers in the repo.** No SMA ID, password, plant ID, serial or hostname of Jordy’s system in code, tests, docs or commit messages; tests use made-up values (the plant ID in tests is fictional).
- **Live tests** on Jordy’s system only with his go, at most 4000 W, and always back to the state before the test (check in Sunny Portal itself). Never type his passwords: he signs in himself.
- No new third-party dependencies (the manifest has no requirements; `aiohttp` comes with Home Assistant) without asking Jordy.

## Testing

```sh
pip install pytest-homeassistant-custom-component
pytest                                                                     # tests_ha
pytest -c /dev/null --rootdir . -p no:homeassistant -p no:socket tests     # tests
```

No real network in either. If every `tests_ha` test errors before it starts, a package is newer than Home Assistant’s own version list allows: run the second install line from `validate.yml`.

GitHub Actions runs both, plus HACS validation and hassfest (`.github/workflows/validate.yml`).

## Releasing

1. Bump `version` in `manifest.json`.
2. Add the version’s entry to CHANGELOG.md (`## X.Y.Z — YYYY-MM-DD`, end-user bullets).
3. Update the README if what it says changed.
4. After Jordy approves the notes, tag `vX.Y.Z` and create the GitHub release with the notes. HACS offers the latest releases. Release notes (CHANGELOG entries and GitHub release notes) are for the end user: professional and concise, saying what changed for them, and never mentioning tests, reviews, AI tools or how a problem was found.
5. Website: follow ../jordythery.be/CLAUDE.md, section “When an app is released”, if the integration is listed there.
