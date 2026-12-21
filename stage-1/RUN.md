# Exposure, stage 1

Build and start the service from this folder:

```sh
docker build -t exposure-stage-1 . && docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage-1
```

The service answers `GET /health` with `200` once it is ready.
It needs no network at run time.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `PORT` | `8080` | The port the service listens on |
| `DATA_DIR` | `/data` | Where the journal lives; it survives a container restart |
| `EXPOSURE_POLICY` | unset | `starting` plans with the policy of spec §14, to measure the default planner against |

## How it works

The service is one Go binary with no dependencies outside the standard library.

- `internal/rules` holds the spec's arithmetic: versions, ranges, names, fix-by days and weights.
- `internal/fleet` is the domain: deployments, advisories, exposures and plans, with no I/O.
- `internal/service` runs each request in the order of spec §4 under one lock, keeps the answers retries need, and journals every request that reached the state.
- `internal/journal` appends one JSON line per such request and syncs it to disk before the service answers, so every answer survives a crash.
- `internal/api` maps HTTP onto the service.

On start the service replays its journal.
`GET /_test/export` returns the journal with a digest, and `POST /_test/import` replays such a document into a fresh state before it replaces anything.

## Checks

```sh
go vet ./... && go test ./...
```
