package fleet

import (
	"sort"

	"exposure/internal/rules"
)

// Upgrade is one entry of a plan (spec §10).
type Upgrade struct {
	DeploymentID string `json:"deployment_id"`
	Package      string `json:"package"`
	Version      string `json:"version"`
}

// Planner chooses a day's upgrades. Every planner must follow rules 3 and 4 of spec §1.
type Planner func(s *State, day int64, slots int) []Upgrade

// StartingPolicy is the policy of spec §14: open exposures by weight, each upgraded to the
// oldest newer release outside that advisory's ranges.
func StartingPolicy(s *State, day int64, slots int) []Upgrade {
	type candidate struct {
		d      *Deployment
		e      *Exposure
		weight int64
		target rules.Version
	}
	var candidates []candidate
	for _, id := range s.order {
		d := s.deployments[id]
		if !d.InWindow(day) {
			continue
		}
		for _, e := range d.Open {
			if target, ok := s.oldestCloser(d, e); ok {
				candidates = append(candidates, candidate{d, e, weight(d, e, day), target})
			}
		}
	}
	sort.Slice(candidates, func(i, j int) bool {
		a, b := candidates[i], candidates[j]
		if a.weight != b.weight {
			return a.weight > b.weight
		}
		if a.d.ID != b.d.ID {
			return a.d.ID < b.d.ID
		}
		return a.e.Advisory.ID < b.e.Advisory.ID
	})
	plan := newPlan(slots)
	for _, c := range candidates {
		if plan.full() {
			break
		}
		plan.add(c.d, c.e.Advisory.Package, c.target)
	}
	return plan.upgrades
}

// oldestCloser is the oldest released version newer than the one d runs that lies outside
// every range of e's advisory.
func (s *State) oldestCloser(d *Deployment, e *Exposure) (rules.Version, bool) {
	a := e.Advisory
	for _, v := range s.newer(a.Package, d.Running[a.Package]) {
		if !rules.Inside(v, a.Ranges) {
			return v, true
		}
	}
	return rules.Version{}, false
}

// plan collects upgrades under rule 3: at most `slots`, at most one per deployment and package.
type plan struct {
	slots    int
	upgrades []Upgrade
	taken    map[[2]string]bool
}

func newPlan(slots int) *plan {
	return &plan{slots: slots, upgrades: []Upgrade{}, taken: map[[2]string]bool{}}
}

func (p *plan) full() bool { return len(p.upgrades) >= p.slots }

func (p *plan) has(d *Deployment, pkg string) bool { return p.taken[[2]string{d.ID, pkg}] }

// add adds an upgrade unless the plan is full or already upgrades that deployment and package.
func (p *plan) add(d *Deployment, pkg string, target rules.Version) bool {
	if p.full() || p.has(d, pkg) {
		return false
	}
	p.taken[[2]string{d.ID, pkg}] = true
	p.upgrades = append(p.upgrades, Upgrade{DeploymentID: d.ID, Package: pkg, Version: target.String()})
	return true
}
