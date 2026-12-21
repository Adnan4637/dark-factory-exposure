package rules

import "testing"

func TestParseVersion(t *testing.T) {
	for text, ok := range map[string]bool{
		"0.0.0": true, "1.10.0": true, "999999999.0.1": true,
		"01.0.0": false, "1.0": false, "1.0.0.0": false, "1.0.0 ": false, "1.0.0\n": false,
		"1000000000.0.0": false, "-1.0.0": false, "a.b.c": false, "": false, "1..0": false,
	} {
		if _, got := ParseVersion(text); got != ok {
			t.Errorf("ParseVersion(%q) ok = %v, want %v", text, got, ok)
		}
	}
}

func TestVersionsCompareAsNumbers(t *testing.T) {
	a, _ := ParseVersion("1.9.0")
	b, _ := ParseVersion("1.10.0")
	if !a.Less(b) || b.Less(a) || a.Less(a) {
		t.Fatal("1.9.0 must be older than 1.10.0")
	}
	if b.String() != "1.10.0" {
		t.Fatalf("String() = %q", b.String())
	}
}

func TestRangeBounds(t *testing.T) {
	v := func(s string) *Version { x, _ := ParseVersion(s); return &x }
	r := Range{Introduced: v("1.0.0"), Fixed: v("1.2.0")}
	for text, inside := range map[string]bool{"0.9.9": false, "1.0.0": true, "1.1.9": true, "1.2.0": false} {
		if got := r.Contains(*v(text)); got != inside {
			t.Errorf("%s inside [1.0.0, 1.2.0) = %v, want %v", text, got, inside)
		}
	}
	if !(Range{}).Contains(*v("5.0.0")) {
		t.Error("a range with no bounds holds every version")
	}
}

func TestFixByBands(t *testing.T) {
	for severity, days := range map[int]int64{100: 7, 90: 7, 89: 30, 70: 30, 69: 90, 40: 90, 39: 180, 0: 180} {
		if got := FixBy(10, severity); got != 10+days {
			t.Errorf("FixBy(10, %d) = %d, want %d", severity, got, 10+days)
		}
	}
}

func TestWeight(t *testing.T) {
	if got := Weight(3, 75, true, true); got != 3*75*10*5 {
		t.Fatalf("Weight = %d", got)
	}
}
