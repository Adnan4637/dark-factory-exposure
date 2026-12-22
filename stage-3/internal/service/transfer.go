package service

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http"

	"exposure/internal/fleet"
	"exposure/internal/journal"
)

// format names the export document (§13): the journal itself, with a digest that tells the
// service's own documents from any other. The stage-1 and stage-2 services wrote the same
// journal under their own names: their requests name plain packages or carry their ecosystem,
// and their releases require nothing, which is what they mean here too. They kept no past, so
// a document of theirs leaves a horizon: the past before its last day cannot be read.
const format = "exposure-journal/3"

var importable = map[string]bool{"exposure-journal/1": true, "exposure-journal/2": true, format: true}

type document struct {
	Format  string          `json:"format"`
	Entries []journal.Entry `json:"entries"`
	Digest  string          `json:"digest"`
}

// Export returns the document from which Import restores the service.
func (s *Service) Export() fleet.Outcome {
	s.mu.RLock()
	defer s.mu.RUnlock()
	digest, err := digestOf(s.entries)
	if err != nil {
		panic(err)
	}
	entries := s.entries
	if entries == nil {
		entries = []journal.Entry{}
	}
	return ok200(document{Format: format, Entries: entries, Digest: digest})
}

// Import restores the service from an exported document, or changes nothing.
func (s *Service) Import(body []byte) fleet.Outcome {
	var doc document
	decoder := json.NewDecoder(bytes.NewReader(body))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&doc); err != nil || decoder.More() {
		return validation("not an export of this service")
	}
	digest, err := digestOf(doc.Entries)
	if err != nil || !importable[doc.Format] || digest != doc.Digest {
		return validation("not an export of this service")
	}
	for i := range doc.Entries {
		if err := canonicalEntry(&doc.Entries[i]); err != nil {
			return validation("not an export of this service")
		}
	}
	state, replies, err := replay(doc.Entries, s.planner)
	if err != nil {
		return validation("the export does not replay: " + err.Error())
	}
	if doc.Format != format {
		horizon := state.Day
		doc.Entries = append(doc.Entries, journal.Entry{Horizon: &horizon})
		state.SetHorizon(horizon)
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if err := s.journal.Replace(doc.Entries); err != nil {
		panic(fmt.Sprintf("journal replace: %v", err))
	}
	s.state, s.replies, s.entries = state, replies, doc.Entries
	return fleet.Outcome{Status: http.StatusNoContent}
}

// replay rebuilds the state and the stored answers from journal entries. Refused requests
// changed nothing, so only their answers are kept; plans are restored from their answers.
func replay(entries []journal.Entry, planner fleet.Planner) (*fleet.State, map[replyKey]reply, error) {
	state, replies := fleet.Empty(), map[replyKey]reply{}
	for i, e := range entries {
		if e.Horizon != nil {
			state.SetHorizon(*e.Horizon)
			continue
		}
		if e.Reset != nil {
			next, err := fleet.Reset(e.Reset)
			if err != nil {
				return nil, nil, fmt.Errorf("entry %d: %w", i, err)
			}
			state, replies = next, map[replyKey]reply{}
			continue
		}
		cmd, err := fleet.Parse(e.Op, e.Caller, e.Target, e.Body, planner)
		if err != nil || !targetExists(state, e.Op, e.Target) || e.Key == "" {
			return nil, nil, fmt.Errorf("entry %d is not a request this service accepted", i)
		}
		if e.Status == http.StatusOK || e.Status == http.StatusCreated {
			if err := redo(state, cmd, e); err != nil {
				return nil, nil, fmt.Errorf("entry %d: %w", i, err)
			}
		}
		replies[replyKey{e.Caller, e.Key}] = reply{path: e.Path, body: string(e.Body),
			status: e.Status, response: e.Response}
	}
	return state, replies, nil
}

// restorer is a command whose answer the journal holds and need not be worked out again.
type restorer interface{ Restore(*fleet.State) }

// redo applies a command that succeeded, checking it succeeds again. Its answer is the one
// the journal holds, which an earlier stage may have worded differently.
func redo(state *fleet.State, cmd fleet.Command, e journal.Entry) error {
	if cmd.Day() < state.Day {
		return fmt.Errorf("day %d is stale", cmd.Day())
	}
	if r, ok := cmd.(restorer); ok {
		r.Restore(state)
	} else if outcome := cmd.Apply(state); outcome.Status != e.Status {
		return fmt.Errorf("answers %d on replay, %d first", outcome.Status, e.Status)
	}
	state.Day = cmd.Day()
	return nil
}

// canonical rewrites JSON with sorted keys and no spacing, so two writings of one value match.
func canonical(raw []byte) ([]byte, error) {
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var value any
	if err := decoder.Decode(&value); err != nil {
		return nil, fmt.Errorf("the body is not valid JSON")
	}
	if decoder.More() {
		return nil, fmt.Errorf("the body holds more than one JSON value")
	}
	return json.Marshal(value)
}

// canonicalEntry rewrites an entry's JSON parts canonically.
func canonicalEntry(e *journal.Entry) error {
	for _, part := range []*json.RawMessage{&e.Reset, &e.Body, &e.Response} {
		if *part == nil {
			continue
		}
		c, err := canonical(*part)
		if err != nil {
			return err
		}
		*part = c
	}
	return nil
}

// digestOf hashes entries in canonical form, however the document was re-encoded on its way.
func digestOf(entries []journal.Entry) (string, error) {
	hash := sha256.New()
	for _, e := range entries {
		if err := canonicalEntry(&e); err != nil {
			return "", err
		}
		line, err := json.Marshal(e)
		if err != nil {
			return "", err
		}
		hash.Write(append(line, '\n'))
	}
	return hex.EncodeToString(hash.Sum(nil)), nil
}
