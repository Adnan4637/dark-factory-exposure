// Package fleet is the service's domain: what the fleet runs, the advisories it is exposed to,
// and the plans that patch it. It does no I/O; every operation is deterministic in its input.
package fleet

import (
	"encoding/json"
	"sort"
	"strings"

	"exposure/internal/rules"
)

// Callers (spec §5). A team caller is TeamCaller(team_id).
const (
	Feed    = "feed"
	Scanner = "scanner"
	Ops     = "ops"
)

const teamPrefix = "team:"

// TeamCaller names the caller that is team teamID.
func TeamCaller(teamID string) string { return teamPrefix + teamID }

// TeamOf returns the team a caller is, if it is one.
func TeamOf(caller string) (string, bool) { return strings.CutPrefix(caller, teamPrefix) }

// PackageID is a package in its ecosystem (stage 2, Ecosystems).
type PackageID struct {
	Ecosystem string
	Name      string
}

// Less orders packages by ecosystem name, then package name.
func (p PackageID) Less(o PackageID) bool {
	if p.Ecosystem != o.Ecosystem {
		return p.Ecosystem < o.Ecosystem
	}
	return p.Name < o.Name
}

// String names the package in messages: a plain package by its name alone, as stage 1 did, so
// a stage-1 request still gets its stage-1 answer word for word; any other with its ecosystem.
func (p PackageID) String() string {
	if p.Ecosystem == rules.Plain {
		return p.Name
	}
	return p.Ecosystem + " " + p.Name
}

// Deployment is one deployment as last changed and last scanned.
type Deployment struct {
	ID          string
	Team        string
	Criticality int
	Windows     []int
	Running     map[PackageID]rules.Version // as the latest scan wrote each version
	LastScan    *int64
	Open        map[string]*Exposure // by advisory id
	Freezes     [][2]int64           // [from, until] of each freeze

	sorted   []PackageID            // Running's packages in order, once worked out
	via      map[PackageID][]string // the top-level packages that reach each running package
	settings []setting              // the deployment at the end of each day it changed
	spans    []span                 // every exposure it had, over the days it had it
	live     map[string]int         // advisory id -> the span of an open exposure
}

// Patchable reports whether a plan for day may upgrade the deployment: the day is in its
// windows (§3) and it is not frozen (stage 2, Freezes).
func (d *Deployment) Patchable(day int64) bool {
	if !d.InWindow(day) {
		return false
	}
	for _, f := range d.Freezes {
		if f[0] <= day && day <= f[1] {
			return false
		}
	}
	return true
}

// InWindow reports whether day is in the deployment's windows (spec §3).
func (d *Deployment) InWindow(day int64) bool {
	for _, w := range d.Windows {
		if int64(w) == day%7 {
			return true
		}
	}
	return false
}

// Exposure is one open exposure of a deployment to an advisory (spec §9).
type Exposure struct {
	Advisory *Advisory
	Version  rules.Version
	Opened   int64
	FixBy    int64
}

// Advisory is a published advisory (spec §7).
type Advisory struct {
	ID         string
	Package    PackageID
	Ranges     []rules.Range
	Severity   int
	Likelihood int
	Published  int64
	Exploited  *int64
}

// ExploitedBy reports whether the advisory was exploited on or before day.
func (a *Advisory) ExploitedBy(day int64) bool { return a.Exploited != nil && *a.Exploited <= day }

// State is the whole service state.
type State struct {
	Day         int64 // the highest accepted day
	deployments map[string]*Deployment
	order       []string // deployment ids, sorted
	teams       map[string]bool
	tokens      map[string]string             // token -> caller
	current     map[string]string             // caller -> its token
	used        map[string]bool               // every token any caller holds or has held
	releases    map[PackageID][]rules.Version // released versions as released, oldest first
	yanked      map[PackageID]map[string]bool // version keys of yanked releases
	advisories  map[string]*Advisory
	byPackage   map[PackageID][]*Advisory
	planned     map[int64]bool
	requires    map[PackageID]map[string][]Requirement // by the version key of each release
	horizon     int64                                  // the earliest day the past can be read on
}

// Caller returns the caller a token acts as, if any.
func (s *State) Caller(token string) (string, bool) {
	caller, ok := s.tokens[token]
	return caller, ok
}

// Deployment returns a deployment by id.
func (s *State) Deployment(id string) (*Deployment, bool) {
	d, ok := s.deployments[id]
	return d, ok
}

// Advisory returns an advisory by id.
func (s *State) Advisory(id string) (*Advisory, bool) {
	a, ok := s.advisories[id]
	return a, ok
}

// Empty is the state before any reset: no callers, nothing known.
func Empty() *State {
	return &State{
		deployments: map[string]*Deployment{}, teams: map[string]bool{},
		tokens: map[string]string{}, current: map[string]string{}, used: map[string]bool{},
		releases: map[PackageID][]rules.Version{}, yanked: map[PackageID]map[string]bool{},
		advisories: map[string]*Advisory{}, byPackage: map[PackageID][]*Advisory{},
		planned: map[int64]bool{}, requires: map[PackageID]map[string][]Requirement{},
	}
}

// Reset builds the state a POST /_test/reset body describes (spec §4).
func Reset(body json.RawMessage) (*State, error) {
	top, err := readObject("body", body,
		[]string{"teams", "deployments", "feed_token", "scanner_token", "ops_token"}, nil)
	if err != nil {
		return nil, err
	}
	s := Empty()
	give := func(caller, token string) error {
		if s.used[token] {
			return invalid("token of %s is not unique", caller)
		}
		s.tokens[token], s.current[caller], s.used[token] = caller, token, true
		return nil
	}
	for _, role := range []string{Feed, Scanner, Ops} {
		token, err := top.nonEmptyText(role + "_token")
		if err != nil {
			return nil, err
		}
		if err := give(role, token); err != nil {
			return nil, err
		}
	}
	teams, err := top.list("teams")
	if err != nil {
		return nil, err
	}
	for _, raw := range teams {
		team, err := readObject("team", raw, []string{"team_id", "token"}, nil)
		if err != nil {
			return nil, err
		}
		id, err := team.id("team_id")
		if err != nil {
			return nil, err
		}
		token, err := team.nonEmptyText("token")
		if err != nil {
			return nil, err
		}
		if s.teams[id] {
			return nil, invalid("team %q is listed twice", id)
		}
		s.teams[id] = true
		if err := give(TeamCaller(id), token); err != nil {
			return nil, err
		}
	}
	deployments, err := top.list("deployments")
	if err != nil {
		return nil, err
	}
	for _, raw := range deployments {
		d, err := readDeployment(raw, s.teams)
		if err != nil {
			return nil, err
		}
		if _, taken := s.deployments[d.ID]; taken {
			return nil, invalid("deployment %q is listed twice", d.ID)
		}
		d.via = map[PackageID][]string{}
		d.remember(0)
		s.deployments[d.ID] = d
		s.order = append(s.order, d.ID)
	}
	sort.Strings(s.order)
	return s, nil
}

func readDeployment(raw json.RawMessage, teams map[string]bool) (*Deployment, error) {
	row, err := readObject("deployment", raw,
		[]string{"deployment_id", "team_id", "criticality", "windows"}, nil)
	if err != nil {
		return nil, err
	}
	d := &Deployment{Running: map[PackageID]rules.Version{}, Open: map[string]*Exposure{}}
	if d.ID, err = row.id("deployment_id"); err != nil {
		return nil, err
	}
	if d.Team, err = row.id("team_id"); err != nil {
		return nil, err
	}
	if !teams[d.Team] {
		return nil, invalid("deployment %q names team %q, which is not listed", d.ID, d.Team)
	}
	if d.Criticality, err = row.criticality(); err != nil {
		return nil, err
	}
	if d.Windows, err = row.windows(); err != nil {
		return nil, err
	}
	return d, nil
}

// refresh opens and closes a deployment's exposures to match what it runs, on day (spec §1,
// rules 2 and 5; spec §9).
func (s *State) refresh(d *Deployment, day int64) {
	holding := map[string]rules.Version{}
	for pkg, v := range d.Running {
		for _, a := range s.byPackage[pkg] {
			if rules.Inside(v, a.Ranges) {
				holding[a.ID] = v
			}
		}
	}
	for id := range d.Open {
		if _, still := holding[id]; !still {
			delete(d.Open, id)
		}
	}
	for id, v := range holding {
		if e, open := d.Open[id]; open {
			e.Version = v
			continue
		}
		a := s.advisories[id]
		d.Open[id] = &Exposure{Advisory: a, Version: v, Opened: day, FixBy: rules.FixBy(day, a.Severity)}
	}
}

// rescan settles what follows from a deployment's new scan on day: its exposures, the
// packages that reach them, and its history.
func (s *State) rescan(d *Deployment, day int64) {
	d.sorted = nil
	d.via = s.viaOf(d)
	s.refresh(d, day)
	d.remember(day)
	d.track(day)
}

// Horizon is the earliest day the past can be read on: 0, or the last day of a document from
// an earlier stage this service was restored from (stage 3, Upgrades).
func (s *State) Horizon() int64 { return s.horizon }

// SetHorizon records that the past before day cannot be read.
func (s *State) SetHorizon(day int64) { s.horizon = day }

// release returns the release of pkg that is the same version as v, as it was released.
func (s *State) release(pkg PackageID, v rules.Version) (rules.Version, bool) {
	versions := s.releases[pkg]
	i := sort.Search(len(versions), func(i int) bool { return !versions[i].Less(v) })
	if i < len(versions) && versions[i].Same(v) {
		return versions[i], true
	}
	return rules.Version{}, false
}

// targets returns the releases of pkg a plan may move a deployment running v to: newer than
// v and not yanked (§1 rule 3, stage 2), oldest first.
func (s *State) targets(pkg PackageID, v rules.Version) []rules.Version {
	versions := s.releases[pkg]
	i := sort.Search(len(versions), func(i int) bool { return v.Less(versions[i]) })
	var out []rules.Version
	for _, t := range versions[i:] {
		if !s.yanked[pkg][t.Key] {
			out = append(out, t)
		}
	}
	return out
}

// weight is an open exposure's weight on day (spec §11).
func weight(d *Deployment, e *Exposure, day int64) int64 {
	return rules.Weight(d.Criticality, e.Advisory.Severity, e.Advisory.ExploitedBy(day), day > e.FixBy)
}
