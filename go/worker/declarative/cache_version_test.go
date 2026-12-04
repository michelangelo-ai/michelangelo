package declarative

import (
	"context"
	"errors"
	"strings"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/mock"
	"github.com/stretchr/testify/require"
	"go.uber.org/cadence/testsuite"

	cachedoutputact "github.com/michelangelo-ai/michelangelo/go/worker/activities/cachedoutput"
	v2pb "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
)

// lookedUpCacheVersion runs one cache-enabled Ray task with extra added to
// its environ, and returns the cache version that its cache lookup asks for.
// The lookup fails, so the run ends there and creates no cluster.
func lookedUpCacheVersion(t *testing.T, extra map[string]any) string {
	t.Helper()
	var selector string
	setup := func(env *testsuite.TestWorkflowEnvironment) {
		env.RegisterActivity(cachedoutputact.Activities.ShouldOverrideCacheForRetry)
		env.RegisterActivity(cachedoutputact.Activities.ListCachedOutput)
		env.OnActivity(cachedoutputact.Activities.ShouldOverrideCacheForRetry, mock.Anything, mock.Anything).
			Return(&cachedoutputact.ShouldOverrideCacheForRetryResponse{}, nil)
		env.OnActivity(cachedoutputact.Activities.ListCachedOutput, mock.Anything, mock.Anything).Return(
			func(_ context.Context, req v2pb.ListCachedOutputRequest) (*v2pb.ListCachedOutputResponse, error) {
				selector = req.ListOptions.LabelSelector
				return nil, errors.New("end the run after the lookup")
			})
	}
	environ := map[string]any{"UF_TASK_IMAGE": "img:1", "UF_STORAGE_URL": "s3://bucket/run", "MA_NAMESPACE": "ns", "CACHE_ENABLED": "true"}
	for k, v := range extra {
		environ[k] = v
	}
	task := map[string]any{"task_function": "core/ray", "depends_on": []any{}, "config": map[string]any{"entry_point": "t.py"}, "job_specs": nil, "retry": nil}
	execStar(t, setup, environ, casesTar(t), "/ray_cases.star", "run_ray", spec(nil, map[string]any{"t": task}), map[string]any{})

	for _, term := range strings.Split(selector, ",") {
		if version, ok := strings.CutPrefix(term, "michelangelo/uniflow-cache-version="); ok {
			return version
		}
	}
	require.Failf(t, "the lookup has no cache version", "label selector: %q", selector)
	return ""
}

func fileSync(tarballURL, digest string) map[string]any {
	return map[string]any{"UF_FILE_SYNC_TARBALL_URL": tarballURL, "UF_FILE_SYNC_DIGEST": digest}
}

// TestFileSyncChangesRayCacheVersion runs the Ray task wrapper in the worker's
// Starlark interpreter, which is where a run computes its default cache
// version.
func TestFileSyncChangesRayCacheVersion(t *testing.T) {
	unsynced := lookedUpCacheVersion(t, nil)
	synced := lookedUpCacheVersion(t, fileSync("s3://bucket/sync-1.tar.gz", "digest-1"))

	// blake2b-128 of "img:1": results cached before file sync counted must
	// stay reachable.
	assert.Equal(t, "d7c6b4c0b3602527eb1eed631295edc3", unsynced)
	assert.NotEqual(t, unsynced, synced, "synced code reuses the image's results")
	assert.Equal(t, synced, lookedUpCacheVersion(t, fileSync("s3://bucket/sync-2.tar.gz", "digest-1")),
		"a second upload of the same files misses the first upload's results")
	assert.NotEqual(t, synced, lookedUpCacheVersion(t, fileSync("s3://bucket/sync-1.tar.gz", "digest-2")),
		"different files reuse each other's results")
	assert.Equal(t, unsynced, lookedUpCacheVersion(t, map[string]any{"UF_FILE_SYNC_DIGEST": "digest-1"}),
		"a digest with no tarball counts as synced code")
}

func TestFileSyncWithoutDigestKeepsUploadsApart(t *testing.T) {
	unsynced := lookedUpCacheVersion(t, nil)
	first := lookedUpCacheVersion(t, map[string]any{"UF_FILE_SYNC_TARBALL_URL": "s3://bucket/sync-1.tar.gz"})
	second := lookedUpCacheVersion(t, map[string]any{"UF_FILE_SYNC_TARBALL_URL": "s3://bucket/sync-2.tar.gz"})

	assert.NotEqual(t, unsynced, first)
	assert.NotEqual(t, first, second)
	assert.Equal(t, first, lookedUpCacheVersion(t, fileSync("s3://bucket/sync-1.tar.gz", "")),
		"an empty digest counts as a digest")
}

func TestFileSyncLeavesSetCacheVersionAlone(t *testing.T) {
	environ := fileSync("s3://bucket/sync-1.tar.gz", "digest-1")
	environ["CACHE_VERSION"] = "run-1"

	assert.Equal(t, "run-1", lookedUpCacheVersion(t, environ))
}
