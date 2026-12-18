package cachedoutput

import (
	"context"
	"mock/github.com/michelangelo-ai/michelangelo/proto-go/api/v2/v2mock"
	"net/http/httptest"
	"testing"
	"time"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	"github.com/cadence-workflow/starlark-worker/service"
	"github.com/cadence-workflow/starlark-worker/test/types"
	"github.com/golang/mock/gomock"
	"github.com/michelangelo-ai/michelangelo/go/worker/runnertoken"
	v2pb "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
	"github.com/stretchr/testify/suite"
)

// testRunID is the RunID both the Cadence and Temporal test suites stamp on
// activity.GetInfo(ctx).WorkflowExecution.
const testRunID = "default-test-run-id"

type Suite struct {
	suite.Suite
	act                    *activities
	server                 *httptest.Server
	t                      *testing.T
	activitySuite          types.StarTestActivitySuite
	mockCachedOutput       *v2mock.MockCachedOutputServiceYARPCClient
	mockPipelineRunService *v2mock.MockPipelineRunServiceYARPCClient
}

func TestITCadence(t *testing.T) {
	suite.Run(t, &Suite{
		activitySuite: service.NewCadTestActivitySuite(),
		t:             t,
	})
}

func TestITTemporal(t *testing.T) {
	suite.Run(t, &Suite{
		activitySuite: service.NewTempTestActivitySuite(),
		t:             t,
	})
}

func (r *Suite) SetupSuite() {
	ctrl := gomock.NewController(r.t)
	r.mockCachedOutput = v2mock.NewMockCachedOutputServiceYARPCClient(ctrl)
	r.mockPipelineRunService = v2mock.NewMockPipelineRunServiceYARPCClient(ctrl)
	r.act = &activities{
		cachedOutput:       r.mockCachedOutput,
		pipelineRunService: r.mockPipelineRunService,
	}
	r.activitySuite.RegisterActivity(r.act)
}
func (r *Suite) TearDownSuite() {}

func (r *Suite) BeforeTest(_, _ string) {}

func (r *Suite) Test_Get_Success() {
	request := &v2pb.GetCachedOutputRequest{
		Name:       "test",
		Namespace:  "default",
		GetOptions: nil,
	}
	r.mockCachedOutput.EXPECT().GetCachedOutput(gomock.Any(), request).Return(&v2pb.GetCachedOutputResponse{
		CachedOutput: &v2pb.CachedOutput{
			ObjectMeta: metav1.ObjectMeta{
				Name:      "test",
				Namespace: "default",
			},
		},
	}, nil)
	val, err := r.activitySuite.ExecuteActivity(Activities.GetCachedOutput, *request)
	r.Require().NoError(err)
	r.Require().True(val.HasValue())

	var res v2pb.GetCachedOutputResponse
	r.Require().NoError(val.Get(&res))
	r.Require().Equal("test", res.GetCachedOutput().Name)
	r.Require().Equal("default", res.GetCachedOutput().Namespace)
}

// Test_List_NewestFirstBounded checks that ListCachedOutput keeps Limit away
// from the server, which applies LIMIT without ORDER BY, and instead returns the
// newest Limit items itself.
func (r *Suite) Test_List_NewestFirstBounded() {
	item := func(name string, created time.Time) v2pb.CachedOutput {
		return v2pb.CachedOutput{ObjectMeta: metav1.ObjectMeta{
			Name: name, Namespace: "default", CreationTimestamp: metav1.Time{Time: created},
		}}
	}
	t0 := time.Date(2025, 5, 1, 0, 0, 0, 0, time.UTC)
	request := v2pb.ListCachedOutputRequest{
		Namespace:   "default",
		ListOptions: &metav1.ListOptions{LabelSelector: "k=v", Limit: 2},
	}
	r.mockCachedOutput.EXPECT().ListCachedOutput(gomock.Any(), gomock.Any()).
		DoAndReturn(func(_ context.Context, req *v2pb.ListCachedOutputRequest, _ ...interface{}) (*v2pb.ListCachedOutputResponse, error) {
			r.Require().Equal("k=v", req.ListOptions.LabelSelector)
			r.Require().Zero(req.ListOptions.Limit, "the server must not apply the limit")
			return &v2pb.ListCachedOutputResponse{CachedOutputList: &v2pb.CachedOutputList{Items: []v2pb.CachedOutput{
				item("old", t0), item("newest", t0.Add(2*time.Hour)), item("mid", t0.Add(time.Hour)),
			}}}, nil
		})
	// Call the activity directly: the Temporal test data converter cannot round-trip
	// metav1.Time in the result, and the ordering logic needs no activity context.
	res, err := r.act.ListCachedOutput(context.Background(), request)
	r.Require().NoError(err)
	names := []string{}
	for _, it := range res.CachedOutputList.Items {
		names = append(names, it.Name)
	}
	r.Require().Equal([]string{"newest", "mid"}, names)
	// The caller's request is not changed.
	r.Require().EqualValues(2, request.ListOptions.Limit)
}

// Test_List_NoLimitPassesThrough checks that without a limit every item comes back, newest first.
func (r *Suite) Test_List_NoLimitPassesThrough() {
	request := v2pb.ListCachedOutputRequest{Namespace: "default"}
	r.mockCachedOutput.EXPECT().ListCachedOutput(gomock.Any(), gomock.Any()).
		Return(&v2pb.ListCachedOutputResponse{CachedOutputList: &v2pb.CachedOutputList{Items: []v2pb.CachedOutput{
			{ObjectMeta: metav1.ObjectMeta{Name: "a"}}, {ObjectMeta: metav1.ObjectMeta{Name: "b"}},
		}}}, nil)
	val, err := r.activitySuite.ExecuteActivity(Activities.ListCachedOutput, request)
	r.Require().NoError(err)
	var res v2pb.ListCachedOutputResponse
	r.Require().NoError(val.Get(&res))
	r.Require().Len(res.CachedOutputList.Items, 2)
}

func (r *Suite) Test_ShouldOverrideCacheForRetry_NoRetryInfo() {
	r.mockPipelineRunService.EXPECT().GetPipelineRun(gomock.Any(), gomock.Any()).DoAndReturn(
		func(_ context.Context, req *v2pb.GetPipelineRunRequest, _ ...interface{}) (*v2pb.GetPipelineRunResponse, error) {
			r.Require().Equal("default", req.Namespace)
			return &v2pb.GetPipelineRunResponse{PipelineRun: &v2pb.PipelineRun{}}, nil
		})

	request := ShouldOverrideCacheForRetryRequest{Namespace: "default", TaskPath: "a.b.task_a", TaskName: "task_a"}
	val, err := r.activitySuite.ExecuteActivity(Activities.ShouldOverrideCacheForRetry, request)
	r.Require().NoError(err)

	var res ShouldOverrideCacheForRetryResponse
	r.Require().NoError(val.Get(&res))
	r.Require().False(res.HasOverride)
	r.Require().NotEmpty(res.ActivityID)
}

func (r *Suite) Test_ShouldOverrideCacheForRetry_PropagatesNamespaceOnContext() {
	r.mockPipelineRunService.EXPECT().GetPipelineRun(gomock.Any(), gomock.Any()).DoAndReturn(
		func(ctx context.Context, _ *v2pb.GetPipelineRunRequest, _ ...interface{}) (*v2pb.GetPipelineRunResponse, error) {
			ns, ok := runnertoken.NamespaceFromContext(ctx)
			r.Require().True(ok, "namespace must be set on the outbound ctx")
			r.Require().Equal("project-ns", ns)
			return &v2pb.GetPipelineRunResponse{PipelineRun: &v2pb.PipelineRun{}}, nil
		})

	request := ShouldOverrideCacheForRetryRequest{Namespace: "project-ns", TaskPath: "a.b.task_a", TaskName: "task_a"}
	_, err := r.activitySuite.ExecuteActivity(Activities.ShouldOverrideCacheForRetry, request)
	r.Require().NoError(err)
}

func (r *Suite) Test_ShouldOverrideCacheForRetry_RetryTarget_KeepsCacheOff() {
	pipelineRun := &v2pb.PipelineRun{
		Spec: v2pb.PipelineRunSpec{
			RetryInfo: &v2pb.RetryInfo{ActivityId: "act-1", WorkflowRunId: "old-run-id"},
		},
		Status: v2pb.PipelineRunStatus{
			WorkflowRunId: testRunID,
			Steps: []*v2pb.PipelineRunStepInfo{
				{
					Name: "Execute Workflow",
					SubSteps: []*v2pb.PipelineRunStepInfo{
						{Name: "a.b.task_a", DisplayName: "task_a", ActivityId: "act-1"},
						{Name: "a.b.task_b", DisplayName: "task_b", ActivityId: "act-2"},
					},
				},
			},
		},
	}
	r.mockPipelineRunService.EXPECT().GetPipelineRun(gomock.Any(), gomock.Any()).Return(
		&v2pb.GetPipelineRunResponse{PipelineRun: pipelineRun}, nil)

	request := ShouldOverrideCacheForRetryRequest{Namespace: "default", TaskPath: "a.b.task_a", TaskName: "task_a"}
	val, err := r.activitySuite.ExecuteActivity(Activities.ShouldOverrideCacheForRetry, request)
	r.Require().NoError(err)

	var res ShouldOverrideCacheForRetryResponse
	r.Require().NoError(val.Get(&res))
	r.Require().True(res.HasOverride)
	r.Require().NotEmpty(res.ActivityID)
	r.Require().False(res.UseCache)
}

func (r *Suite) Test_ShouldOverrideCacheForRetry_Sibling_TurnsCacheOn() {
	pipelineRun := &v2pb.PipelineRun{
		Spec: v2pb.PipelineRunSpec{
			RetryInfo: &v2pb.RetryInfo{ActivityId: "act-1", WorkflowRunId: "old-run-id"},
		},
		Status: v2pb.PipelineRunStatus{
			WorkflowRunId: testRunID,
			Steps: []*v2pb.PipelineRunStepInfo{
				{
					Name: "Execute Workflow",
					SubSteps: []*v2pb.PipelineRunStepInfo{
						{Name: "a.b.task_a", DisplayName: "task_a", ActivityId: "act-1"},
						{Name: "a.b.task_b", DisplayName: "task_b", ActivityId: "act-2"},
					},
				},
			},
		},
	}
	r.mockPipelineRunService.EXPECT().GetPipelineRun(gomock.Any(), gomock.Any()).Return(
		&v2pb.GetPipelineRunResponse{PipelineRun: pipelineRun}, nil)

	request := ShouldOverrideCacheForRetryRequest{Namespace: "default", TaskPath: "a.b.task_b", TaskName: "task_b"}
	val, err := r.activitySuite.ExecuteActivity(Activities.ShouldOverrideCacheForRetry, request)
	r.Require().NoError(err)

	var res ShouldOverrideCacheForRetryResponse
	r.Require().NoError(val.Get(&res))
	r.Require().True(res.HasOverride)
	r.Require().NotEmpty(res.ActivityID)
	r.Require().True(res.UseCache)
}

func (r *Suite) Test_ShouldOverrideCacheForRetry_TargetMissingFromStatus_NoOverride() {
	// After a reset, status.steps is rebuilt from the new run's progress, so a
	// sibling can ask before the retry target has reported. The target can't be
	// identified then; it must not be treated as a sibling (which would let it
	// replay its cached output and skip execution).
	pipelineRun := &v2pb.PipelineRun{
		Spec: v2pb.PipelineRunSpec{
			RetryInfo: &v2pb.RetryInfo{ActivityId: "act-1", WorkflowRunId: "old-run-id"},
		},
		Status: v2pb.PipelineRunStatus{
			WorkflowRunId: testRunID,
			Steps: []*v2pb.PipelineRunStepInfo{
				{Name: "a.b.task_b", DisplayName: "task_b", ActivityId: "act-2"},
			},
		},
	}
	r.mockPipelineRunService.EXPECT().GetPipelineRun(gomock.Any(), gomock.Any()).Return(
		&v2pb.GetPipelineRunResponse{PipelineRun: pipelineRun}, nil)

	request := ShouldOverrideCacheForRetryRequest{Namespace: "default", TaskPath: "a.b.task_a", TaskName: "task_a"}
	val, err := r.activitySuite.ExecuteActivity(Activities.ShouldOverrideCacheForRetry, request)
	r.Require().NoError(err)

	var res ShouldOverrideCacheForRetryResponse
	r.Require().NoError(val.Get(&res))
	r.Require().False(res.HasOverride)
	r.Require().False(res.UseCache)
	r.Require().NotEmpty(res.ActivityID)
}

func (r *Suite) Test_ShouldOverrideCacheForRetry_PendingRetry_NoOverride() {
	// Retry requested but not yet processed: retryInfo.workflowRunId still equals
	// status.workflowRunId, so the reset hasn't happened.
	pipelineRun := &v2pb.PipelineRun{
		Spec: v2pb.PipelineRunSpec{
			RetryInfo: &v2pb.RetryInfo{ActivityId: "act-1", WorkflowRunId: testRunID},
		},
		Status: v2pb.PipelineRunStatus{
			WorkflowRunId: testRunID,
			Steps: []*v2pb.PipelineRunStepInfo{
				{Name: "a.b.task_b", DisplayName: "task_b", ActivityId: "act-2"},
			},
		},
	}
	r.mockPipelineRunService.EXPECT().GetPipelineRun(gomock.Any(), gomock.Any()).Return(
		&v2pb.GetPipelineRunResponse{PipelineRun: pipelineRun}, nil)

	request := ShouldOverrideCacheForRetryRequest{Namespace: "default", TaskPath: "a.b.task_b", TaskName: "task_b"}
	val, err := r.activitySuite.ExecuteActivity(Activities.ShouldOverrideCacheForRetry, request)
	r.Require().NoError(err)

	var res ShouldOverrideCacheForRetryResponse
	r.Require().NoError(val.Get(&res))
	r.Require().False(res.HasOverride)
	r.Require().NotEmpty(res.ActivityID)
}

func (r *Suite) Test_ShouldOverrideCacheForRetry_StatusLagsBehindReset_StillOverrides() {
	// The reset run makes its cache decisions before the controller writes the
	// new run ID back to status, so status.workflowRunId may still equal the
	// (old) run named by retryInfo. The decision must key off the live RunID.
	pipelineRun := &v2pb.PipelineRun{
		Spec: v2pb.PipelineRunSpec{
			RetryInfo: &v2pb.RetryInfo{ActivityId: "act-1", WorkflowRunId: "old-run-id"},
		},
		Status: v2pb.PipelineRunStatus{
			WorkflowRunId: "old-run-id",
			Steps: []*v2pb.PipelineRunStepInfo{
				{Name: "a.b.task_a", DisplayName: "task_a", ActivityId: "act-1"},
				{Name: "a.b.task_b", DisplayName: "task_b", ActivityId: "act-2"},
			},
		},
	}
	r.mockPipelineRunService.EXPECT().GetPipelineRun(gomock.Any(), gomock.Any()).Return(
		&v2pb.GetPipelineRunResponse{PipelineRun: pipelineRun}, nil)

	request := ShouldOverrideCacheForRetryRequest{Namespace: "default", TaskPath: "a.b.task_b", TaskName: "task_b"}
	val, err := r.activitySuite.ExecuteActivity(Activities.ShouldOverrideCacheForRetry, request)
	r.Require().NoError(err)

	var res ShouldOverrideCacheForRetryResponse
	r.Require().NoError(val.Get(&res))
	r.Require().True(res.HasOverride)
	r.Require().True(res.UseCache)
	r.Require().NotEmpty(res.ActivityID)
}
