package secretparams

import (
	"context"
	"fmt"
	"strings"

	"github.com/uber-go/tally"
	"go.uber.org/config"
	"go.uber.org/zap"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	v2 "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
)

// configKey is the config-provider path for Config.
const configKey = "apiserver.secretParams"

// Mode controls what the hooks do with a finding.
type Mode string

const (
	// ModeOff disables scanning.
	ModeOff Mode = "off"
	// ModeWarn logs and counts findings but lets the request through.
	ModeWarn Mode = "warn"
	// ModeEnforce rejects the request with InvalidArgument.
	ModeEnforce Mode = "enforce"
)

// Config configures the secret-parameter hooks via the apiserver ConfigMap's
// `apiserver.secretParams` block.
type Config struct {
	// Mode is off, warn or enforce. Empty defaults to off. Quote "off" in YAML,
	// which otherwise reads a bare off as the boolean false.
	Mode Mode `yaml:"mode"`
	// DocsURL, when set, is appended to rejection messages.
	DocsURL string `yaml:"docsURL"`
}

// NewConfig populates a Config from the given provider and validates the mode.
func NewConfig(provider config.Provider) (Config, error) {
	var conf Config
	if err := provider.Get(configKey).Populate(&conf); err != nil {
		return conf, err
	}
	if conf.Mode == "" {
		conf.Mode = ModeOff
	}
	switch conf.Mode {
	case ModeOff, ModeWarn, ModeEnforce:
		return conf, nil
	}
	return conf, fmt.Errorf("%s.mode: unknown mode %q, want off, warn or enforce", configKey, conf.Mode)
}

// RegisterAPIHooks registers the Pipeline, TriggerRun and PipelineRun hooks.
func RegisterAPIHooks(logger *zap.Logger, scope tally.Scope, conf Config) {
	c := checker{logger: logger, scope: scope.SubScope("secret_params"), conf: conf}
	v2.RegisterPipelineAPIHook(pipelineHook{checker: c})
	v2.RegisterTriggerRunAPIHook(triggerRunHook{checker: c})
	v2.RegisterPipelineRunAPIHook(pipelineRunHook{checker: c})
}

type checker struct {
	logger *zap.Logger
	scope  tally.Scope
	conf   Config
}

// check logs and counts findings, and returns an InvalidArgument error when the
// mode is enforce. Values are never logged.
func (c checker) check(kind, op, namespace, name string, scan func() []Finding) error {
	if c.conf.Mode == ModeOff {
		return nil
	}
	findings := scan()
	if len(findings) == 0 {
		return nil
	}
	keys := Keys(findings)
	paths := make([]string, len(findings))
	for i, f := range findings {
		paths[i] = f.Path
	}
	enforce := c.conf.Mode == ModeEnforce
	c.scope.Tagged(map[string]string{
		"kind":      kind,
		"operation": op,
		"namespace": namespace,
		"enforced":  fmt.Sprint(enforce),
	}).Counter("detected").Inc(1)
	c.logger.Warn("credential-like pipeline parameters detected",
		zap.String("kind", kind),
		zap.String("operation", op),
		zap.String("namespace", namespace),
		zap.String("name", name),
		zap.Strings("keys", keys),
		zap.Strings("paths", paths),
		zap.Bool("enforced", enforce))
	if !enforce {
		return nil
	}
	msg := fmt.Sprintf("%s %s/%s: parameters %s look like credentials; "+
		"do not pass secrets as pipeline parameters, store them in a secret manager and pass a reference instead",
		kind, namespace, name, quoteAll(keys))
	if c.conf.DocsURL != "" {
		msg += " (see " + c.conf.DocsURL + ")"
	}
	return status.Error(codes.InvalidArgument, msg)
}

func quoteAll(keys []string) string {
	quoted := make([]string, len(keys))
	for i, k := range keys {
		quoted[i] = fmt.Sprintf("%q", k)
	}
	return strings.Join(quoted, ", ")
}

type pipelineHook struct {
	v2.NoopPipelineAPIHook
	checker
}

func (h pipelineHook) BeforeCreate(_ context.Context, req *v2.CreatePipelineRequest) error {
	p := req.GetPipeline()
	return h.check("Pipeline", "create", p.GetNamespace(), p.GetName(),
		func() []Finding { return ScanPipeline(p) })
}

func (h pipelineHook) BeforeUpdate(_ context.Context, req *v2.UpdatePipelineRequest) error {
	p := req.GetPipeline()
	return h.check("Pipeline", "update", p.GetNamespace(), p.GetName(),
		func() []Finding { return ScanPipeline(p) })
}

type triggerRunHook struct {
	v2.NoopTriggerRunAPIHook
	checker
}

func (h triggerRunHook) BeforeCreate(_ context.Context, req *v2.CreateTriggerRunRequest) error {
	t := req.GetTriggerRun()
	return h.check("TriggerRun", "create", t.GetNamespace(), t.GetName(),
		func() []Finding { return ScanTriggerRun(t) })
}

func (h triggerRunHook) BeforeUpdate(_ context.Context, req *v2.UpdateTriggerRunRequest) error {
	t := req.GetTriggerRun()
	return h.check("TriggerRun", "update", t.GetNamespace(), t.GetName(),
		func() []Finding { return ScanTriggerRun(t) })
}

type pipelineRunHook struct {
	v2.NoopPipelineRunAPIHook
	checker
}

func (h pipelineRunHook) BeforeCreate(_ context.Context, req *v2.CreatePipelineRunRequest) error {
	r := req.GetPipelineRun()
	return h.check("PipelineRun", "create", r.GetNamespace(), r.GetName(),
		func() []Finding { return ScanPipelineRun(r) })
}

// Updates of existing runs (status, kill, resume) are not scanned: the run was
// already checked at creation and rejecting an update could block a kill.
func (h pipelineRunHook) BeforeUpdate(context.Context, *v2.UpdatePipelineRunRequest) error {
	return nil
}
