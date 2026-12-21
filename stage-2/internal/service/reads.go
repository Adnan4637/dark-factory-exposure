package service

import (
	"net/http"
	"net/url"
	"strconv"
	"strings"

	"exposure/internal/fleet"
	"exposure/internal/rules"
)

// Reads a caller may make (spec §5).
const (
	ReadDeployment = "deployment"
	ReadExposures  = "exposures"
	ReadAdvisory   = "advisory"
	ReadSummary    = "summary"
)

// Get is a read.
type Get struct {
	Read   string
	Target string // the id in the path, if any
	Path   string
	Token  string
	Query  url.Values
}

// Read answers a read.
func (s *Service) Read(req Get) fleet.Outcome {
	s.mu.RLock()
	defer s.mu.RUnlock()
	caller, ok := s.state.Caller(req.Token)
	if !ok {
		return unauthenticated()
	}
	team, isTeam := fleet.TeamOf(caller)
	teamMay := req.Read == ReadDeployment || req.Read == ReadExposures
	if caller != fleet.Ops && !(isTeam && teamMay) {
		return forbidden()
	}
	visible := fleet.Everyone
	if isTeam {
		visible = fleet.Owns(team)
	}
	switch req.Read {
	case ReadDeployment:
		d, ok := s.state.Deployment(req.Target)
		if !ok || !visible(d) {
			return notFound(req.Path)
		}
		return ok200(map[string]any{"deployment": fleet.DeploymentView(d)})
	case ReadAdvisory:
		a, ok := s.state.Advisory(req.Target)
		if !ok {
			return notFound(req.Path)
		}
		return ok200(map[string]any{"advisory": fleet.AdvisoryView(a)})
	case ReadSummary:
		return ok200(s.state.Summarize())
	default:
		return s.exposures(req.Query, visible)
	}
}

// exposures answers GET /exposures (spec §9).
func (s *Service) exposures(query url.Values, visible func(*fleet.Deployment) bool) fleet.Outcome {
	q := fleet.ExposureQuery{Visible: visible, Limit: 100}
	if query.Has("limit") {
		limit, err := strconv.Atoi(query.Get("limit"))
		if err != nil || limit < 1 || limit > 500 {
			return validation("limit must be an integer from 1 to 500")
		}
		q.Limit = limit
	}
	if query.Has("after") {
		d, a, found := strings.Cut(query.Get("after"), "/")
		if !found || !rules.ValidID(d) || !rules.ValidID(a) {
			return validation("after must be <deployment_id>/<advisory_id>")
		}
		q.After = &[2]string{d, a}
	}
	if query.Has("ecosystem") {
		q.Ecosystem = query.Get("ecosystem")
		if !rules.ValidEcosystem(q.Ecosystem) {
			return validation("ecosystem must be one of plain, wren, heron and crane")
		}
	}
	if query.Has("deployment_id") {
		q.Deployment = query.Get("deployment_id")
		d, ok := s.state.Deployment(q.Deployment)
		if !ok || !visible(d) {
			return notFound("deployment " + q.Deployment)
		}
	}
	rows, more := s.state.Exposures(q)
	return ok200(map[string]any{"exposures": rows, "has_more": more})
}

func ok200(body any) fleet.Outcome { return fleet.Outcome{Status: http.StatusOK, Body: body} }
