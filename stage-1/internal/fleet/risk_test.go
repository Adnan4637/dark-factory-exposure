package fleet

import (
	"encoding/json"
	"testing"
)

// world builds a state from a reset body and state-changing requests, each as (op, target, body).
func world(t *testing.T, requests ...[3]string) *State {
	t.Helper()
	s, err := Reset(json.RawMessage(`{"teams": [{"team_id": "t1", "token": "a"}],
	 "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0]},
	                 {"deployment_id": "d2", "team_id": "t1", "criticality": 1, "windows": [1]}],
	 "feed_token": "f", "scanner_token": "s", "ops_token": "o"}`))
	if err != nil {
		t.Fatal(err)
	}
	for _, r := range requests {
		cmd, err := Parse(r[0], r[1], json.RawMessage(r[2]), RiskPolicy)
		if err != nil {
			t.Fatalf("%v: %v", r, err)
		}
		if out := cmd.Apply(s); !out.Succeeded() {
			t.Fatalf("%v answered %d %v", r, out.Status, out.Body)
		}
	}
	return s
}

func release(v string) [3]string {
	return [3]string{OpReleases, "", `{"package": "libz", "version": "` + v + `", "day": 0}`}
}

func advise(id, ranges string, severity string) [3]string {
	return [3]string{OpAdvisory, "", `{"advisory_id": "` + id + `", "package": "libz", "ranges": ` + ranges +
		`, "severity": ` + severity + `, "likelihood": 10, "day": 0}`}
}

func scan(deployment, v string) [3]string {
	return [3]string{OpScans, deployment, `{"day": 0, "packages": [{"package": "libz", "version": "` + v + `"}]}`}
}

func TestOneUpgradeClosesEveryAdvisoryItCan(t *testing.T) {
	s := world(t, release("1.0.0"), release("1.1.0"), release("1.2.0"), release("1.3.0"),
		advise("A1", `[{"introduced": "1.0.0", "fixed": "1.1.0"}]`, "50"),
		advise("A2", `[{"introduced": "1.0.0", "fixed": "1.3.0"}]`, "50"),
		scan("d1", "1.0.0"))
	// The starting policy moves to the oldest release outside one advisory and leaves A2 open.
	if got := StartingPolicy(s, 0, 5); len(got) != 1 || got[0].Version != "1.1.0" {
		t.Fatalf("starting policy planned %v", got)
	}
	if got := RiskPolicy(s, 0, 5); len(got) != 1 || got[0].Version != "1.3.0" {
		t.Fatalf("risk policy planned %v, want one upgrade to 1.3.0", got)
	}
}

func TestATargetThatOpensAnotherExposureCountsAgainstIt(t *testing.T) {
	s := world(t, release("1.0.0"), release("1.1.0"), release("1.2.0"),
		advise("A1", `[{"introduced": "1.0.0", "fixed": "1.1.0"}]`, "20"),
		advise("A2", `[{"introduced": "1.2.0", "fixed": null}]`, "90"),
		scan("d1", "1.0.0"))
	if got := RiskPolicy(s, 0, 5); len(got) != 1 || got[0].Version != "1.1.0" {
		t.Fatalf("planned %v, want 1.1.0, which opens nothing", got)
	}
}

func TestPlansKeepToWindowsAndFillTheirSlots(t *testing.T) {
	s := world(t, release("1.0.0"), release("1.1.0"),
		advise("A1", `[{"introduced": null, "fixed": "1.1.0"}]`, "50"),
		scan("d1", "1.0.0"), scan("d2", "1.0.0"))
	for _, policy := range []Planner{StartingPolicy, RiskPolicy} {
		got := policy(s, 0, 5) // day 0: only d1 is in its window
		if len(got) != 1 || got[0].DeploymentID != "d1" {
			t.Fatalf("day 0 planned %v", got)
		}
		if got := policy(s, 1, 0); len(got) != 0 {
			t.Fatalf("no slots planned %v", got)
		}
	}
}
