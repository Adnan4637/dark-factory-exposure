# Exposure, stage 3

Build and start the service from this folder:

```sh
docker build -t exposure-stage-3 . && docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage-3
```

The service answers `GET /health` with `200` once it is ready.
The operations dashboard is at `/dashboard`; open it with the ops token.
It needs no network at run time, and the dashboard loads nothing from another host.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `PORT` | `8080` | The port the service listens on |
| `DATA_DIR` | `/data` | Where the journal lives; it survives a container restart |
| `EXPOSURE_POLICY` | unset | `starting` plans with the starting policy of stage 3, to measure the default planner against |

## How it works

The service is one Go binary with no dependencies outside the standard library.

- `internal/rules` holds the spec's arithmetic: the four ecosystems' versions, ranges, names, fix-by days and weights.
  Each version is kept as written beside a byte key that sorts in its ecosystem's order; two versions are the same version when their keys are equal.
- `internal/fleet` is the domain: deployments, releases and what they require, advisories, exposures and the packages that bring them in, yanks, freezes and plans, with no I/O.
  Each deployment keeps its settings and scans at the end of every day they changed, and each exposure it had as a span of days, so reads `as_of` an earlier day look up what stood then.
  Plans check rule 3 on each deployment's upgrades together; a search that mends broken requirements one at a time finds the sets of upgrades rule 4 asks about.
- `internal/service` runs each request in the order of spec §4 under one lock, keeps the answers retries need, and journals every request that reached the state.
- `internal/journal` appends one JSON line per such request and syncs it to disk before the service answers, so every answer survives a crash.
- `internal/api` maps HTTP onto the service.
- `internal/dashboard` serves the dashboard page, its script, its stylesheet and its fonts (DM Sans and Bricolage Grotesque, both under the SIL Open Font License, licences beside them).

On start the service replays its journal.
`GET /_test/export` returns the journal with a digest, and `POST /_test/import` replays such a document into a fresh state before it replaces anything.
Import also takes the stage-1 and stage-2 services' exports: their journals have the same shape, a stage-1 package is `plain`, their releases require nothing, and their stored answers are repeated as they were.
Those services kept no past, so after such an import `as_of` starts at the last day the document records.

## Checks

```sh
go vet ./... && go test ./...
```
