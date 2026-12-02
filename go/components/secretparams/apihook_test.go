package secretparams

import (
	"context"
	"fmt"
	"strings"
	"testing"

	pbtypes "github.com/gogo/protobuf/types"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"github.com/uber-go/tally"
	"go.uber.org/config"
	"go.uber.org/zap"
	"go.uber.org/zap/zaptest/observer"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"

	v2 "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
)

func triggerRunWithSecret() *v2.TriggerRun {
	return &v2.TriggerRun{
		ObjectMeta: metav1.ObjectMeta{Namespace: "ws", Name: "trigger-1"},
		Spec: v2.TriggerRunSpec{Trigger: &v2.Trigger{ParametersMap: map[string]*v2.PipelineExecutionParameters{
			"default": {KwArgs: obj(map[string]*pbtypes.Value{"db_password": str(fakeValue)})},
		}}},
	}
}

func pipelineRunWithSecret(labels map[string]string) *v2.PipelineRun {
	return &v2.PipelineRun{
		ObjectMeta: metav1.ObjectMeta{Namespace: "ws", Name: "run-1", Labels: labels},
		Spec:       v2.PipelineRunSpec{Input: obj(map[string]*pbtypes.Value{"db_password": str(fakeValue)})},
	}
}

func newChecker(mode Mode) (checker, *observer.ObservedLogs, tally.TestScope) {
	core, logs := observer.New(zap.WarnLevel)
	scope := tally.NewTestScope("", nil)
	return checker{logger: zap.New(core), scope: scope, conf: Config{
		Mode:    mode,
		DocsURL: "https://docs.example.invalid/secrets",
	}}, logs, scope
}

func TestTriggerRunHookModes(t *testing.T) {
	tests := []struct {
		mode     Mode
		wantErr  bool
		wantLogs int
	}{
		{ModeOff, false, 0},
		{ModeWarn, false, 1},
		{ModeEnforce, true, 1},
	}
	for _, tt := range tests {
		t.Run(string(tt.mode), func(t *testing.T) {
			c, logs, _ := newChecker(tt.mode)
			hook := triggerRunHook{checker: c}

			createErr := hook.BeforeCreate(context.Background(), &v2.CreateTriggerRunRequest{TriggerRun: triggerRunWithSecret()})
			updateErr := hook.BeforeUpdate(context.Background(), &v2.UpdateTriggerRunRequest{TriggerRun: triggerRunWithSecret()})

			for _, err := range []error{createErr, updateErr} {
				if tt.wantErr {
					require.Error(t, err)
					assert.Equal(t, codes.InvalidArgument, status.Code(err))
					assert.Contains(t, err.Error(), `"db_password"`)
					assert.Contains(t, err.Error(), "https://docs.example.invalid/secrets")
					assert.NotContains(t, err.Error(), fakeValue)
				} else {
					assert.NoError(t, err)
				}
			}
			assert.Equal(t, 2*tt.wantLogs, logs.Len())
		})
	}
}

func TestFindingsAreLoggedWithoutValues(t *testing.T) {
	c, logs, scope := newChecker(ModeWarn)

	err := triggerRunHook{checker: c}.BeforeCreate(context.Background(),
		&v2.CreateTriggerRunRequest{TriggerRun: triggerRunWithSecret()})

	require.NoError(t, err)
	require.Equal(t, 1, logs.Len())
	entry := logs.All()[0]
	fields := entry.ContextMap()
	assert.Equal(t, []interface{}{"db_password"}, fields["keys"])
	assert.Equal(t, "ws", fields["namespace"])
	assert.Equal(t, "trigger-1", fields["name"])
	for k, v := range fields {
		assert.NotContains(t, fmt.Sprint(v), fakeValue, "field %s leaks the value", k)
	}
	assert.NotContains(t, entry.Message, fakeValue)
	assert.Len(t, scope.Snapshot().Counters(), 1)
}

func TestNoFindingsNoLogs(t *testing.T) {
	c, logs, _ := newChecker(ModeEnforce)
	tr := triggerRunWithSecret()
	tr.Spec.Trigger.ParametersMap["default"].KwArgs = obj(map[string]*pbtypes.Value{"db_vault_secret_path": str("secret/x")})

	err := triggerRunHook{checker: c}.BeforeCreate(context.Background(), &v2.CreateTriggerRunRequest{TriggerRun: tr})

	assert.NoError(t, err)
	assert.Equal(t, 0, logs.Len())
}

func TestPipelineRunHookEnforcesScheduledRuns(t *testing.T) {
	c, logs, _ := newChecker(ModeEnforce)
	hook := pipelineRunHook{checker: c}

	adHocErr := hook.BeforeCreate(context.Background(),
		&v2.CreatePipelineRunRequest{PipelineRun: pipelineRunWithSecret(nil)})
	scheduledErr := hook.BeforeCreate(context.Background(),
		&v2.CreatePipelineRunRequest{PipelineRun: pipelineRunWithSecret(map[string]string{
			"pipelinerun.michelangelo/triggered-by": "trigger-1",
		})})

	assert.Equal(t, codes.InvalidArgument, status.Code(adHocErr))
	assert.Equal(t, codes.InvalidArgument, status.Code(scheduledErr), "no exemption for trigger-dispatched runs")
	assert.Equal(t, 2, logs.Len())
}

func TestPipelineRunUpdatesAreNotScanned(t *testing.T) {
	c, logs, _ := newChecker(ModeEnforce)

	err := pipelineRunHook{checker: c}.BeforeUpdate(context.Background(),
		&v2.UpdatePipelineRunRequest{PipelineRun: pipelineRunWithSecret(nil)})

	assert.NoError(t, err)
	assert.Equal(t, 0, logs.Len())
}

func TestPipelineHookEnforces(t *testing.T) {
	c, _, _ := newChecker(ModeEnforce)
	p := &v2.Pipeline{
		ObjectMeta: metav1.ObjectMeta{Namespace: "ws", Name: "pipeline-1"},
		Spec: v2.PipelineSpec{Manifest: &v2.PipelineManifest{ParamsMap: map[string]*v2.PipelineExecutionParameters{
			"default": {Environ: map[string]string{"GITLAB_TOKEN": fakeValue}},
		}}},
	}

	err := pipelineHook{checker: c}.BeforeUpdate(context.Background(), &v2.UpdatePipelineRequest{Pipeline: p})

	assert.Equal(t, codes.InvalidArgument, status.Code(err))
}

func TestNewConfig(t *testing.T) {
	tests := []struct {
		yaml    string
		want    Mode
		wantErr bool
	}{
		{"apiserver: {}", ModeOff, false},
		{"apiserver: {secretParams: {mode: warn}}", ModeWarn, false},
		{"apiserver: {secretParams: {mode: enforce}}", ModeEnforce, false},
		// "off" must be quoted: YAML 1.1 reads a bare off as the boolean false.
		{`apiserver: {secretParams: {mode: "off"}}`, ModeOff, false},
		{"apiserver: {secretParams: {mode: block}}", "", true},
	}
	for _, tt := range tests {
		t.Run(tt.yaml, func(t *testing.T) {
			provider, err := config.NewYAML(config.Source(strings.NewReader(tt.yaml)))
			require.NoError(t, err)

			conf, err := NewConfig(provider)

			if tt.wantErr {
				assert.Error(t, err)
				return
			}
			require.NoError(t, err)
			assert.Equal(t, tt.want, conf.Mode)
		})
	}
}
