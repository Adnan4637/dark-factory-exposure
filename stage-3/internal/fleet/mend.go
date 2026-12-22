package fleet

import (
	"sort"
	"strings"
	"time"

	"exposure/internal/rules"
)

// mender finds sets of one deployment's upgrades that rule 3 allows to join a plan together
// (stage 3, rules 3 and 4). A set starts from one package moved to a target; while a
// requirement on or of a moved package does not hold, it is mended by moving the required
// package into the requirement's range or the requiring package to a newer release, each
// package at most once. Every set rule 3 allows contains one this search reaches, and a plan
// only grows, so a set that does not fit or cannot be mended now never will for the same
// moves of the deployment: the mender remembers what it searched until they change.
type mender struct {
	plan     *plan
	d        *Deployment
	revision int
	memo     map[string]searched
	cut      bool // whether the last search stopped a set for its size
}

type searched struct {
	left   int   // the further moves it was searched with
	result moves // what it found, or nil
}

// mender returns the plan's mender for d, made again when d's moves have changed.
func (p *plan) mender(d *Deployment) *mender {
	m := p.menders[d.ID]
	if m == nil || m.revision != p.revision(d) {
		m = &mender{plan: p, d: d, revision: p.revision(d), memo: map[string]searched{}}
		p.menders[d.ID] = m
	}
	return m
}

// find returns a set with at most size upgrades that moves pkg to one of targets, or nil.
func (m *mender) find(pkg PackageID, targets []rules.Version, size int) moves {
	m.cut = false
	for _, v := range targets {
		if set := m.search(moves{pkg: v}, size-1); set != nil {
			return set
		}
	}
	return nil
}

// fewest returns a set with the fewest upgrades, at most most, that moves pkg to one of
// targets, or nil.
func (m *mender) fewest(pkg PackageID, targets []rules.Version, most int) moves {
	for size := 1; size <= most; size++ {
		if set := m.find(pkg, targets, size); set != nil || !m.cut {
			return set
		}
	}
	return nil
}

// any returns a set of any size that moves pkg to one of targets, or nil: whether rule 4
// still owes the deployment's exposure to pkg.
func (m *mender) any(pkg PackageID, targets []rules.Version) moves {
	return m.find(pkg, targets, len(m.d.Running))
}

func (m *mender) search(chosen moves, left int) moves {
	if m.plan.expired() {
		return nil
	}
	key := signature(chosen)
	if seen, ok := m.memo[key]; ok {
		if seen.result == nil && seen.left >= left {
			return nil
		}
		if seen.result != nil && len(seen.result)-len(chosen) <= left && m.plan.fits(seen.result) {
			return seen.result
		}
	}
	found := m.expand(chosen, left)
	m.memo[key] = searched{left: left, result: found}
	return found
}

func (m *mender) expand(chosen moves, left int) moves {
	p, d := m.plan, m.d
	if !p.fits(chosen) {
		return nil
	}
	b, broken := p.state.breachOf(d, p.with(d, chosen))
	if !broken {
		return chosen
	}
	if left == 0 {
		m.cut = true
		return nil
	}
	try := func(pkg PackageID, ok func(rules.Version) bool) moves {
		if _, taken := chosen[pkg]; taken || p.has(d, pkg) {
			return nil
		}
		running, runs := d.Running[pkg]
		if !runs {
			return nil
		}
		for _, v := range p.state.targets(pkg, running) {
			if !ok(v) {
				continue
			}
			next := make(moves, len(chosen)+1)
			for k, x := range chosen {
				next[k] = x
			}
			next[pkg] = v
			if set := m.search(next, left-1); set != nil {
				return set
			}
		}
		return nil
	}
	if set := try(b.need.Package, b.need.Range.Contains); set != nil {
		return set
	}
	return try(b.holder, func(rules.Version) bool { return true })
}

// signature names a set of moves canonically.
func signature(set moves) string {
	keys := make([]string, 0, len(set))
	for pkg, v := range set {
		keys = append(keys, pkg.Ecosystem+"/"+pkg.Name+"@"+v.Key)
	}
	sort.Strings(keys)
	return strings.Join(keys, "\n")
}

// expired reports whether the plan has run out of the time it may take to search; set by a
// planner that must answer within the request limit (spec §2).
func (p *plan) expired() bool {
	if p.deadline.IsZero() {
		return false
	}
	p.ticks++
	if p.ticks%64 != 0 {
		return p.late
	}
	p.late = time.Now().After(p.deadline)
	return p.late
}
