package declarative

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"github.com/gogo/protobuf/jsonpb"
	v2pb "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

func readWorkflow(t *testing.T, path string) *v2pb.DeclarativeWorkflow {
	t.Helper()
	f, err := os.Open(path)
	require.NoError(t, err)
	defer f.Close()
	w := &v2pb.DeclarativeWorkflow{}
	require.NoError(t, jsonpb.Unmarshal(f, w))
	return w
}

func TestWorkflowArgsGolden(t *testing.T) {
	w := readWorkflow(t, filepath.Join("testdata", "inputs", "diamond.spec.json"))
	params, err := ResolveParams(w, nil)
	require.NoError(t, err)
	args, err := WorkflowArgs(w, params)
	require.NoError(t, err)
	got, err := json.Marshal(args)
	require.NoError(t, err)
	want, err := os.ReadFile(filepath.Join("testdata", "inputs", "diamond.json"))
	require.NoError(t, err)
	assert.JSONEq(t, string(want), string(got))
}

func TestWorkflowArgsPassesParams(t *testing.T) {
	args, err := WorkflowArgs(typedDiamond(), map[string]any{"epochs": float64(5)})
	require.NoError(t, err)
	require.Len(t, args, 2)
	assert.Equal(t, map[string]any{"epochs": float64(5)}, args[1])
}
