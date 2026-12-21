# Exposure, stage 2

Build and start the service from this folder:

```sh
docker build -t exposure-stage-2 . && docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage-2
```

The service answers `GET /health` with `200` once it is ready.
The operations dashboard is at `/dashboard`; open it with the ops token.
It needs no network at run time, and the dashboard loads nothing from another host.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `PORT` | `8080` | The port the service listens on |
| `DATA_DIR` | `/data` | Where the journal lives; it survives a container restart |
| `EXPOSURE_POLICY` | unset | `risk` plans with the slot-sharing risk planner; anything else uses the starting policy of stage 2 |

## How it works

The service is one Go binary with no dependencies outside the standard library.

- `internal/rules` holds the spec's arithmetic: the four ecosystems' versions, ranges, names, fix-by days and weights.
  Each version is kept as written beside a byte key that sorts in its ecosystem's order; two versions are the same version when their keys are equal.
- `internal/fleet` is the domain: deployments, advisories, exposures, yanks, freezes and plans, with no I/O.
- `internal/service` runs each request in the order of spec §4 under one lock, keeps the answers retries need, and journals every request that reached the state.
- `internal/journal` appends one JSON line per such request and syncs it to disk before the service answers, so every answer survives a crash.
- `internal/api` maps HTTP onto the service.
- `internal/dashboard` serves the dashboard page, its script, its stylesheet and its fonts (DM Sans and Bricolage Grotesque, both under the SIL Open Font License, licences beside them).

On start the service replays its journal.
`GET /_test/export` returns the journal with a digest, and `POST /_test/import` replays such a document into a fresh state before it replaces anything.
Import also takes the stage-1 service's export: its journal has the same shape, every package in it is `plain`, and its stored answers are repeated as they were.

## Checks

```sh
go vet ./... && go test ./...
```
