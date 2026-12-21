# mCs - Dark Factory Hackathon

Team: mCs.
Track: `exposure`.

This repository holds a software factory made of four coding agents, and the service that the factory builds.
The agents work together in one Band Desktop room.
A person gives them the task once and then only watches.

Status: draft. The submitted run has not started yet, so there are no stage folders and no results.

## How to read this repository

| Path | What it is |
| --- | --- |
| [FACTORY.md](FACTORY.md) | How the factory works, why it is built this way and how to stand it up |
| [mandates/](mandates/) | The standing instructions of each seat |
| `stage-1/` to `stage-4/` | One complete service per finished stage, written by the seats |
| `room.json` | The full Band room of the submitted run |
| `usage.json` | The tokens the seats used, per model |

Each stage folder has a `RUN.md` with the command that builds and starts it.

## Who writes what

Only the seats write code under `stage-1/` to `stage-4/`.
People may change the documents, through a pull request, but never those folders.
