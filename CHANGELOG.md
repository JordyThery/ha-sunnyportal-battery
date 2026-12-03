# Changelog

## 0.2.3 — 2026-12-03

- When Sunny Portal fails to answer a read, the buttons and switches try once more before giving up, and show a clear Sunny Portal error instead of an unexpected error.

## 0.2.2 — 2026-12-03

- More reliable when Sunny Portal is slow or reports an error: a change that Sunny Portal saved despite the error now counts as done, requests give up after a minute instead of waiting several, and **Cancel tonight** no longer needs Sunny Portal when the windows are already gone.

## 0.2.1 — 2026-12-02

- **Tonight** now reads *Off*, *Charge* or *Hold*, and shows the night’s start, end, power and day as attributes for dashboards and automations.

## 0.2.0 — 2026-12-02

- **Charge** and **Hold battery tonight** now set the night as one-hour windows. **Cancel tonight** during the night takes effect at the next full hour instead of at the end of the night, so an automation can end the night early, for example once the battery is full or the car has stopped charging.
- The buttons no longer add anything if one of your own windows overlaps tonight.

## 0.1.1 — 2026-12-01

- **Charge and Hold battery tonight** now remove their window again after the night, and **Cancel tonight** removes it straight away. In 0.1.0 a window set by these buttons stayed in Sunny Portal and repeated every week until it was cleared.

## 0.1.0 — 2026-12-01

- First release. Sign in with your SMA ID and set the Sunny Home Manager’s time-controlled battery charging from Home Assistant: **Charge battery tonight**, **Hold battery tonight**, **Cancel tonight** and **Clear all charging windows**, a switch for the feature, the overnight charging power, and sensors for the windows and tonight’s plan.
- Services to add or replace charging windows from automations and scripts.
