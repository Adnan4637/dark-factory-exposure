package fleet

import (
	"container/heap"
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

// RiskPolicy plans the upgrades that save the most loss (§11) for the slots they take.
//
// Every upgrade a plan may make that closes an open exposure is an option, worth the weight
// of the exposures it closes less those it would open. Options that move one package to one
// version form a bundle that takes one slot (a plain option is a bundle of its own). The
// plan takes the bundle worth most, with every option in it that is worth something, until
// the slots run out or nothing left is worth anything. If slots remain, it then adds the best
// closing upgrade of every deployment and package still open, as rule 4 requires.
func RiskPolicy(s *State, day int64, slots int) []Upgrade {
	pairs := s.options(day)
	plan := newPlan(slots)
	queue := bundleQueue{}
	for _, b := range bundlesOf(pairs) {
		b.value = b.worth(plan)
		queue = append(queue, b)
	}
	heap.Init(&queue)
	for !plan.full() && len(queue) > 0 {
		b := heap.Pop(&queue).(*bundle)
		if b.value = b.worth(plan); b.value <= 0 {
			continue
		}
		if len(queue) > 0 && b.value < queue[0].value {
			heap.Push(&queue, b) // worth less than when queued: weigh it again later
			continue
		}
		for _, o := range b.options {
			if o.saving > 0 {
				plan.add(o.deployment, o.pkg, o.target)
			}
		}
	}
	for _, p := range pairs {
		if plan.full() {
			break
		}
		if !plan.has(p.deployment, p.pkg) {
			p.addBest(plan)
		}
	}
	return plan.upgrades
}

// option is one upgrade a plan may make and the loss it saves.
type option struct {
	deployment *Deployment
	pkg        PackageID
	target     rules.Version
	saving     float64
}

// pairOptions are the closing options of one deployment and package, best first.
type pairOptions struct {
	deployment *Deployment
	pkg        PackageID
	options    []option
}

// addBest adds the best option that fits the plan, preferring one that joins a slot the plan
// already takes.
func (p pairOptions) addBest(plan *plan) {
	for _, free := range []bool{true, false} {
		for _, o := range p.options {
			if (plan.cost(o.pkg, o.target) == 0) == free && plan.add(o.deployment, o.pkg, o.target) {
				return
			}
		}
	}
}

// options lists, for every deployment patchable on day and every package with an open
// exposure, the releases that would close at least one of them, best pair first.
func (s *State) options(day int64) []pairOptions {
	cover := coverage{state: s, cache: map[PackageID]map[string][]*Advisory{}}
	var pairs []pairOptions
	for _, id := range s.order {
		d := s.deployments[id]
		if !d.Patchable(day) || len(d.Open) == 0 {
			continue
		}
		bonus := 1 + waitBonus*float64(d.daysToNextWindow(day)-1)
		for _, pkg := range sortedPackages(openByPackage(d)) {
			p := pairOptions{deployment: d, pkg: pkg}
			for _, target := range s.targets(pkg, d.Running[pkg]) {
				if saving, closes := upgradeSaving(d, pkg, cover.of(pkg, target), day); closes {
					p.options = append(p.options, option{d, pkg, target, saving * bonus})
				}
			}
			if len(p.options) > 0 {
				sort.SliceStable(p.options, func(i, j int) bool { return p.options[i].saving > p.options[j].saving })
				pairs = append(pairs, p)
			}
		}
	}
	sort.SliceStable(pairs, func(i, j int) bool { return pairs[i].options[0].saving > pairs[j].options[0].saving })
	return pairs
}

// upgradeSaving is what moving d's pkg to a release inside the covering advisories saves:
// the exposures it closes less those it opens. closes reports whether it closes any.
func upgradeSaving(d *Deployment, pkg PackageID, covering []*Advisory, day int64) (saving float64, closes bool) {
	for _, e := range d.Open {
		if e.Advisory.Package == pkg && !contains(covering, e.Advisory) {
			saving += cost(d.Criticality, e.Advisory, e.FixBy, day)
			closes = true
		}
	}
	for _, a := range covering {
		if _, open := d.Open[a.ID]; !open {
			saving -= cost(d.Criticality, a, rules.FixBy(day+1, a.Severity), day)
		}
	}
	return saving, closes
}

// bundle is the options that take one slot together: one package moved to one version (or a
// single plain upgrade).
type bundle struct {
	options []option
	value   float64
}

// worth is what the bundle's options the plan can still take save together.
func (b *bundle) worth(plan *plan) float64 {
	total := 0.0
	for _, o := range b.options {
		if o.saving > 0 && !plan.has(o.deployment, o.pkg) {
			total += o.saving
		}
	}
	return total
}

func bundlesOf(pairs []pairOptions) []*bundle {
	shared := map[group]*bundle{}
	var bundles []*bundle
	for _, p := range pairs {
		for _, o := range p.options {
			if o.pkg.Ecosystem == rules.Plain {
				bundles = append(bundles, &bundle{options: []option{o}})
				continue
			}
			key := group{o.pkg, o.target.Key}
			if shared[key] == nil {
				shared[key] = &bundle{}
				bundles = append(bundles, shared[key])
			}
			shared[key].options = append(shared[key].options, o)
		}
	}
	return bundles
}

// bundleQueue is a max-heap of bundles by value; equal values keep their insertion order.
type bundleQueue []*bundle

func (q bundleQueue) Len() int           { return len(q) }
func (q bundleQueue) Less(i, j int) bool { return q[i].value > q[j].value }
func (q bundleQueue) Swap(i, j int)      { q[i], q[j] = q[j], q[i] }
func (q *bundleQueue) Push(x any)        { *q = append(*q, x.(*bundle)) }
func (q *bundleQueue) Pop() any {
	old := *q
	b := old[len(old)-1]
	*q = old[:len(old)-1]
	return b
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

func openByPackage(d *Deployment) map[PackageID]bool {
	pkgs := map[PackageID]bool{}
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

// coverage remembers, for one plan, which advisories cover each release.
type coverage struct {
	state *State
	cache map[PackageID]map[string][]*Advisory
}

func (c coverage) of(pkg PackageID, v rules.Version) []*Advisory {
	byVersion, ok := c.cache[pkg]
	if !ok {
		byVersion = map[string][]*Advisory{}
		c.cache[pkg] = byVersion
	}
	covering, ok := byVersion[v.Key]
	if !ok {
		for _, a := range c.state.byPackage[pkg] {
			if rules.Inside(v, a.Ranges) {
				covering = append(covering, a)
			}
		}
		byVersion[v.Key] = covering
	}
	return covering
}
