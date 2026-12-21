# Stage 1 acceptance tests

These tests are written from the stage 1 requirements, not from the product code.
They use only HTTP, so they run against any build of the service.

## Run

From WSL, with Docker working:

```
bash stage-1/tests/run_tests.sh
```

The script builds `stage-1/` as the graders do and starts it with 2 vCPU and 3 GiB.
It also sets `EXPOSURE_URL` and `EXPOSURE_RESTART_CMD` (a SIGKILL restart of that container) and runs pytest.
It uses its own container and a free port, so it does not touch the harness's.
Extra arguments go to pytest, for example `-k test_05` or `-m "not volume"`.
`STAGE_DIR` builds another folder, for example a `git archive` of one commit.

Against a service that is already running: set `EXPOSURE_URL` and `EXPOSURE_RESTART_CMD`, then run `python -m pytest` in this folder.

## Files and the requirement behind each

| File | Requirement |
| --- | --- |
| `test_01_contract.py` | Sections 4 and 5: health, the error envelope, 401 and 403, the order of checks, reset |
| `test_02_validation.py` | Sections 3, 4, 6, 7, 8, 10: versions, names, ids, ranges, bounds, unnamed fields, malformed bodies |
| `test_03_time.py` | Section 3: `day`, `stale_time`, windows as day mod 7, exact integers |
| `test_04_data.py` | Sections 5 to 9 and 11: releases, advisories, scans, changes, tokens, exposures, paging, summary |
| `test_05_plans.py` | Section 10 and rules 3 and 4 of section 1 |
| `test_06_idempotency.py` | Section 12: keys, replays, reuse, scope, refusals |
| `test_07_durability.py` | Sections 2, 12, 13: SIGKILL restarts, export and import |
| `test_08_concurrency.py` | Sections 1, 2, 12: 50 requests in flight, races on one name, one key |
| `test_09_model.py` | Randomised quarters checked day by day against `model.py` |
| `test_10_scale_and_quality.py` | Section 2 volume, and the loss of the plans against the section 14 policy |

`model.py` is an independent model of the rules.
`sim.py` generates seeded quarters and plays them.
`measure_loss.py` plays quarters against a running service and against the plain section 14 policy and prints both losses.

## Measuring plans

```
python measure_loss.py --base-url http://127.0.0.1:PORT --seeds 701,702,703
```

Loss is the sum over days of the weights of the exposures that hold once the day's plan is carried out.
A ratio below 1 means the service plans better than the plain policy.
Measure on seeds that were not used while tuning.
