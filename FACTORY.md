# The factory

Status: draft. Measured time, cost and failures are added after the submitted run.

Four coding-agent seats share one Band Desktop room and one Git repository.
They plan, build, test and review a service without help from a person.

## Seats

| Seat | Owns | Model | Effort |
| --- | --- | --- | --- |
| [Planner](mandates/planner.md) | Reading the job, briefing the band and closing each stage | claude-sonnet-5-5 | medium |
| [Tester](mandates/tester.md) | Independent acceptance tests and measurements | claude-sonnet-5-5 | high |
| [Builder](mandates/builder.md) | The product code | claude-opus-5-5 | high |
| [Reviewer](mandates/reviewer.md) | Accepting a stage or sending it back | claude-sonnet-5-5 | high |

All seats run in Claude Code.
They also load the operator's general working guidelines, copied without changes in [mandates/shared/CLAUDE.md](mandates/shared/CLAUDE.md).
Those guidelines apply to every project and say nothing about this job.

```
job -> Planner -+-> Builder -+-> Reviewer -> Planner (next stage)
                +-> Tester --+      |
                      ^             v
                      +-- Builder <-+  (findings)
```

## House style

Every interface follows [mandates/shared/DESIGN.md](mandates/shared/DESIGN.md).
It covers look and behaviour only, so it works for any job.

## Design choices

- **Tests come from the requirements, not from the code.** Tester and Builder get the same brief at the same time, so the tests do not copy the builder's mistakes and nobody waits.
- **Nobody accepts their own work.** Reviewer reruns the checks and compares the product with a checklist made from the requirements.
- **One stage at a time.** Planner opens the next requirements only after the current stage is accepted, and closed stages do not change.
- **Simple first, then better.** Builder finishes a plain working version before improving the result the job measures.
- **The larger model goes where the hardest work is.** Builder runs the larger model. The other seats run a smaller one to save cost.

## How it catches bad work

- A handoff without a commit, commands and results is returned.
- Reviewer sends all its findings together, each with the steps to reproduce it.
- The last check of a stage runs in a clean container with no outbound network.
- An improvement is measured again on new inputs before it counts.
- If the same finding comes back three times, Planner narrows the work or changes the approach.

## Stand it up

1. Install Band Desktop and sign in. Install Claude Code and sign in.
2. Create one agent per file in `mandates/`, with the same name, model and effort as the file. Use the file as its instructions.
3. Set the working directory of every agent to an empty Git repository, and the permission mode to Auto.
4. Create a room with the four agents.
5. Mention Planner in one message with the job: where the requirements are, where the result goes and how to run the checks.
6. Do not write in the room again until Planner posts its closing report.

## Results

Added after the submitted run: stages reached, time, tokens, cost, problems caught and what did not work.
