// Package secretparams detects credential-like literal values in pipeline
// parameters (Pipeline manifests, TriggerRun parameters and PipelineRun inputs)
// and registers API hooks that warn about or reject them.
//
// Findings only carry the parameter path and key, never the value, so they are
// safe to log and to return to API clients.
package secretparams

import (
	"fmt"
	"regexp"
	"sort"
	"strconv"
	"strings"

	pbtypes "github.com/gogo/protobuf/types"

	apipb "github.com/michelangelo-ai/michelangelo/proto-go/api"
	v2 "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
)

var (
	// sensitiveKey matches parameter keys that usually hold credentials.
	sensitiveKey = regexp.MustCompile(
		`(?i)password|passwd|secret|token|api_?key|private_?key|access_?key|credential|webhook|dsn`)
	// referenceKey matches keys that name or locate a secret rather than hold one,
	// e.g. db_vault_secret_path or databricks_secret_scope.
	referenceKey = regexp.MustCompile(`(?i)_(path|scope|name|file|id)$`)
	// referenceValue matches values that are templates or references resolved at runtime.
	referenceValue = regexp.MustCompile(`(?i)^(vault|secret|env):|\{\{|\$\{|\$\(`)
)

// Finding identifies one credential-like parameter. It never contains the value.
type Finding struct {
	// Path is the location of the parameter, e.g. "trigger.parameters_map[default].kw_args.db_password".
	Path string
	// Key is the parameter key, e.g. "db_password".
	Key string
}

// Keys returns the sorted, de-duplicated keys of the findings.
func Keys(findings []Finding) []string {
	seen := map[string]bool{}
	var keys []string
	for _, f := range findings {
		if !seen[f.Key] {
			seen[f.Key] = true
			keys = append(keys, f.Key)
		}
	}
	sort.Strings(keys)
	return keys
}

// IsSensitive reports whether a literal string value under key looks like a credential.
func IsSensitive(key, value string) bool {
	if !sensitiveKey.MatchString(key) || referenceKey.MatchString(key) {
		return false
	}
	v := strings.TrimSpace(value)
	if v == "" || referenceValue.MatchString(v) {
		return false
	}
	// Numbers and booleans are settings such as max_tokens, not credentials.
	if _, err := strconv.ParseFloat(v, 64); err == nil {
		return false
	}
	if _, err := strconv.ParseBool(v); err == nil {
		return false
	}
	return true
}

// ScanPipeline scans a Pipeline's manifest parameters and content.
func ScanPipeline(p *v2.Pipeline) []Finding {
	if p == nil {
		return nil
	}
	return scanManifest("manifest", p.Spec.Manifest)
}

// ScanTriggerRun scans a TriggerRun's trigger parameters.
func ScanTriggerRun(t *v2.TriggerRun) []Finding {
	if t == nil || t.Spec.Trigger == nil {
		return nil
	}
	return scanParamsMap("trigger.parameters_map", t.Spec.Trigger.ParametersMap)
}

// ScanPipelineRun scans a PipelineRun's input and embedded pipeline spec.
func ScanPipelineRun(r *v2.PipelineRun) []Finding {
	if r == nil {
		return nil
	}
	findings := scanStruct("input", r.Spec.Input)
	if r.Spec.PipelineSpec != nil {
		findings = append(findings, scanManifest("pipeline_spec.manifest", r.Spec.PipelineSpec.Manifest)...)
	}
	return findings
}

func scanManifest(path string, m *v2.PipelineManifest) []Finding {
	if m == nil {
		return nil
	}
	findings := scanParamsMap(path+".params_map", m.ParamsMap)
	for _, name := range sortedKeys(m.TriggerMap) {
		if t := m.TriggerMap[name]; t != nil {
			findings = append(findings, scanParamsMap(fmt.Sprintf("%s.trigger_map[%s].parameters_map", path, name), t.ParametersMap)...)
		}
	}
	if m.Content != nil {
		ts := &apipb.TypedStruct{}
		// Content that is not a TypedStruct carries no free-form parameters.
		if err := pbtypes.UnmarshalAny(m.Content, ts); err == nil {
			findings = append(findings, scanStruct(path+".content", ts.Value)...)
		}
	}
	return findings
}

func scanParamsMap(path string, params map[string]*v2.PipelineExecutionParameters) []Finding {
	var findings []Finding
	for _, id := range sortedKeys(params) {
		findings = append(findings, scanParams(fmt.Sprintf("%s[%s]", path, id), params[id])...)
	}
	return findings
}

func scanParams(path string, p *v2.PipelineExecutionParameters) []Finding {
	if p == nil {
		return nil
	}
	findings := scanStringMap(path+".parameter_map", p.ParameterMap)
	findings = append(findings, scanStringMap(path+".environ", p.Environ)...)
	findings = append(findings, scanStruct(path+".kw_args", p.KwArgs)...)
	findings = append(findings, scanStruct(path+".workflow_config", p.WorkflowConfig)...)
	for i, s := range p.Args {
		findings = append(findings, scanStruct(fmt.Sprintf("%s.args[%d]", path, i), s)...)
	}
	for _, name := range sortedKeys(p.TaskConfigs) {
		findings = append(findings, scanStruct(fmt.Sprintf("%s.task_configs[%s]", path, name), p.TaskConfigs[name])...)
	}
	return findings
}

func scanStringMap(path string, m map[string]string) []Finding {
	var findings []Finding
	for _, k := range sortedKeys(m) {
		if IsSensitive(k, m[k]) {
			findings = append(findings, Finding{Path: path + "." + k, Key: k})
		}
	}
	return findings
}

func scanStruct(path string, s *pbtypes.Struct) []Finding {
	if s == nil {
		return nil
	}
	var findings []Finding
	for _, k := range sortedKeys(s.Fields) {
		findings = append(findings, scanValue(path+"."+k, k, s.Fields[k])...)
	}
	return findings
}

func scanValue(path, key string, v *pbtypes.Value) []Finding {
	if v == nil {
		return nil
	}
	switch kind := v.Kind.(type) {
	case *pbtypes.Value_StringValue:
		if IsSensitive(key, kind.StringValue) {
			return []Finding{{Path: path, Key: key}}
		}
	case *pbtypes.Value_StructValue:
		return scanStruct(path, kind.StructValue)
	case *pbtypes.Value_ListValue:
		var findings []Finding
		if kind.ListValue == nil {
			return nil
		}
		for i, item := range kind.ListValue.Values {
			// List items inherit the key, so {"api_keys": ["..."]} is still detected.
			findings = append(findings, scanValue(fmt.Sprintf("%s[%d]", path, i), key, item)...)
		}
		return findings
	}
	return nil
}

func sortedKeys[V any](m map[string]V) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}
