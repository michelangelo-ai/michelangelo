package storage

import (
	"fmt"
	"time"

	"github.com/cadence-workflow/starlark-worker/ext"
	"github.com/cadence-workflow/starlark-worker/service"
	"github.com/cadence-workflow/starlark-worker/star"
	"github.com/cadence-workflow/starlark-worker/worker"
	"github.com/cadence-workflow/starlark-worker/workflow"
	jsoniter "github.com/json-iterator/go"
	"go.starlark.net/starlark"

	"github.com/michelangelo-ai/michelangelo/go/worker/activities/storage"
	"github.com/michelangelo-ai/michelangelo/go/worker/plugins/utils"
)

const pluginID = "storage"

// readRetryPolicy bounds retries of the storage read activities. Without it they
// inherit an unbounded retry and a missing or unreadable blob blocks the run until the
// activity expires (about 7 days). Temporal ignores ExpirationInterval, so
// MaximumAttempts is what bounds it there (about 14 minutes of backoff in total).
var readRetryPolicy = workflow.RetryPolicy{
	InitialInterval:          time.Second * 15,
	BackoffCoefficient:       2,
	MaximumInterval:          time.Minute * 2,
	ExpirationInterval:       time.Minute * 15,
	MaximumAttempts:          10,
	NonRetriableErrorReasons: utils.DefaultNonRetriableErrorReasons,
}

// Plugin is the global instance of the storage plugin for Starlark workflows.
var Plugin = &plugin{}

type plugin struct{}

var _ service.IPlugin = (*plugin)(nil)

func (r *plugin) ID() string {
	return pluginID
}
func (r *plugin) Create(_ service.RunInfo) starlark.Value {
	return newModule()
}
func (r *plugin) Register(_ worker.Registry) {}

type module struct {
	attributes map[string]starlark.Value
}

func (m *module) String() string                        { return pluginID }
func (m *module) Type() string                          { return pluginID }
func (m *module) Freeze()                               {}
func (m *module) Truth() starlark.Bool                  { return true }
func (m *module) Hash() (uint32, error)                 { return 0, fmt.Errorf("no-hash") }
func (m *module) Attr(n string) (starlark.Value, error) { return m.attributes[n], nil }
func (m *module) AttrNames() []string                   { return ext.SortedKeys(m.attributes) }

// AsStar converts a Go value to a Starlark value by marshaling through JSON.
func AsStar(source any, out any) error {
	b, err := jsoniter.Marshal(source)
	if err != nil {
		return err
	}
	return star.Decode(b, out)
}
func newModule() starlark.Value {
	m := &module{}
	m.attributes = map[string]starlark.Value{
		"read":           starlark.NewBuiltin("read", m.read).BindReceiver(m),
		"read_if_exists": starlark.NewBuiltin("read_if_exists", m.readIfExists).BindReceiver(m),
	}
	return m
}

func (m *module) read(t *starlark.Thread, _ *starlark.Builtin, args starlark.Tuple, kwargs []starlark.Tuple) (starlark.Value, error) {
	ctx := service.GetContext(t)
	logger := workflow.GetLogger(ctx)

	var url string
	if err := starlark.UnpackArgs("execute", args, kwargs,
		"url", &url,
	); err != nil {
		logger.Error("builtin-error", ext.ZapError(err)...)
		return nil, err
	}

	var res any
	readCtx := workflow.WithRetryPolicy(ctx, readRetryPolicy)
	if err := workflow.ExecuteActivity(readCtx, storage.Activities.Read, url).Get(ctx, &res); err != nil {
		logger.Error("builtin-error", ext.ZapError(err)...)
		return nil, err
	}
	var ret starlark.Value
	if err := AsStar(res, &ret); err != nil {
		logger.Error("builtin-error", ext.ZapError(err)...)
		return nil, err
	}
	return ret, nil
}

// readIfExists reads the JSON blob at url and returns a tuple (found, value).
// found is False and value is None when the blob does not exist.
//
//	found, value = storage.read_if_exists(url)
func (m *module) readIfExists(t *starlark.Thread, _ *starlark.Builtin, args starlark.Tuple, kwargs []starlark.Tuple) (starlark.Value, error) {
	ctx := service.GetContext(t)
	logger := workflow.GetLogger(ctx)

	var url string
	if err := starlark.UnpackArgs("read_if_exists", args, kwargs,
		"url", &url,
	); err != nil {
		logger.Error("builtin-error", ext.ZapError(err)...)
		return nil, err
	}

	var res storage.ReadIfExistsResult
	readCtx := workflow.WithRetryPolicy(ctx, readRetryPolicy)
	if err := workflow.ExecuteActivity(readCtx, storage.Activities.ReadIfExists, url).Get(ctx, &res); err != nil {
		logger.Error("builtin-error", ext.ZapError(err)...)
		return nil, err
	}
	if !res.Found {
		return starlark.Tuple{starlark.False, starlark.None}, nil
	}
	var value starlark.Value
	if err := AsStar(res.Value, &value); err != nil {
		logger.Error("builtin-error", ext.ZapError(err)...)
		return nil, err
	}
	return starlark.Tuple{starlark.True, value}, nil
}
