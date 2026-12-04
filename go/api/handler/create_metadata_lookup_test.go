package handler

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"github.com/go-logr/logr/funcr"
	"github.com/golang/mock/gomock"
	"github.com/michelangelo-ai/michelangelo/go/storage"
	"github.com/michelangelo-ai/michelangelo/go/storage/storagemocks"
	v2pb "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"github.com/uber-go/tally"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	apiErrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime/schema"
	"k8s.io/client-go/kubernetes/scheme"
	"sigs.k8s.io/controller-runtime/pkg/client/fake"
)

func TestCreate_metadataLookupError(t *testing.T) {
	const lookupLog = "Metadata storage lookup failed during create, continuing to create in K8s/ETCD"
	const lookupCounter = "test.createMetadataLookupErrors"

	tests := []struct {
		name         string
		lookupErr    error
		wantLogs     []map[string]interface{}
		wantCounters map[string]int64
	}{
		{
			name:         "grpc not found proceeds silently",
			lookupErr:    status.Error(codes.NotFound, "object not found: project01/jobC"),
			wantLogs:     []map[string]interface{}{},
			wantCounters: map[string]int64{},
		},
		{
			name:         "k8s not found proceeds silently",
			lookupErr:    apiErrors.NewNotFound(schema.GroupResource{Resource: "rayjobs"}, "jobC"),
			wantLogs:     []map[string]interface{}{},
			wantCounters: map[string]int64{},
		},
		{
			name:      "internal error is logged and counted, create proceeds",
			lookupErr: status.Error(codes.Internal, "failed to query object: connection refused"),
			wantLogs: []map[string]interface{}{{
				"msg": lookupLog, "kind": "RayJob", "namespace": "project01", "name": "jobC",
				"code": "Internal", "error": "rpc error: code = Internal desc = failed to query object: connection refused",
			}},
			wantCounters: map[string]int64{lookupCounter + "+code=Internal,kind=RayJob": 1},
		},
		{
			name:      "non-grpc error is logged and counted as unknown, create proceeds",
			lookupErr: errors.New("driver: bad connection"),
			wantLogs: []map[string]interface{}{{
				"msg": lookupLog, "kind": "RayJob", "namespace": "project01", "name": "jobC",
				"code": "Unknown", "error": "driver: bad connection",
			}},
			wantCounters: map[string]int64{lookupCounter + "+code=Unknown,kind=RayJob": 1},
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			require.NoError(t, v2pb.AddToScheme(scheme.Scheme))
			k8sClient := fake.NewClientBuilder().WithScheme(scheme.Scheme).Build()

			ctrl := gomock.NewController(t)
			metadataStorage := storagemocks.NewMockMetadataStorage(ctrl)
			metadataStorage.EXPECT().
				GetByName(gomock.Any(), "project01", "jobC", gomock.Any()).
				Return(tt.lookupErr).Times(1)

			var entries []map[string]interface{}
			logger := funcr.NewJSON(func(entry string) {
				var fields map[string]interface{}
				require.NoError(t, json.Unmarshal([]byte(entry), &fields))
				entries = append(entries, fields)
			}, funcr.Options{})
			scope := tally.NewTestScope("test", nil)

			handler, err := NewAPIHandlerBuilder().
				WithK8sClient(k8sClient).
				WithMetadataStorage(metadataStorage, storage.MetadataStorageConfig{EnableMetadataStorage: true}).
				WithBlobStorage(storagemocks.NewMockBlobStorage(ctrl)).
				WithLogger(logger).
				WithMetrics(scope).
				Build()
			require.NoError(t, err)

			job := &v2pb.RayJob{
				ObjectMeta: metav1.ObjectMeta{Namespace: "project01", Name: "jobC"},
				Spec:       v2pb.RayJobSpec{JobId: "jobC"},
			}
			require.NoError(t, handler.Create(context.Background(), job, &metav1.CreateOptions{}))

			assert.Equal(t, tt.wantLogs, lookupLogs(entries))
			assert.Equal(t, tt.wantCounters, lookupCounters(scope.Snapshot(), "test.createMetadataLookupErrors"))
		})
	}
}

// lookupLogs returns the fields of the metadata lookup warning entries among all captured log entries.
func lookupLogs(entries []map[string]interface{}) []map[string]interface{} {
	logs := []map[string]interface{}{}
	for _, entry := range entries {
		msg, _ := entry["msg"].(string)
		if !strings.HasPrefix(msg, "Metadata storage lookup failed") {
			continue
		}
		logs = append(logs, map[string]interface{}{
			"msg": msg, "kind": entry["kind"], "namespace": entry["namespace"], "name": entry["name"],
			"code": entry["code"], "error": entry["error"],
		})
	}
	return logs
}

// lookupCounters returns the snapshot counters whose key starts with prefix.
func lookupCounters(snapshot tally.Snapshot, prefix string) map[string]int64 {
	counters := map[string]int64{}
	for key, counter := range snapshot.Counters() {
		if strings.HasPrefix(key, prefix) {
			counters[key] = counter.Value()
		}
	}
	return counters
}
