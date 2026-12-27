# Changelog

## 0.4.2 — 2026-12-27

- **Cancel tonight**, **Cancel today** and **Clear all charging windows** now take effect within about a minute, also while a window is running. Until now, the battery stayed held or kept charging until the end of the night or daytime window, also with the shorter blocks of 0.4.1.
- Fixed: windows that had been removed could run again a week later, because the Sunny Home Manager doesn’t notice when time-controlled charging is switched off. The integration now replaces its windows first and switches time-controlled charging off five minutes later. The same goes for the **Time-controlled battery charging** switch.
- A night or daytime window is one window again instead of up to 12 blocks, which leaves room for your own.
- After updating: if you have no windows of your own, press **Clear all charging windows** once, so that the Sunny Home Manager forgets any earlier windows.

## 0.4.1 — 2026-12-27

- **Cancel tonight** and **Cancel today** take effect sooner: the night and the daytime window are now set in blocks of 20 or 30 minutes instead of one hour, so the battery returns to normal operation at the end of the current block.
- With fewer free windows in Sunny Portal, the blocks get longer so they still fit. Adding a window of your own while all 12 are in use now tells you what to do.

## 0.4.0 — 2026-12-27

- **Hold battery today** keeps the battery from charging and discharging during today’s daytime window, for example while an electric car charges during cheap weekend hours. The hold is removed automatically afterwards. The window is 11:00–17:00 by default; you can change it in **Configure**.
- **Cancel today** ends the hold early, and the **Today** sensor shows whether it is on.
- The night and the daytime window can’t be set at the same time: cancel one first, or wait until it has ended.

## 0.3.1 — 2026-12-23

- A night set with **Charge** or **Hold battery tonight** is now also removed in the morning when Sunny Portal reports an error and saves the change only minutes later, even if you pressed **Cancel tonight** in between.
- When a change from **Hold** to **Charge** (or the other way round) doesn’t reach Sunny Portal, the night that was set stays visible in **Tonight** and is still removed in the morning. Pressing the button again works.
- **Charge** and **Hold battery tonight** no longer start your own windows by accident: if time-controlled charging is off and one of your windows would run before the night ends, nothing is added and the message says which window it is.
- The actions are available in automations while Sunny Portal can’t be reached at startup, with a clear error.
- Times without quotes in YAML, such as `start: 22:00`, now work, and an empty list of days means every day.
- **Configure** no longer accepts 24:00 as the start of the night.
- A dropped connection while signing in now reads “Could not reach Sunny Portal” instead of “Unknown error”.

## 0.3.0 — 2026-12-18

- A night set with **Charge** or **Hold battery tonight** is now always removed in the morning, also when the connection to SMA ID drops at that moment, when Sunny Portal saves the change only after answering with an error, or when two actions run at the same time.
- Pressing **Charge** while **Hold** is set (or the other way round) replaces the night in one change. If Sunny Portal refuses it, the night that was set stays.
- After the night, time-controlled charging stays on when you added a window of your own during the night, and stays off when you switched it off.
- **Tonight** reads *Off* while time-controlled charging is switched off, and replacing all windows with **Set windows** ends a night that was set.
- A failed Sunny Portal read no longer makes the buttons, **Tonight** and the charging power unavailable, and a read is tried twice before it counts as failed.
- An SMA ID outage no longer asks you to sign in again; only a rejected password does. Signing in again with an SMA ID that doesn’t have your system is refused.
- The overnight charging power is now set only with the **Overnight charging power** entity; it’s no longer in **Configure**.
- Removing the integration deletes its stored data. Error messages no longer include your system’s ID.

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
