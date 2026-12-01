package declarative

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"regexp"
	"sort"
	"strconv"
	"strings"

	"github.com/gogo/protobuf/types"
	v2pb "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
)

// maxOverrideDepth is the nesting limit of a LIST or DICT override. It equals
// the depth limit of a release schema.
const maxOverrideDepth = 32

var (
	integerText = regexp.MustCompile(`^-?(0|[1-9][0-9]*)$`)
	numberText  = regexp.MustCompile(`^-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?$`)
)

// converter turns the text of a parameter_map value into a value in the form
// that toJSON gives a default, or returns why the text does not convert.
type converter func(raw string) (any, string)

// converters holds the override rules. A type with no entry is unknown.
var converters = map[v2pb.ParameterType]converter{
	v2pb.PARAMETER_TYPE_STRING:  func(raw string) (any, string) { return raw, "" },
	v2pb.PARAMETER_TYPE_INTEGER: convertInteger,
	v2pb.PARAMETER_TYPE_NUMBER:  convertNumber,
	v2pb.PARAMETER_TYPE_BOOLEAN: convertBoolean,
	v2pb.PARAMETER_TYPE_LIST:    func(raw string) (any, string) { return convertJSON(raw, '[', "array") },
	v2pb.PARAMETER_TYPE_DICT:    func(raw string) (any, string) { return convertJSON(raw, '{', "object") },
}

// ResolveParams returns the value of each parameter of w for a run with the
// given input: the converted override when present, else the default.
func ResolveParams(w *v2pb.DeclarativeWorkflow, input *types.Struct) (map[string]any, error) {
	overrides := input.GetFields()["parameter_map"].GetStructValue().GetFields()
	names := make([]string, 0, len(w.GetParameters()))
	for name := range w.GetParameters() {
		names = append(names, name)
	}
	sort.Strings(names)
	params := make(map[string]any, len(names))
	for _, name := range names {
		spec := w.Parameters[name]
		convert := converters[spec.GetType()]
		if v, ok := overrides[name]; ok {
			value, problem := convert(v.GetStringValue())
			if problem != "" {
				return nil, &Error{Param: name, Msg: problem}
			}
			params[name] = value
			continue
		}
		value, err := toJSON(spec.GetDefault())
		if err != nil {
			return nil, err
		}
		params[name] = value
	}
	return params, nil
}

func quoted(raw string) string { return strconv.Quote(Clip(raw)) }

func convertInteger(raw string) (any, string) {
	if !integerText.MatchString(raw) {
		return nil, fmt.Sprintf("override %s is not an integer", quoted(raw))
	}
	// ParseInt returns the int64 bound on overflow, which is outside the limit.
	n, _ := strconv.ParseInt(raw, 10, 64)
	if msg := integralProblem("override", quoted(raw), float64(n)); msg != "" {
		return nil, msg
	}
	return float64(n), ""
}

func convertNumber(raw string) (any, string) {
	if !numberText.MatchString(raw) {
		return nil, fmt.Sprintf("override %s is not a number", quoted(raw))
	}
	f, err := strconv.ParseFloat(raw, 64)
	if err != nil || math.IsInf(f, 0) {
		return nil, fmt.Sprintf("override %s is not a finite number", quoted(raw))
	}
	return f, ""
}

func convertBoolean(raw string) (any, string) {
	switch raw {
	case "true":
		return true, ""
	case "false":
		return false, ""
	}
	return nil, fmt.Sprintf("override %s is not true or false", quoted(raw))
}

// convertJSON decodes raw as one JSON value that opens with open.
func convertJSON(raw string, open json.Delim, kind string) (any, string) {
	dec := json.NewDecoder(strings.NewReader(raw))
	dec.UseNumber()
	tok, err := dec.Token()
	if err != nil || tok != open {
		return nil, "override must be a JSON " + kind
	}
	value, problem := elementProblem(dec, tok, 1)
	if problem != "" {
		return nil, problem
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		return nil, "override has text after the JSON value"
	}
	return value, ""
}

// elementProblem reads the value that starts with tok from dec at the given
// depth. It returns the value in toJSON form, or why it is not valid.
func elementProblem(dec *json.Decoder, tok json.Token, depth int) (any, string) {
	switch t := tok.(type) {
	case json.Delim:
		if depth > maxOverrideDepth {
			return nil, fmt.Sprintf("override nests deeper than %d levels", maxOverrideDepth)
		}
		if t == '[' {
			return arrayProblem(dec, depth)
		}
		return objectProblem(dec, depth)
	case json.Number:
		return numberElement(string(t))
	}
	return tok, ""
}

func arrayProblem(dec *json.Decoder, depth int) (any, string) {
	out := []any{}
	for dec.More() {
		tok, err := dec.Token()
		if err != nil {
			return nil, syntaxProblem(err)
		}
		v, problem := elementProblem(dec, tok, depth+1)
		if problem != "" {
			return nil, problem
		}
		out = append(out, v)
	}
	if _, err := dec.Token(); err != nil {
		return nil, syntaxProblem(err)
	}
	return out, ""
}

func objectProblem(dec *json.Decoder, depth int) (any, string) {
	out := map[string]any{}
	for dec.More() {
		tok, err := dec.Token()
		if err != nil {
			return nil, syntaxProblem(err)
		}
		key, _ := tok.(string)
		if _, dup := out[key]; dup {
			return nil, fmt.Sprintf("override has duplicate key %s", quoted(key))
		}
		if tok, err = dec.Token(); err != nil {
			return nil, syntaxProblem(err)
		}
		v, problem := elementProblem(dec, tok, depth+1)
		if problem != "" {
			return nil, problem
		}
		out[key] = v
	}
	if _, err := dec.Token(); err != nil {
		return nil, syntaxProblem(err)
	}
	return out, ""
}

// numberElement applies the element rule: an integer literal must fit the
// exact integer range of a float64, and any other number must be finite.
func numberElement(text string) (any, string) {
	if !strings.ContainsAny(text, ".eE") {
		n, _ := strconv.ParseInt(text, 10, 64)
		if msg := integralProblem("override element", Clip(text), float64(n)); msg != "" {
			return nil, msg
		}
		return float64(n), ""
	}
	f, err := strconv.ParseFloat(text, 64)
	if err != nil || math.IsInf(f, 0) {
		return nil, fmt.Sprintf("override element %s is not a finite number", Clip(text))
	}
	return f, ""
}

func syntaxProblem(err error) string {
	if errors.Is(err, io.EOF) {
		err = io.ErrUnexpectedEOF
	}
	return "override is not valid JSON: " + err.Error()
}
