package fleet

import (
	"sort"

	"exposure/internal/rules"
)

// Upgrade is one entry of a plan (§10, stage 2). Version is the release as it was released.
type Upgrade struct {
	DeploymentID string `json:"deployment_id"`
	Ecosystem    string `json:"ecosystem"`
	Package      string `json:"package"`
	Version      string `json:"version"`
}

// Planner chooses a day's upgrades. Every planner must follow rules 3 and 4 of §1 as stage 2
// counts slots.
type Planner func(s *State, day int64, slots int) []Upgrade

// StartingPolicy is the policy of §14 as stage 2 states it: open exposures by weight, each
// upgraded to the oldest release that closes it and still fits the plan's slots.
func StartingPolicy(s *State, day int64, slots int) []Upgrade {
	type candidate struct {
		d       *Deployment
		e       *Exposure
		weight  int64
		closers []rules.Version
	}
	plan := newPlan(slots)
	if plan.full() {
		return plan.upgrades
	}
	var candidates []candidate
	for _, id := range s.order {
		d := s.deployments[id]
		if !d.Patchable(day) {
			continue
		}
		for _, e := range d.Open {
			if closers := s.closers(d, e); len(closers) > 0 {
				candidates = append(candidates, candidate{d, e, weight(d, e, day), closers})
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
	for _, c := range candidates {
		for _, v := range c.closers {
			if plan.add(c.d, c.e.Advisory.Package, v) {
				break
			}
		}
	}
	return plan.upgrades
}

// closers are the releases a plan may move d to that close e, oldest first.
func (s *State) closers(d *Deployment, e *Exposure) []rules.Version {
	a := e.Advisory
	var out []rules.Version
	for _, v := range s.targets(a.Package, d.Running[a.Package]) {
		if !rules.Inside(v, a.Ranges) {
			out = append(out, v)
		}
	}
	return out
}

// plan collects upgrades under rule 3 as stage 2 counts slots: the upgrades of one wren, heron
// or crane package to one version share a slot, each plain upgrade takes its own, and a
// deployment gets at most one upgrade per package.
type plan struct {
	slots, used int
	upgrades    []Upgrade
	taken       map[pair]bool
	groups      map[group]bool
}

type pair struct {
	deployment string
	pkg        PackageID
}

type group struct {
	pkg     PackageID
	version string // the version's key
}

func newPlan(slots int) *plan {
	return &plan{slots: slots, upgrades: []Upgrade{}, taken: map[pair]bool{}, groups: map[group]bool{}}
}

// cost is the slots an upgrade of pkg to v adds to the plan.
func (p *plan) cost(pkg PackageID, v rules.Version) int {
	if pkg.Ecosystem != rules.Plain && p.groups[group{pkg, v.Key}] {
		return 0
	}
	return 1
}

func (p *plan) full() bool { return p.used >= p.slots }

func (p *plan) has(d *Deployment, pkg PackageID) bool { return p.taken[pair{d.ID, pkg}] }

// add adds an upgrade unless the deployment already has one for pkg or it does not fit.
func (p *plan) add(d *Deployment, pkg PackageID, v rules.Version) bool {
	cost := p.cost(pkg, v)
	if p.has(d, pkg) || p.used+cost > p.slots {
		return false
	}
	p.used += cost
	p.taken[pair{d.ID, pkg}] = true
	p.groups[group{pkg, v.Key}] = true
	p.upgrades = append(p.upgrades, Upgrade{DeploymentID: d.ID, Ecosystem: pkg.Ecosystem,
		Package: pkg.Name, Version: v.Text})
	return true
}
