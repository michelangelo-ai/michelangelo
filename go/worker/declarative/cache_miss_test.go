package declarative

import (
	"context"
	"encoding/json"
	"sync"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/mock"
	"github.com/stretchr/testify/require"
	cadclient "go.uber.org/cadence"
	"go.uber.org/cadence/testsuite"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	cachedoutputact "github.com/michelangelo-ai/michelangelo/go/worker/activities/cachedoutput"
	sparkact "github.com/michelangelo-ai/michelangelo/go/worker/activities/spark"
	storageact "github.com/michelangelo-ai/michelangelo/go/worker/activities/storage"
	apipb "github.com/michelangelo-ai/michelangelo/proto-go/api"
	v2pb "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
)

// TestSparkCacheHitReadsResultBeforeSkipping runs one spark task with caching
// on and a CachedOutput record that matches it. When the cached result blob is
// still there the task is SKIPPED and no job is created. When the blob is gone
// the record counts as a cache miss: no SKIPPED is reported, the job runs and
// a fresh CachedOutput is written.
func TestSparkCacheHitReadsResultBeforeSkipping(t *testing.T) {
	const cachedURI = "s3://bucket/cache/old.json"
	for _, tc := range []struct {
		name       string
		found      bool
		jobs       int
		cacheWrite int
	}{
		{name: "blob present", found: true, jobs: 0, cacheWrite: 0},
		{name: "blob gone", found: false, jobs: 1, cacheWrite: 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			// Activity mocks run in their own goroutines.
			var mu sync.Mutex
			var readIfExists []string
			jobs, cacheWrites := 0, 0
			setup := func(env *testsuite.TestWorkflowEnvironment) {
				env.RegisterActivity(cachedoutputact.Activities.ShouldOverrideCacheForRetry)
				env.RegisterActivity(cachedoutputact.Activities.ListCachedOutput)
				env.RegisterActivity(cachedoutputact.Activities.CreateCachedOutput)
				env.RegisterActivity(storageact.Activities.ReadIfExists)
				env.RegisterActivity(storageact.Activities.Read)
				env.RegisterActivity(sparkact.Activities.CreateSparkJob)
				env.RegisterActivity(sparkact.Activities.SensorSparkJob)

				env.OnActivity(cachedoutputact.Activities.ShouldOverrideCacheForRetry, mock.Anything, mock.Anything).
					Return(&cachedoutputact.ShouldOverrideCacheForRetryResponse{}, nil)
				record := v2pb.CachedOutput{ObjectMeta: metav1.ObjectMeta{Name: "uf-vars-old", Namespace: "ns"}}
				record.Spec.StorageUri = cachedURI
				env.OnActivity(cachedoutputact.Activities.ListCachedOutput, mock.Anything, mock.Anything).
					Return(&v2pb.ListCachedOutputResponse{CachedOutputList: &v2pb.CachedOutputList{Items: []v2pb.CachedOutput{record}}}, nil)
				env.OnActivity(storageact.Activities.ReadIfExists, mock.Anything, mock.Anything).Return(
					func(_ context.Context, url string) (*storageact.ReadIfExistsResult, error) {
						mu.Lock()
						readIfExists = append(readIfExists, url)
						mu.Unlock()
						if !tc.found {
							return &storageact.ReadIfExistsResult{Found: false}, nil
						}
						return &storageact.ReadIfExistsResult{Found: true, Value: map[string]any{"from": "cache"}}, nil
					})
				// The result read after a job runs stays a plain Read.
				env.OnActivity(storageact.Activities.Read, mock.Anything, mock.Anything).Return(map[string]any{"from": "job"}, nil)
				env.OnActivity(cachedoutputact.Activities.CreateCachedOutput, mock.Anything, mock.Anything).Return(
					func(_ context.Context, _ v2pb.CreateCachedOutputRequest) (*v2pb.CreateCachedOutputResponse, error) {
						mu.Lock()
						cacheWrites++
						mu.Unlock()
						return &v2pb.CreateCachedOutputResponse{CachedOutput: &v2pb.CachedOutput{}}, nil
					})
				env.OnActivity(sparkact.Activities.CreateSparkJob, mock.Anything, mock.Anything).Return(
					func(_ context.Context, req v2pb.CreateSparkJobRequest) (*sparkact.CreateSparkJobActivityResponse, error) {
						mu.Lock()
						jobs++
						mu.Unlock()
						j := *req.SparkJob
						j.Name = "sp-t"
						return &sparkact.CreateSparkJobActivityResponse{SparkJob: &j, ActivityID: j.Name}, nil
					})
				env.OnActivity(sparkact.Activities.SensorSparkJob, mock.Anything, mock.Anything).Return(
					func(_ context.Context, req v2pb.GetSparkJobRequest) (*sparkact.SensorSparkJobResponse, error) {
						j := &v2pb.SparkJob{ObjectMeta: metav1.ObjectMeta{Name: req.Name}}
						j.Status.StatusConditions = []*apipb.Condition{{Type: "Succeeded", Status: apipb.CONDITION_STATUS_TRUE}}
						return &sparkact.SensorSparkJobResponse{SparkJob: j, Terminal: true}, nil
					})
			}

			task := map[string]any{"task_function": "core/spark", "depends_on": []any{}, "config": map[string]any{"entry_point": "t.py"}, "job_specs": nil, "retry": nil}
			environ := map[string]any{"UF_TASK_IMAGE": "img:1", "UF_STORAGE_URL": "s3://bucket/run", "MA_NAMESPACE": "ns", "CACHE_ENABLED": "true"}
			env := execStar(t, setup, environ, casesTar(t), "/spark_cases.star", "run_spark", spec(nil, map[string]any{"t": task}), map[string]any{})
			if err := env.GetWorkflowError(); err != nil {
				var ce *cadclient.CustomError
				require.ErrorAs(t, err, &ce)
				var details map[string]any
				require.NoError(t, ce.Details(&details))
				require.Fail(t, "workflow failed", "%v", details["error"])
			}

			q, err := env.QueryWorkflow("task_progress")
			require.NoError(t, err)
			var progress []string
			require.NoError(t, q.Get(&progress))
			var states []string
			for _, line := range progress {
				var p struct {
					TaskState string `json:"task_state"`
				}
				require.NoError(t, json.Unmarshal([]byte(line), &p), line)
				states = append(states, p.TaskState)
			}
			if tc.found {
				assert.Equal(t, []string{skipped}, states)
			} else {
				assert.NotContains(t, states, skipped, "a missing cached result must not be reported as a cache hit")
				require.NotEmpty(t, states)
				assert.Equal(t, succeeded, states[len(states)-1])
			}

			mu.Lock()
			defer mu.Unlock()
			assert.Equal(t, []string{cachedURI}, readIfExists, "the cached result is read exactly once, before any SKIPPED report")
			assert.Equal(t, tc.jobs, jobs)
			assert.Equal(t, tc.cacheWrite, cacheWrites)
		})
	}
}
