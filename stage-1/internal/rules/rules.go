// Package rules holds the arithmetic of the spec: versions, ranges, names, fix-by days and
// weights. It has no state.
package rules

import (
	"fmt"
	"regexp"
	"strconv"
)

// Version is MAJOR.MINOR.PATCH (spec §3). Each part has at most 9 digits, so it fits uint32.
type Version [3]uint32

var (
	versionPattern = regexp.MustCompile(`^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$`)
	packagePattern = regexp.MustCompile(`^[a-z0-9][a-z0-9-]{0,63}$`)
	idPattern      = regexp.MustCompile(`^[A-Za-z0-9_.:-]{1,64}$`)
)

// ParseVersion reads a version, reporting whether the text is one.
func ParseVersion(text string) (Version, bool) {
	parts := versionPattern.FindStringSubmatch(text)
	if parts == nil {
		return Version{}, false
	}
	var v Version
	for i := range v {
		n, err := strconv.ParseUint(parts[i+1], 10, 32)
		if err != nil {
			return Version{}, false
		}
		v[i] = uint32(n)
	}
	return v, true
}

// Compare returns -1, 0 or 1 as v is older than, equal to or newer than o.
func (v Version) Compare(o Version) int {
	for i := range v {
		switch {
		case v[i] < o[i]:
			return -1
		case v[i] > o[i]:
			return 1
		}
	}
	return 0
}

// Less reports whether v is older than o.
func (v Version) Less(o Version) bool { return v.Compare(o) < 0 }

func (v Version) String() string { return fmt.Sprintf("%d.%d.%d", v[0], v[1], v[2]) }

// Range is an advisory range (spec §3); a nil bound is open.
type Range struct {
	Introduced *Version
	Fixed      *Version
}

// Contains reports whether v lies inside the range.
func (r Range) Contains(v Version) bool {
	return (r.Introduced == nil || !v.Less(*r.Introduced)) && (r.Fixed == nil || v.Less(*r.Fixed))
}

// Inside reports whether v lies inside any of ranges.
func Inside(v Version, ranges []Range) bool {
	for _, r := range ranges {
		if r.Contains(v) {
			return true
		}
	}
	return false
}

// ValidPackage reports whether name is a package name (spec §3).
func ValidPackage(name string) bool { return packagePattern.MatchString(name) }

// ValidID reports whether id is a team, deployment or advisory id (spec §3).
func ValidID(id string) bool { return idPattern.MatchString(id) }

// FixBy is the fix-by day of an exposure opened on opened to an advisory of severity (spec §9).
func FixBy(opened int64, severity int) int64 {
	switch {
	case severity >= 90:
		return opened + 7
	case severity >= 70:
		return opened + 30
	case severity >= 40:
		return opened + 90
	default:
		return opened + 180
	}
}

// Factors of spec §11.
const (
	ExploitedFactor = 10
	OverdueFactor   = 5
)

// Weight is an open exposure's weight on a day (spec §11).
func Weight(criticality, severity int, exploited, overdue bool) int64 {
	w := int64(criticality) * int64(severity)
	if exploited {
		w *= ExploitedFactor
	}
	if overdue {
		w *= OverdueFactor
	}
	return w
}
