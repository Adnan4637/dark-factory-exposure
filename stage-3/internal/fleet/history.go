package fleet

import (
	"slices"
	"sort"

	"exposure/internal/rules"
)

// The past (stage 3, Reading the past): every deployment keeps what it was at the end of each
// day it changed, and every exposure it had, as spans of days. Requests come in day order
// (stale_time, §3), so history only grows at its end.

// setting is a deployment as it stood at the end of day: its settings and its latest scan.
type setting struct {
	day         int64
	criticality int
	windows     []int
	running     map[PackageID]rules.Version // a scan's map, never changed after the scan
	lastScan    *int64
}

// span is an exposure as it stood at the end of each day from `from` up to, not including,
// `to`; a span with from == to was never seen at the end of a day.
type span struct {
	advisory *Advisory
	version  string
	via      []string
	opened   int64
	fixBy    int64
	from, to int64
}

const forever = int64(1<<63 - 1)

// remember records d's settings as they stand at the end of day so far.
func (d *Deployment) remember(day int64) {
	now := setting{day, d.Criticality, d.Windows, d.Running, d.LastScan}
	if n := len(d.settings); n > 0 && d.settings[n-1].day == day {
		d.settings[n-1] = now
		return
	}
	d.settings = append(d.settings, now)
}

// track records d's open exposures as they stand at the end of day so far: an exposure that
// changed version or via, or closed, ends its span; a new one or a changed one starts a span.
func (d *Deployment) track(day int64) {
	if d.live == nil {
		d.live = map[string]int{}
	}
	for id, i := range d.live {
		if _, open := d.Open[id]; !open {
			d.spans[i].to = day
			delete(d.live, id)
		}
	}
	for id, e := range d.Open {
		via := d.via[e.Advisory.Package]
		if i, seen := d.live[id]; seen {
			sp := &d.spans[i]
			if sp.version == e.Version.Text && slices.Equal(sp.via, via) && sp.opened == e.Opened {
				continue
			}
			if sp.from == day { // changed again on the day it started: no end of day saw it
				sp.version, sp.via, sp.opened, sp.fixBy = e.Version.Text, via, e.Opened, e.FixBy
				continue
			}
			sp.to = day
		}
		d.live[id] = len(d.spans)
		d.spans = append(d.spans, span{advisory: e.Advisory, version: e.Version.Text, via: via,
			opened: e.Opened, fixBy: e.FixBy, from: day, to: forever})
	}
}

// settingAt is d as it stood at the end of day.
func (d *Deployment) settingAt(day int64) setting {
	i := sort.Search(len(d.settings), func(i int) bool { return d.settings[i].day > day })
	return d.settings[i-1] // the first setting is the reset's, day 0
}

// openAt lists d's exposures open at the end of day, by advisory id.
func (d *Deployment) openAt(day int64) []*span {
	var out []*span
	for i := range d.spans {
		if sp := &d.spans[i]; sp.from <= day && day < sp.to {
			out = append(out, sp)
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].advisory.ID < out[j].advisory.ID })
	return out
}

// DeploymentAt is a deployment record as it stood at the end of day.
func DeploymentAt(d *Deployment, day int64) map[string]any {
	at := d.settingAt(day)
	return deploymentView(d, at.criticality, at.windows, at.running, at.lastScan)
}

// rowAt is an exposure as GET /exposures listed it at the end of day.
func rowAt(d *Deployment, sp *span, day int64) ExposureRow {
	a := sp.advisory
	return ExposureRow{
		DeploymentID: d.ID, AdvisoryID: a.ID, Ecosystem: a.Package.Ecosystem, Package: a.Package.Name,
		Version: sp.version, Via: sp.via, OpenedDay: sp.opened, FixBy: sp.fixBy,
		Exploited: a.ExploitedBy(day), Overdue: day > sp.fixBy,
	}
}

// SummaryAt is the summary as it stood at the end of day (spec §11 on that day's exposures).
func (s *State) SummaryAt(day int64) Summary {
	sum := Summary{Day: day}
	for _, id := range s.order {
		d := s.deployments[id]
		criticality := d.settingAt(day).criticality
		for i := range d.spans {
			sp := &d.spans[i]
			if sp.from > day || day >= sp.to {
				continue
			}
			exploited, overdue := sp.advisory.ExploitedBy(day), day > sp.fixBy
			sum.OpenExposures++
			if overdue {
				sum.Overdue++
			}
			if exploited {
				sum.ExploitedOpen++
			}
			sum.Risk += rules.Weight(criticality, sp.advisory.Severity, exploited, overdue)
		}
	}
	return sum
}
