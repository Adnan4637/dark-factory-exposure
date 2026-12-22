# Stage 2 acceptance tests

Written from the stage 1 and stage 2 requirements, not from the code.
They use only HTTP and a browser, and import nothing from the product or from the shipped tests.

## Run

```
bash run_tests.sh [pytest args]
```

Run it inside WSL with Docker working.
It builds `stage-2/` (override with `STAGE_DIR`), starts it with 2 CPUs and 3 GB, and runs pytest.
It also builds and starts the closed `stage-1/` service next to it (override with `PREVIOUS_DIR`, or set it to `none` to skip) for the import checks.
`EXPOSURE_URL`, `EXPOSURE_PREVIOUS_URL` and `EXPOSURE_RESTART_CMD` (a `docker restart --signal KILL`) are set for the tests.
The browser tests need `playwright` with Chromium; set `DASHBOARD_SHOTS=<folder>` to save screenshots at 360, 768 and 1280 px.
Markers: `restarts`, `volume`, `quality`, `browser`, `upgrade`, `legacy`.

## Files and requirements

| File | Requirement behind it |
| --- | --- |
| `test_20_ecosystems.py` | Ecosystems, `plain` by default, `ecosystem` on every record, package order, `?ecosystem=`, each ecosystem's grammar, order and equality of spellings, the 64 character limit, versions kept as written |
| `test_21_plans_slots.py` | Slots (one per package and version outside `plain`), rules 3 and 4 counted in slots, yanked releases never planned, frozen days never planned |
| `test_22_yanks_freezes.py` | `POST /yanks` and `POST /freezes`: roles, bodies, errors, retries, check order, time, restart |
| `test_23_import.py` | `POST /_test/import` of a stage 1 export and of a stage 2 export |
| `test_24_dashboard.py` | `GET /dashboard` in a browser: the test ids, the gate, the first 50 rows, the filter, refresh, house style |
| `test_25_model2.py` | Quarters played day by day against the model, kills, the largest volume, plan loss against the starting policy |
| `test_01_...` to `test_10_...` | The stage 1 checks, run again: stage 1's requirements still apply |

## Support files

- `versions2.py` is my own implementation of the four orders and the tables of equal and ascending spellings.
- `model2.py` is the oracle of stage 1 and stage 2 together, with the starting policy and the rules 3 and 4 check.
- `mirror.py` tells a service and the model the same thing.
- `sim2.py` makes seeded quarters and plays them; `measure_loss2.py` measures plan loss against the starting policy.
- `model.py`, `sim.py` and `measure_loss.py` are the stage 1 oracle, quarter and measurement, kept for the regression.
- `legacy_api.py` and `api.Api(legacy=True)` drop `"ecosystem": "plain"` from answers, so that the stage 1 checks that compare whole records read a stage 2 service.

## Readings chosen (confirmed by Planner)

- An empty `ecosystem` query value is `422`.
- A freeze for an unknown or another team's deployment is `404`, checked after validation, the repeated key and `stale_time`; the tests never put it against `stale_time`.
- A response completed before a stage 1 export is replayed byte for byte, with no `ecosystem` added to it.
- A token that is not the ops token shows `dashboard-error` and no fleet, also after an earlier success.
- `exposures` holds only rows; loading and empty messages sit outside it.
- In `plain` the same version is the identical text.
- The summary figures and `-due` are plain decimal integers.

## Other choices

- The starting policy is read literally: it stops when the plan's slots are taken.
- A plan is checked against rules 3 and 4 only; which closing version it picks is a matter of loss, which is measured, not asserted.
- `ecosystem: null` is not tested, since the text does not say.
