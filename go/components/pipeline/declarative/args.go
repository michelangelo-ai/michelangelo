package declarative

import (
	"encoding/json"
	"fmt"

	"github.com/gogo/protobuf/jsonpb"
	gogoproto "github.com/gogo/protobuf/proto"
	v2pb "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
)

// WorkflowArgs returns the interpreter inputs for w: [spec, params].
//
// spec is w in the JSON form of the proto, with proto field names, enum
// names, and every unset field present. params comes from ResolveParams.
func WorkflowArgs(w *v2pb.DeclarativeWorkflow, params map[string]any) ([]any, error) {
	spec, err := toJSON(w)
	if err != nil {
		return nil, err
	}
	return []any{spec, params}, nil
}

func toJSON(m gogoproto.Message) (any, error) {
	s, err := (&jsonpb.Marshaler{OrigName: true, EmitDefaults: true}).MarshalToString(m)
	if err != nil {
		return nil, fmt.Errorf("marshal %T: %w", m, err)
	}
	var v any
	if err := json.Unmarshal([]byte(s), &v); err != nil {
		return nil, fmt.Errorf("unmarshal %T: %w", m, err)
	}
	return v, nil
}
