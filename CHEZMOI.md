# chezmoi fork notes

Fork of `ReneNulschDE/mbapi2020` kept by `pjrml`. Purpose: a **read-only** view of one car in Home Assistant
(charging, battery, ranges, fuel, locks, doors/windows, tyres, location), installed from our own tags.

## Policy

- Branch `master` mirrors upstream tags (fast-forward only). Branch `chezmoi` = upstream tag + our patches.
- Our releases are tagged `v<upstream>-chezmoi.<n>` from `chezmoi`, with a GitHub release that carries
  `mbapi2020.zip` (`hacs.json` sets `zip_release`, a tag alone is not installable).
- Install (owner decision 2026-12-22): manual copy, no Marketplace / HACS (a custom repository there needs a
  GitHub account connected inside HA). Download the release `mbapi2020.zip`, check its sha256, unzip to
  `/config/custom_components/mbapi2020/`, restart Core. Build the asset with
  `git archive --format=zip -o mbapi2020.zip <tag>:custom_components/mbapi2020`.
- Upstream sync: fetch the new upstream tag, review the diff, fast-forward `master`, rebase `chezmoi`, run the
  tests, tag.
- The account used is a dedicated Mercedes me account invited to the car, **no PIN stored in HA**.
- Keep the option `save_files` off (it writes unredacted messages, location included, to disk).

## Review of upstream v0.46.1 (2026-12-22)

No backdoor, telemetry, disabled TLS verification, `eval`/`exec`, `pickle` or `subprocess` in the integration.
Outbound hosts (Europe): `id.mercedes-benz.com`, `bff/widget/websocket.emea-prod.mobilesdk.mercedes-benz.com`,
and `itunes.apple.com` (app version string only, when the Mercedes config demands an app update).
Password and tokens are stored in the HA config entry in clear text (normal HA storage; in backups too).
`manifest.json` says 0.47.0 at upstream tag v0.46.1 (premature bump upstream); on `chezmoi` we set it to our
release version (`0.46.1-chezmoi.1`) in the commit that gets tagged.

### Findings

Status: `fixed` = patched on `chezmoi` with a test; `open` = not patched yet; `noted` = accepted, no patch.

| ID | Severity | Where | Defect | Status |
|---|---|---|---|---|
| S1 | high | `services.py`, `const.py` platforms, `client.py` `execute_car_command`, `webapi.py` send route | Car commands work without a PIN (lock, engine stop, horn/lights, preclimate, close windows, charge config, send route) and cannot be switched off | fixed |
| S2 | medium | `webapi.py` request error log | Full VIN in the request URL logged at ERROR | fixed |
| S3 | low | `oauth.py` login result log, `diagnostics.py` (`excluded_cars`) | Unexpected login result logged whole; `excluded_cars` (VINs) not redacted in diagnostics | fixed |
| S4 | low | `.github/workflows` | Unpinned actions, no `permissions` block | open |
| B1 | high | `oauth.py` `async_refresh_access_token`, `websocket.py`, `coordinator.py` | A rejected refresh token is swallowed and retried forever (every ~120 s / 180 s); reauth never starts | fixed |
| B2 | high | `websocket.py` `_start_websocket_handler` | No delay before reconnecting after a server-side close: tight handshake loop | fixed |
| B3 | high | `webapi.py` `_request`, `__init__.py` setup | A 4xx (429/401) at start-up returns the error JSON as data: "no cars" -> permanent `ConfigEntryError`; same flaw drops command capabilities | fixed |
| B4 | high | `lock.py`, `binary_sensor.py`, `client.py` | Missing/invalid value becomes 0: lock shows "unlocked", windows "open", charge flap "open" | fixed |
| B5 | medium | `websocket.py` 429 handling | Re-login and reload safeguards live on an instance replaced by each reload; a long block can repeat password logins (lockout risk) | fixed |
| B6 | medium | `client.py` geofencing poll, `coordinator.py` | An error dict from the geofencing endpoint raises `KeyError` on every poll: all entities unavailable | fixed |
| B7 | medium | `charging_transactions.py`, `coordinator.py` | Temporary auth / network errors in the charging-sessions poll fail the whole coordinator update (regression from #525) | fixed |
| B8 | medium | `client.py` ignition check | VSU messages give int `4`, code compares with `"4"`: ignition never seen as on | fixed |
| B9 | medium | `client.py`, `vsu_helper.py` end of charge | proto3 omits zeros: Monday (0) and 00:00 (0) keep the previous value, wrong end-of-charge time | fixed |
| B10 | low | `websocket.py` queue handler | protobuf `DecodeError` is not caught: one bad frame stops message processing until reconnect | fixed |
| B11 | medium | `websocket.py` 429 re-login | Any successful handshake resets the re-login attempts, so alternating success / 429 repeats password logins (lockout risk) | fixed (at most one password login per 30 min, `RELOGIN_MIN_INTERVAL`) |
| B12 | medium | `websocket.py` handshake | A handshake 401/403 is retried without limit (10*n^2 s) and never refreshes the token or starts reauth | open |
| B13 | low | `binary_sensor.py` windows | "Windows Closed" is on for airing (3) and running (4) | open |
| B14 | low | `client.py` end of charge | Weekday "not set" (-1) is read as Sunday | open |
| B15 | low | `client.py` geofencing poll | A temporary token error in the poll makes all entities unavailable for one cycle | open |

Behaviour of the `chezmoi` build to know:

- `READ_ONLY = True` in `const.py`: only the sensor, binary_sensor and device_tracker platforms load, no service is
  registered, `Client.execute_car_command` and `WebApi.send_route_to_car` raise. Lock state: `sensor.*_lock` and
  the deck-lid binary sensor. Writes that remain: login, token refresh, legal-consent POSTs and websocket
  acknowledgements.
- Invalid or missing values show as unknown instead of a default (B4): expect more "unknown" states.
- B9: an idle car that sends a VALID 0 for the end of charge would show midnight; check on the real car.
- A 400/401/403 on the `/v1/config` preflight counts as a rejected login (an upstream test requires it): a
  gateway 403 would ask for a new login.
- Tests: `pytest tests/` needs `homeassistant` installed (not in `requirements.txt`); 409 pass on HA 2026.12.3.

Not verified: whether Mercedes enforces the PIN server-side; which commands this car supports.
