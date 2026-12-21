package fleet

import (
	"sort"

	"exposure/internal/rules"
)

// Tuning of RiskPolicy, chosen by playing sample quarters against the starting policy.
const (
	// lookahead is how many days of an exposure's weight an upgrade is credited with: enough
	// to see a fix-by day coming, short enough to stay about the exposures open now.
	lookahead = 7
	// waitBonus raises an upgrade's saving by this share for each further day its deployment
	// waits for its next window: a deployment patched once a week goes first on a tie.
	waitBonus = 0.1
)

// RiskPolicy plans the upgrades that save the most loss (spec §11). For every deployment in
// its window and every package with an open exposure some release would close, it weighs each
// newer release by the weight of the exposures it closes against those it would open, keeps
// the best, and fills the slots with the best of these upgrades.
//
// Every candidate closes an open exposure and every closable (deployment, package) pair is a
// candidate, so the plan falls short of its slots only when rule 4 allows it.
func RiskPolicy(s *State, day int64, slots int) []Upgrade {
	cover := coverage{state: s, cache: map[string]map[rules.Version][]*Advisory{}}
	var options []option
	for _, id := range s.order {
		d := s.deployments[id]
		if !d.InWindow(day) || len(d.Open) == 0 {
			continue
		}
		bonus := 1 + waitBonus*float64(d.daysToNextWindow(day)-1)
		for _, pkg := range sortedKeys(openByPackage(d)) {
			if o, ok := bestUpgrade(s, cover, d, pkg, day); ok {
				o.saving *= bonus
				options = append(options, o)
			}
		}
	}
	sort.SliceStable(options, func(i, j int) bool { return options[i].saving > options[j].saving })
	plan := newPlan(slots)
	for _, o := range options {
		if plan.full() {
			break
		}
		plan.add(o.deployment, o.pkg, o.target)
	}
	return plan.upgrades
}

// option is the best upgrade of one deployment's package and the loss it saves.
type option struct {
	deployment *Deployment
	pkg        string
	target     rules.Version
	saving     float64
}

// bestUpgrade weighs every release of pkg newer than the one d runs that closes at least one
// of its open exposures, and returns the one that saves the most, the newest on a tie.
func bestUpgrade(s *State, cover coverage, d *Deployment, pkg string, day int64) (option, bool) {
	best, found := option{}, false
	for _, target := range s.newer(pkg, d.Running[pkg]) {
		covering := cover.of(pkg, target)
		saving, closes := 0.0, false
		for _, e := range d.Open {
			if e.Advisory.Package == pkg && !contains(covering, e.Advisory) {
				saving += cost(d.Criticality, e.Advisory, e.FixBy, day)
				closes = true
			}
		}
		if !closes {
			continue
		}
		for _, a := range covering {
			if _, open := d.Open[a.ID]; !open {
				saving -= cost(d.Criticality, a, rules.FixBy(day+1, a.Severity), day)
			}
		}
		if !found || saving >= best.saving {
			best, found = option{deployment: d, pkg: pkg, target: target, saving: saving}, true
		}
	}
	return best, found
}

// cost is the weight an exposure to a adds over the lookahead from day if it stays open.
func cost(criticality int, a *Advisory, fixBy, day int64) float64 {
	total := int64(0)
	for t := day; t < day+lookahead; t++ {
		total += rules.Weight(criticality, a.Severity, a.ExploitedBy(t), t > fixBy)
	}
	return float64(total)
}

// daysToNextWindow is how many days after day the deployment's next window comes.
func (d *Deployment) daysToNextWindow(day int64) int64 {
	for k := int64(1); k < 7; k++ {
		if d.InWindow(day + k) {
			return k
		}
	}
	return 7
}

func openByPackage(d *Deployment) map[string]bool {
	pkgs := map[string]bool{}
	for _, e := range d.Open {
		pkgs[e.Advisory.Package] = true
	}
	return pkgs
}

func contains(advisories []*Advisory, a *Advisory) bool {
	for _, x := range advisories {
		if x == a {
			return true
		}
	}
	return false
}

// coverage remembers, for one plan, which advisories cover each released version.
type coverage struct {
	state *State
	cache map[string]map[rules.Version][]*Advisory
}

func (c coverage) of(pkg string, v rules.Version) []*Advisory {
	byVersion, ok := c.cache[pkg]
	if !ok {
		byVersion = map[rules.Version][]*Advisory{}
		c.cache[pkg] = byVersion
	}
	covering, ok := byVersion[v]
	if !ok {
		for _, a := range c.state.byPackage[pkg] {
			if rules.Inside(v, a.Ranges) {
				covering = append(covering, a)
			}
		}
		byVersion[v] = covering
	}
	return covering
}
