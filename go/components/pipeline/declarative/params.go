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

// LastScheduleTimestampEnv is the only run input environ key that a
// declarative run accepts. The cron trigger sets it. Other keys can change
// the validated job_specs or the task image.
const LastScheduleTimestampEnv = "LAST_SCHEDULE_TIMESTAMP"

// maxParamsBytes bounds the JSON encoding of the resolved params, which
// travel in the workflow start event next to the interpreter and the spec.
const maxParamsBytes = 256 << 10

// runInputKeys holds the run input keys that a declarative run accepts.
var runInputKeys = map[string]bool{"parameter_map": true, "environ": true, "args": true, "kw_args": true}

// ResolveParams returns the value of each parameter of w for a run with the
// given input: the converted override when present, else the default. It
// checks the input keys, the parameter_map shape, the size limit, each
// override, and each required parameter. A user error returns *Error.
func ResolveParams(w *v2pb.DeclarativeWorkflow, input *types.Struct) (map[string]any, error) {
	fields := input.GetFields()
	if err := checkRunInputKeys(fields); err != nil {
		return nil, err
	}
	overrides, err := parameterMap(w, fields["parameter_map"])
	if err != nil {
		return nil, err
	}
	params := make(map[string]any, len(w.GetParameters()))
	for _, name := range sortedKeys(w.GetParameters()) {
		value, err := resolveParam(name, w.Parameters[name], overrides)
		if err != nil {
			return nil, err
		}
		params[name] = value
	}
	encoded, err := json.Marshal(params)
	if err != nil {
		return nil, fmt.Errorf("marshal params: %w", err)
	}
	if len(encoded) > maxParamsBytes {
		return nil, &Error{Msg: "run input parameter_map is larger than 256 KiB"}
	}
	return params, nil
}

func checkRunInputKeys(fields map[string]*types.Value) error {
	for _, key := range sortedKeys(fields) {
		if !runInputKeys[key] {
			return &Error{Msg: fmt.Sprintf("run input key %s is not supported for declarative pipelines", quoted(key))}
		}
	}
	for _, key := range []string{"args", "kw_args"} {
		if !isEmpty(fields[key]) {
			return &Error{Msg: fmt.Sprintf("run input %s must be empty for declarative pipelines", key)}
		}
	}
	environ := fields["environ"]
	if isEmpty(environ) {
		return nil
	}
	env := environ.GetStructValue()
	if env == nil {
		return &Error{Msg: "run input environ must be a struct"}
	}
	for _, k := range sortedKeys(env.Fields) {
		if k != LastScheduleTimestampEnv {
			return &Error{Msg: fmt.Sprintf("run input environ key %s is not supported for declarative pipelines; only %s is allowed", quoted(k), LastScheduleTimestampEnv)}
		}
	}
	if _, ok := env.Fields[LastScheduleTimestampEnv].GetKind().(*types.Value_StringValue); !ok {
		return &Error{Msg: fmt.Sprintf("run input environ %s must be a string", LastScheduleTimestampEnv)}
	}
	return nil
}

// parameterMap returns the override text of each parameter. Every name must
// be declared by w, and every value must be a string.
func parameterMap(w *v2pb.DeclarativeWorkflow, v *types.Value) (map[string]string, error) {
	var fields map[string]*types.Value
	switch k := v.GetKind().(type) {
	case nil, *types.Value_NullValue:
	case *types.Value_StructValue:
		fields = k.StructValue.GetFields()
	default:
		return nil, &Error{Msg: "run input parameter_map must be a struct"}
	}
	out := make(map[string]string, len(fields))
	for _, name := range sortedKeys(fields) {
		if _, ok := w.GetParameters()[name]; !ok {
			return nil, &Error{Param: Clip(name), Msg: "is not declared by the pipeline"}
		}
		s, ok := fields[name].GetKind().(*types.Value_StringValue)
		if !ok {
			return nil, &Error{Param: name, Msg: "parameter_map value must be a string"}
		}
		out[name] = s.StringValue
	}
	return out, nil
}

// resolveParam does not assume that the spec passed validation, because the
// pipeline can change between trigger and start.
func resolveParam(name string, spec *v2pb.ParameterSpec, overrides map[string]string) (any, error) {
	if spec == nil {
		return nil, &Error{Param: name, Msg: "parameter is not set"}
	}
	convert, ok := converters[spec.Type]
	if !ok {
		return nil, &Error{Param: name, Msg: fmt.Sprintf("type %d is not a known ParameterType", spec.Type)}
	}
	if raw, ok := overrides[name]; ok {
		value, problem := convert(raw)
		if problem != "" {
			return nil, &Error{Param: name, Msg: problem}
		}
		return value, nil
	}
	if spec.Default == nil {
		return nil, &Error{Param: name, Msg: "is required; set it in parameter_map"}
	}
	return toJSON(spec.Default)
}

func sortedKeys[V any](m map[string]V) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

// isEmpty reports whether v is absent, null, an empty list, or an empty struct.
func isEmpty(v *types.Value) bool {
	switch k := v.GetKind().(type) {
	case nil, *types.Value_NullValue:
		return true
	case *types.Value_ListValue:
		return len(k.ListValue.GetValues()) == 0
	case *types.Value_StructValue:
		return len(k.StructValue.GetFields()) == 0
	}
	return false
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
