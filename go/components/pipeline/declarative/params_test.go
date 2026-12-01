package declarative

import (
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"github.com/gogo/protobuf/types"
	v2pb "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

func overrides(m map[string]string) *types.Struct {
	fields := map[string]*types.Value{}
	for k, v := range m {
		fields[k] = strVal(v)
	}
	return &types.Struct{Fields: map[string]*types.Value{"parameter_map": structVal(fields)}}
}

func requireDeclError(t *testing.T, err error, want string) {
	t.Helper()
	var declErr *Error
	require.True(t, errors.As(err, &declErr), "not an *Error: %v", err)
	assert.Equal(t, want, err.Error())
}

func TestResolveParamsConvertsOverride(t *testing.T) {
	nested := func(depth int) string { return strings.Repeat("[", depth) + strings.Repeat("]", depth) }
	cases := []struct {
		name string
		typ  v2pb.ParameterType
		raw  string
		want string
	}{
		{"string keeps digits", v2pb.PARAMETER_TYPE_STRING, "123", `"123"`},
		{"string keeps quotes", v2pb.PARAMETER_TYPE_STRING, `"x"`, `"\"x\""`},
		{"string empty", v2pb.PARAMETER_TYPE_STRING, "", `""`},
		{"integer", v2pb.PARAMETER_TYPE_INTEGER, "5", `5`},
		{"integer negative", v2pb.PARAMETER_TYPE_INTEGER, "-7", `-7`},
		{"integer zero", v2pb.PARAMETER_TYPE_INTEGER, "0", `0`},
		{"integer max", v2pb.PARAMETER_TYPE_INTEGER, "9007199254740991", `9007199254740991`},
		{"integer min", v2pb.PARAMETER_TYPE_INTEGER, "-9007199254740991", `-9007199254740991`},
		{"number integral", v2pb.PARAMETER_TYPE_NUMBER, "2", `2`},
		{"number fraction", v2pb.PARAMETER_TYPE_NUMBER, "1.5", `1.5`},
		{"number exponent", v2pb.PARAMETER_TYPE_NUMBER, "-1e3", `-1000`},
		{"boolean true", v2pb.PARAMETER_TYPE_BOOLEAN, "true", `true`},
		{"boolean false", v2pb.PARAMETER_TYPE_BOOLEAN, "false", `false`},
		{"list of ints", v2pb.PARAMETER_TYPE_LIST, "[64,32]", `[64,32]`},
		{"list integral float", v2pb.PARAMETER_TYPE_LIST, "[2.0, 1.5]", `[2,1.5]`},
		{"list exponent is a float", v2pb.PARAMETER_TYPE_LIST, "[1e20]", `[100000000000000000000]`},
		{"list mixed", v2pb.PARAMETER_TYPE_LIST, `["a", true, null, {"k": [1]}]`, `["a",true,null,{"k":[1]}]`},
		{"list empty", v2pb.PARAMETER_TYPE_LIST, " [] ", `[]`},
		{"list depth 32", v2pb.PARAMETER_TYPE_LIST, nested(32), nested(32)},
		{"dict", v2pb.PARAMETER_TYPE_DICT, `{"a": 1, "b": {"c": 2.0}}`, `{"a":1,"b":{"c":2}}`},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			w := &v2pb.DeclarativeWorkflow{Parameters: map[string]*v2pb.ParameterSpec{"p": {Type: c.typ, Required: true}}}
			params, err := ResolveParams(w, overrides(map[string]string{"p": c.raw}))
			require.NoError(t, err)
			got, err := json.Marshal(params["p"])
			require.NoError(t, err)
			assert.Equal(t, c.want, string(got))
		})
	}
}

func TestResolveParamsOverrideHasDefaultForm(t *testing.T) {
	for _, c := range []struct {
		name string
		typ  v2pb.ParameterType
		raw  string
		def  *types.Value
	}{
		{"integer", v2pb.PARAMETER_TYPE_INTEGER, "5", numVal(5)},
		{"number", v2pb.PARAMETER_TYPE_NUMBER, "1.5", numVal(1.5)},
		{"list", v2pb.PARAMETER_TYPE_LIST, `[1, "a"]`, listVal(numVal(1), strVal("a"))},
		{"dict", v2pb.PARAMETER_TYPE_DICT, `{"k": [true]}`, structVal(map[string]*types.Value{"k": listVal(boolVal(true))})},
	} {
		t.Run(c.name, func(t *testing.T) {
			w := &v2pb.DeclarativeWorkflow{Parameters: map[string]*v2pb.ParameterSpec{"p": paramSpec(c.typ, c.def)}}
			fromDefault, err := ResolveParams(w, nil)
			require.NoError(t, err)
			fromOverride, err := ResolveParams(w, overrides(map[string]string{"p": c.raw}))
			require.NoError(t, err)
			assert.Equal(t, fromDefault, fromOverride)
		})
	}
}

func TestResolveParamsRejectsOverride(t *testing.T) {
	nested := func(depth int) string { return strings.Repeat("[", depth) + strings.Repeat("]", depth) }
	cases := []struct {
		name string
		typ  v2pb.ParameterType
		raw  string
		want string
	}{
		{"integer fraction", v2pb.PARAMETER_TYPE_INTEGER, "2.0", `override "2.0" is not an integer`},
		{"integer exponent", v2pb.PARAMETER_TYPE_INTEGER, "1e3", `override "1e3" is not an integer`},
		{"integer space", v2pb.PARAMETER_TYPE_INTEGER, " 5", `override " 5" is not an integer`},
		{"integer hex", v2pb.PARAMETER_TYPE_INTEGER, "0x10", `override "0x10" is not an integer`},
		{"integer leading zero", v2pb.PARAMETER_TYPE_INTEGER, "01", `override "01" is not an integer`},
		{"integer empty", v2pb.PARAMETER_TYPE_INTEGER, "", `override "" is not an integer`},
		{"integer above bound", v2pb.PARAMETER_TYPE_INTEGER, "9007199254740992", `override "9007199254740992" is outside ±9007199254740991`},
		{"integer below bound", v2pb.PARAMETER_TYPE_INTEGER, "-9007199254740992", `override "-9007199254740992" is outside ±9007199254740991`},
		{"integer 30 digits", v2pb.PARAMETER_TYPE_INTEGER, "123456789012345678901234567890", `override "123456789012345678901234567890" is outside ±9007199254740991`},
		{"number Infinity", v2pb.PARAMETER_TYPE_NUMBER, "Infinity", `override "Infinity" is not a number`},
		{"number NaN", v2pb.PARAMETER_TYPE_NUMBER, "NaN", `override "NaN" is not a number`},
		{"number overflow", v2pb.PARAMETER_TYPE_NUMBER, "1e400", `override "1e400" is not a finite number`},
		{"number space", v2pb.PARAMETER_TYPE_NUMBER, " 5", `override " 5" is not a number`},
		{"number underscore", v2pb.PARAMETER_TYPE_NUMBER, "1_0", `override "1_0" is not a number`},
		{"number hex", v2pb.PARAMETER_TYPE_NUMBER, "0x10", `override "0x10" is not a number`},
		{"number empty", v2pb.PARAMETER_TYPE_NUMBER, "", `override "" is not a number`},
		{"boolean title case", v2pb.PARAMETER_TYPE_BOOLEAN, "True", `override "True" is not true or false`},
		{"boolean digit", v2pb.PARAMETER_TYPE_BOOLEAN, "1", `override "1" is not true or false`},
		{"list element above bound", v2pb.PARAMETER_TYPE_LIST, "[9007199254740992]", `override element 9007199254740992 is outside ±9007199254740991`},
		{"list nested element above bound", v2pb.PARAMETER_TYPE_LIST, "[[9007199254740992]]", `override element 9007199254740992 is outside ±9007199254740991`},
		{"list element overflow", v2pb.PARAMETER_TYPE_LIST, "[1e400]", `override element 1e400 is not a finite number`},
		{"list trailing text", v2pb.PARAMETER_TYPE_LIST, "[1] x", `override has text after the JSON value`},
		{"list two values", v2pb.PARAMETER_TYPE_LIST, "[1][2]", `override has text after the JSON value`},
		{"list depth 33", v2pb.PARAMETER_TYPE_LIST, nested(33), `override nests deeper than 32 levels`},
		{"list gets object", v2pb.PARAMETER_TYPE_LIST, `{"a": 1}`, `override must be a JSON array`},
		{"list gets null", v2pb.PARAMETER_TYPE_LIST, "null", `override must be a JSON array`},
		{"list empty", v2pb.PARAMETER_TYPE_LIST, "", `override must be a JSON array`},
		{"list bad syntax", v2pb.PARAMETER_TYPE_LIST, "[1 2]", `override is not valid JSON: invalid character '2' after array element`},
		{"list unclosed", v2pb.PARAMETER_TYPE_LIST, "[1", `override is not valid JSON: unexpected EOF`},
		{"dict duplicate key", v2pb.PARAMETER_TYPE_DICT, `{"a":1,"a":2}`, `override has duplicate key "a"`},
		{"dict escaped duplicate key", v2pb.PARAMETER_TYPE_DICT, `{"a":1,"a":2}`, `override has duplicate key "a"`},
		{"dict nested duplicate key", v2pb.PARAMETER_TYPE_DICT, `{"a":{"b":1,"b":1}}`, `override has duplicate key "b"`},
		{"dict gets array", v2pb.PARAMETER_TYPE_DICT, `[1]`, `override must be a JSON object`},
		{"dict trailing text", v2pb.PARAMETER_TYPE_DICT, `{} {}`, `override has text after the JSON value`},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			w := &v2pb.DeclarativeWorkflow{Parameters: map[string]*v2pb.ParameterSpec{"p": {Type: c.typ, Required: true}}}
			_, err := ResolveParams(w, overrides(map[string]string{"p": c.raw}))
			requireDeclError(t, err, `parameter "p": `+c.want)
		})
	}
}

func TestResolveParamsClipsOverrideText(t *testing.T) {
	raw := strings.Repeat("9", 200)
	w := &v2pb.DeclarativeWorkflow{Parameters: map[string]*v2pb.ParameterSpec{"p": {Type: v2pb.PARAMETER_TYPE_BOOLEAN, Required: true}}}
	_, err := ResolveParams(w, overrides(map[string]string{"p": raw}))
	requireDeclError(t, err, `parameter "p": override "`+strings.Repeat("9", 128)+`..." is not true or false`)
}
