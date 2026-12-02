package secretparams

import (
	"testing"

	pbtypes "github.com/gogo/protobuf/types"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

	apipb "github.com/michelangelo-ai/michelangelo/proto-go/api"
	v2 "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
)

// fakeValue is an obviously fake literal used as a stand-in credential.
const fakeValue = "not-a-real-value"

func str(s string) *pbtypes.Value {
	return &pbtypes.Value{Kind: &pbtypes.Value_StringValue{StringValue: s}}
}

func num(n float64) *pbtypes.Value {
	return &pbtypes.Value{Kind: &pbtypes.Value_NumberValue{NumberValue: n}}
}

func obj(fields map[string]*pbtypes.Value) *pbtypes.Struct { return &pbtypes.Struct{Fields: fields} }

func TestIsSensitive(t *testing.T) {
	tests := []struct {
		key, value string
		want       bool
	}{
		{"db_password", fakeValue, true},
		{"main_GITLAB_TOKEN", fakeValue, true},
		{"task_1_CREDENTIAL_JSON", `{"type":"service_account"}`, true},
		{"CHAT_BOT_TOKEN", fakeValue, true},
		{"openai_api_key", fakeValue, true},
		{"aws_access_key", fakeValue, true},
		{"alert_webhook", "https://hooks.example.invalid/x", true},
		{"db_dsn", "user:pw@tcp(host)/db", true},
		// References to secrets, not secrets.
		{"db_vault_secret_path", "secret/data/team/db", false},
		{"databricks_secret_scope", "team-scope", false},
		{"secret_name", "db-creds", false},
		{"token_file", "/var/run/token", false},
		{"client_secret_id", "abc", false},
		// Templates and runtime references.
		{"db_password", "{{ vault('db') }}", false},
		{"db_password", "${DB_PASSWORD}", false},
		{"db_password", "vault:secret/data/x", false},
		{"db_password", "env:DB_PASSWORD", false},
		// Empty, numeric and boolean values are settings.
		{"db_password", "", false},
		{"db_password", "   ", false},
		{"max_tokens", "1024", false},
		{"use_token", "true", false},
		// Unrelated keys.
		{"learning_rate", fakeValue, false},
		{"description", "rotate the api token monthly", false},
	}
	for _, tt := range tests {
		t.Run(tt.key+"="+tt.value, func(t *testing.T) {
			assert.Equal(t, tt.want, IsSensitive(tt.key, tt.value))
		})
	}
}

func TestScanTriggerRun(t *testing.T) {
	tr := &v2.TriggerRun{Spec: v2.TriggerRunSpec{Trigger: &v2.Trigger{
		ParametersMap: map[string]*v2.PipelineExecutionParameters{
			"default": {
				KwArgs: obj(map[string]*pbtypes.Value{
					"db_password": str(fakeValue),
					"db_user":     str("svc"),
					"max_tokens":  num(10),
				}),
				Environ: map[string]string{"GITLAB_TOKEN": fakeValue, "LOG_LEVEL": "info"},
			},
		},
	}}}

	findings := ScanTriggerRun(tr)

	assert.Equal(t, []Finding{
		{Path: "trigger.parameters_map[default].environ.GITLAB_TOKEN", Key: "GITLAB_TOKEN"},
		{Path: "trigger.parameters_map[default].kw_args.db_password", Key: "db_password"},
	}, findings)
	assert.Equal(t, []string{"GITLAB_TOKEN", "db_password"}, Keys(findings))
}

func TestScanTriggerRunNilTrigger(t *testing.T) {
	assert.Empty(t, ScanTriggerRun(&v2.TriggerRun{}))
	assert.Empty(t, ScanTriggerRun(nil))
}

func TestScanPipelineDecodesManifestContent(t *testing.T) {
	content, err := pbtypes.MarshalAny(&apipb.TypedStruct{
		TypeUrl: "type.googleapis.com/michelangelo.uniflow.Config",
		Value: obj(map[string]*pbtypes.Value{
			"tasks": {Kind: &pbtypes.Value_ListValue{ListValue: &pbtypes.ListValue{Values: []*pbtypes.Value{
				{Kind: &pbtypes.Value_StructValue{StructValue: obj(map[string]*pbtypes.Value{
					"name":   str("summarize"),
					"params": {Kind: &pbtypes.Value_StructValue{StructValue: obj(map[string]*pbtypes.Value{"CHAT_BOT_TOKEN": str(fakeValue)})}},
				})}},
			}}}},
			"description": str("uses a chat bot token from a secret manager"),
		}),
	})
	require.NoError(t, err)
	p := &v2.Pipeline{Spec: v2.PipelineSpec{Manifest: &v2.PipelineManifest{
		Content: content,
		ParamsMap: map[string]*v2.PipelineExecutionParameters{
			"default": {ParameterMap: map[string]string{"service_api_token": fakeValue, "vault_secret_path": "secret/x"}},
		},
	}}}

	assert.Equal(t, []Finding{
		{Path: "manifest.params_map[default].parameter_map.service_api_token", Key: "service_api_token"},
		{Path: "manifest.content.tasks[0].params.CHAT_BOT_TOKEN", Key: "CHAT_BOT_TOKEN"},
	}, ScanPipeline(p))
}

func TestScanPipelineIgnoresNonTypedStructContent(t *testing.T) {
	content, err := pbtypes.MarshalAny(&pbtypes.StringValue{Value: fakeValue})
	require.NoError(t, err)
	p := &v2.Pipeline{Spec: v2.PipelineSpec{Manifest: &v2.PipelineManifest{Content: content}}}

	assert.Empty(t, ScanPipeline(p))
}

func TestScanPipelineRun(t *testing.T) {
	r := &v2.PipelineRun{Spec: v2.PipelineRunSpec{
		Description: "password rotation job",
		Input: obj(map[string]*pbtypes.Value{
			"kw_args": {Kind: &pbtypes.Value_StructValue{StructValue: obj(map[string]*pbtypes.Value{
				"api_keys": {Kind: &pbtypes.Value_ListValue{ListValue: &pbtypes.ListValue{Values: []*pbtypes.Value{str(fakeValue)}}}},
			})}},
		}),
		PipelineSpec: &v2.PipelineSpec{Manifest: &v2.PipelineManifest{
			ParamsMap: map[string]*v2.PipelineExecutionParameters{
				"default": {TaskConfigs: map[string]*pbtypes.Struct{"t1": obj(map[string]*pbtypes.Value{"credential": str(fakeValue)})}},
			},
		}},
	}}

	assert.Equal(t, []Finding{
		{Path: "input.kw_args.api_keys[0]", Key: "api_keys"},
		{Path: "pipeline_spec.manifest.params_map[default].task_configs[t1].credential", Key: "credential"},
	}, ScanPipelineRun(r))
}

func TestScanManifestTriggerMap(t *testing.T) {
	m := &v2.PipelineManifest{TriggerMap: map[string]*v2.Trigger{
		"daily": {ParametersMap: map[string]*v2.PipelineExecutionParameters{
			"default": {KwArgs: obj(map[string]*pbtypes.Value{"db_password": str(fakeValue)})},
		}},
		"empty": nil,
	}}

	assert.Equal(t, []Finding{
		{Path: "manifest.trigger_map[daily].parameters_map[default].kw_args.db_password", Key: "db_password"},
	}, ScanPipeline(&v2.Pipeline{Spec: v2.PipelineSpec{Manifest: m}}))
	assert.Equal(t, []Finding{
		{Path: "pipeline_spec.manifest.trigger_map[daily].parameters_map[default].kw_args.db_password", Key: "db_password"},
	}, ScanPipelineRun(&v2.PipelineRun{Spec: v2.PipelineRunSpec{PipelineSpec: &v2.PipelineSpec{Manifest: m}}}))
}
