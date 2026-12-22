# Stage 3 acceptance tests

Written from the stage 1, 2 and 3 specs, not from the service.
Run inside WSL with Docker: `bash stage-3/tests/run_tests.sh [pytest args]`.
It builds `stage-3` as the graders do, starts it, and also builds the closed stage-1 and stage-2 services as the "previous" ones for the import checks.
Give each concurrent run its own `CONTAINER` and `IMAGE_TAG`.

New files for stage 3:

- `test_30_requires.py`: the `requires` list on a release (shape, limits, names, ranges in the ecosystem's order, record, order of checks, replays, restarts).
- `test_31_via.py`: `via` on every exposure (chains, diamonds, cycles, edges that do not hold, spellings, ecosystems, scans) and random graphs against the model.
- `test_32_plans_requirements.py`: rule 3 (requirements of and on upgraded packages) and rule 4 (sets of upgrades), the spec's worked example, yanks, freezes, windows and slot sharing inside sets.
- `test_33_as_of.py`: `as_of` on `/exposures`, `/summary` and `/deployments/{id}` (argument, scoping, each day of a history, stability, kills).
- `test_34_import3.py`: a stage-2 export imported into stage 3 (replays, no added fields, `as_of` floor), the same floor after a stage-1 import, and the service's own export with its whole past.
- `test_35_model3.py`, `sim3.py`, `model3.py`: quarters whose releases require each other, bundle waves with the `shared` and `staggered` profiles, every answer and every past day against the model, and plan loss against the stage-3 starting policy.
- `measure_loss3.py`: the loss numbers (`--profiles standard,shared,staggered`, `--small`).

The stage 1 and stage 2 files run again against the stage 3 service through a client that drops what later stages added (`api.scrub`).

Readings used (confirmed by Planner): the release record echoes `requires` as sent, compared without regard to order; a requirement on a package the deployment does not run does not hold; the `as_of` floor applies after a stage-1 and a stage-2 import; ties among the smallest sets are not tested.
