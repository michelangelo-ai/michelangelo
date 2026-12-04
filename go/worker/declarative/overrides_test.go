package declarative

import (
	"context"
	"regexp"
	"strings"
	"testing"

	"github.com/gogo/protobuf/jsonpb"
	"github.com/gogo/protobuf/types"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/mock"
	"github.com/stretchr/testify/require"
	"go.uber.org/cadence/testsuite"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	pipelinedecl "github.com/michelangelo-ai/michelangelo/go/components/pipeline/declarative"
	cachedoutputact "github.com/michelangelo-ai/michelangelo/go/worker/activities/cachedoutput"
	rayact "github.com/michelangelo-ai/michelangelo/go/worker/activities/ray"
	v2pb "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
)

const overrideSpec = `{
  "schema_version": "v1alpha1",
  "parameters": {
    "epochs": {"type": "PARAMETER_TYPE_INTEGER", "required": true},
    "lr": {"type": "PARAMETER_TYPE_NUMBER", "required": true},
    "layers": {"type": "PARAMETER_TYPE_LIST", "required": true},
    "tag": {"type": "PARAMETER_TYPE_STRING", "required": true}
  },
  "tasks": {"t": {
    "task_function": "core/ray",
    "config": {
      "entry_point": "t.py",
      "kwargs": {
        "epochs": "{{ params.epochs }}",
        "lr": "{{ params.lr }}",
        "layers": "{{ params.layers }}",
        "tag": "{{ params.tag }}"
      }
    }
  }}
}`

var kwargsFlag = regexp.MustCompile(`--kwargs '([^']*)'`)

// TestOverridesReachTask converts overrides as the controller does, runs the
// golden release, and reads the task kwargs from the ray job entrypoint.
func TestOverridesReachTask(t *testing.T) {
	w := &v2pb.DeclarativeWorkflow{}
	require.NoError(t, jsonpb.Unmarshal(strings.NewReader(overrideSpec), w))
	require.NoError(t, pipelinedecl.ValidateAgainst(w, pipelinedecl.DefaultLimits(), parseRelease(t)))
	overrides := map[string]*types.Value{}
	for name, text := range map[string]string{"epochs": "5", "lr": "2", "layers": "[2.0, 1.5]", "tag": "123"} {
		overrides[name] = &types.Value{Kind: &types.Value_StringValue{StringValue: text}}
	}
	params, err := pipelinedecl.ResolveParams(w, &types.Struct{Fields: map[string]*types.Value{
		"parameter_map": {Kind: &types.Value_StructValue{StructValue: &types.Struct{Fields: overrides}}},
	}})
	require.NoError(t, err)
	args, err := pipelinedecl.WorkflowArgs(w, params)
	require.NoError(t, err)

	var entrypoint string
	setup := func(env *testsuite.TestWorkflowEnvironment) {
		env.RegisterActivity(cachedoutputact.Activities.ShouldOverrideCacheForRetry)
		env.RegisterActivity(rayact.Activities.CreateRayCluster)
		env.RegisterActivity(rayact.Activities.SensorRayClusterReadiness)
		env.RegisterActivity(rayact.Activities.CreateRayJob)
		env.RegisterActivity(rayact.Activities.SensorRayJob)
		env.RegisterActivity(rayact.Activities.TerminateCluster)
		env.OnActivity(cachedoutputact.Activities.ShouldOverrideCacheForRetry, mock.Anything, mock.Anything).
			Return(&cachedoutputact.ShouldOverrideCacheForRetryResponse{}, nil)
		env.OnActivity(rayact.Activities.CreateRayCluster, mock.Anything, mock.Anything).Return(
			func(_ context.Context, req v2pb.CreateRayClusterRequest) (*rayact.CreateRayClusterActivityResponse, error) {
				c := *req.RayCluster
				c.Name = "rc"
				return &rayact.CreateRayClusterActivityResponse{RayCluster: &c, ActivityID: c.Name}, nil
			})
		env.OnActivity(rayact.Activities.SensorRayClusterReadiness, mock.Anything, mock.Anything).Return(
			func(_ context.Context, req v2pb.GetRayClusterRequest) (*rayact.SensorRayClusterReadinessResponse, error) {
				c := &v2pb.RayCluster{ObjectMeta: metav1.ObjectMeta{Name: req.Name, Namespace: req.Namespace}}
				c.Status.State = v2pb.RAY_CLUSTER_STATE_READY
				return &rayact.SensorRayClusterReadinessResponse{RayCluster: c, Ready: true}, nil
			})
		env.OnActivity(rayact.Activities.CreateRayJob, mock.Anything, mock.Anything).Return(
			func(_ context.Context, req v2pb.CreateRayJobRequest) (*v2pb.CreateRayJobResponse, error) {
				entrypoint = req.RayJob.Spec.Entrypoint
				j := *req.RayJob
				j.Name = "rc-job"
				return &v2pb.CreateRayJobResponse{RayJob: &j}, nil
			})
		env.OnActivity(rayact.Activities.SensorRayJob, mock.Anything, mock.Anything).Return(
			func(_ context.Context, req v2pb.GetRayJobRequest) (*rayact.SensorRayJobResponse, error) {
				j := &v2pb.RayJob{ObjectMeta: metav1.ObjectMeta{Name: req.Name}}
				j.Status.State = v2pb.RAY_JOB_STATE_FAILED
				return &rayact.SensorRayJobResponse{RayJob: j, Terminal: true}, nil
			})
		env.OnActivity(rayact.Activities.TerminateCluster, mock.Anything, mock.Anything).Return(
			func(_ context.Context, req rayact.TerminateClusterRequest) (*v2pb.UpdateRayClusterResponse, error) {
				c := &v2pb.RayCluster{}
				c.Status.State = v2pb.RAY_CLUSTER_STATE_TERMINATED
				return &v2pb.UpdateRayClusterResponse{RayCluster: c}, nil
			})
	}
	environ := map[string]any{"UF_TASK_IMAGE": "img:1", "UF_STORAGE_URL": "s3://bucket/run", "MA_NAMESPACE": "ns"}
	execStar(t, setup, environ, readFile(t, releaseTar), "", "", args...)

	m := kwargsFlag.FindStringSubmatch(entrypoint)
	require.Len(t, m, 2, "no --kwargs in entrypoint %q", entrypoint)
	assert.Equal(t, `{"epochs":5,"layers":[2,1.5],"lr":2.0,"tag":"123"}`, m[1])
}
