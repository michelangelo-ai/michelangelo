package trigger

import (
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"regexp"
	"strings"
	"time"

	"github.com/cadence-workflow/starlark-worker/workflow"
	pbtypes "github.com/gogo/protobuf/types"
	mgapi "github.com/michelangelo-ai/michelangelo/go/api"
	"github.com/michelangelo-ai/michelangelo/go/components/triggerrun"
	"github.com/michelangelo-ai/michelangelo/go/components/utils"
	"github.com/michelangelo-ai/michelangelo/go/worker/activities/trigger"
	"github.com/michelangelo-ai/michelangelo/go/worker/activities/trigger/parameter"
	api "github.com/michelangelo-ai/michelangelo/proto-go/api"
	v2pb "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
	"github.com/robfig/cron"
	"go.uber.org/zap"
	v1 "k8s.io/apimachinery/pkg/apis/meta/v1"
)

type (
	// workflows struct encapsulates the trigger workflow
	workflows struct {
		workflow workflow.Workflow
	}

	// Object alias for map[string]interface{}
	Object = map[string]interface{}
)

const (
	contextKeyTriggerContext = iota
	contextKeylogicalTs
)

// scheduledOccurrenceSuffix matches the RFC3339 occurrence time a workflow engine appends
// to the workflow ID of a scheduled action, e.g. "my-trigger-2026-09-06T14:55:00Z".
var scheduledOccurrenceSuffix = regexp.MustCompile(
	`-\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$`)

var (
	// defaultWaitSeconds is the default wait seconds for the trigger workflow
	defaultWaitSeconds = 600

	// defaultParameterID is the default parameter id for the trigger workflow
	defaultParameterID = "default"

	// TriggerredByLabel stores the name of the TriggerRun which triggered the pipeline_run
	TriggerredByLabel = triggerrun.TriggeredByLabel

	// legacyEnvironmentLabel is the pre-rename mgapi.EnvironmentLabel key.
	//
	// Deprecated: transitional fallback only, for in-flight CronTrigger
	// workflow executions started before the EnvironmentLabel rename
	// (pipelinerun.michelangelo/environment -> michelangelo/environment).
	// Not a general external-compatibility shim - no known adopter still
	// writes this key. Safe to remove once no CronTrigger workflow
	// execution whose history predates the rename can still be replayed -
	// no earlier than 2 minor releases after this rename ships, per
	// CONTRIBUTING.md's Deprecation Policy.
	// TODO(https://github.com/michelangelo-ai/michelangelo/issues/1939): remove
	// this constant and both dual-read call sites (schedule_input.go,
	// cron_trigger_workflows.go) together.
	legacyEnvironmentLabel = "pipelinerun.michelangelo/environment"

	// SourceTriggerLabel stores the original trigger associated with the pipeline_run.
	// For resume run, source-trigger is copied over from previous run
	SourceTriggerLabel = "pipelinerun.michelangelo/source-trigger"

	// PipelineRunExecutionTimestampLabel is used to record the logic execution timestamp of the pipeline run in RFC3339 format
	PipelineRunExecutionTimestampLabel = "pipelinerun.michelangelo/execution-timestamp"

	// ParameterIDLabel is used to record the parameter id of the pipeline run
	ParameterIDLabel = "pipelinerun.michelangelo/parameter-id"

	// PipelineManifestTypeLabel is to indicate the manifest type of this pipeline
	PipelineManifestTypeLabel = "pipeline.michelangelo/PipelineManifestType"

	// PipelineNameLabel stores the pipeline name for filtering pipeline runs
	PipelineNameLabel = "pipelinerun.michelangelo/pipeline-name"

	// activityOptionsDefault is the default activity options for the trigger workflow
	activityOptionsDefault = workflow.ActivityOptions{
		ScheduleToStartTimeout: time.Second * 30,
		StartToCloseTimeout:    time.Second * 30,
		RetryPolicy: &workflow.RetryPolicy{
			InitialInterval:          time.Millisecond * 500,
			BackoffCoefficient:       2.0,
			MaximumAttempts:          5,
			NonRetriableErrorReasons: NonRetriableErrorReasonsDefault,
		},
	}

	// NonRetriableErrorReasonsDefault defines errors that should not be retried
	NonRetriableErrorReasonsDefault = []string{
		"400",           // Bad Request
		"404",           // Not Found
		"500",           // Internal Server Error
		"Panic",         // Panic error
		"CanceledError", // Canceled error
		"no-retry",      // No retry error
	}

	// SensorRetryPolicyDefault is the default retry policy for the sensor activity
	SensorRetryPolicyDefault = workflow.RetryPolicy{
		InitialInterval:          20 * time.Second,
		BackoffCoefficient:       1,
		ExpirationInterval:       time.Hour * 24 * 14,
		NonRetriableErrorReasons: NonRetriableErrorReasonsDefault,
	}
)

// CronTrigger workflow with provided trigger run spec
func (r *workflows) CronTrigger(ctx workflow.Context, req triggerrun.CreateTriggerRequest) (map[string]any, error) {
	ctx = workflow.WithBackend(ctx, r.workflow)
	ctx = workflow.WithActivityOptions(ctx, activityOptionsDefault)
	tr := req.TriggerRun
	log := workflow.GetLogger(ctx).With(
		zap.String("trigger_run", tr.Name),
		zap.String("namespace", tr.Namespace),
	)
	logicalTs := logicalTimestamp(ctx)
	ctx = workflow.WithValue(ctx, contextKeylogicalTs, logicalTs)
	triggerContext := Object{
		"DS":            logicalTs.Format("2006-01-02"),
		"StartedAt":     workflow.Now(ctx),
		"TriggeredRuns": []parameter.TriggeredRun{},
	}
	ctx = workflow.WithValue(ctx, contextKeyTriggerContext, triggerContext)
	// setup query handler for runHistory
	if err := workflow.SetQueryHandler(ctx, "triggerContext", func() (map[string]any, error) {
		return triggerContext, nil
	}); err != nil {
		log.Error("failed to set query handler for triggerContext", zap.Error(err))
		return nil, err
	}
	log.Info("cron trigger workflow started", zap.String("operation", "cron_trigger_workflow"))
	var err error
	if tr.Spec.Trigger.MaxConcurrency > 0 {
		err = concurrentRun(ctx, tr)
	} else {
		err = batchRun(ctx, tr)
	}
	if err != nil {
		return nil, err
	}
	triggerContext["FinishedAt"] = workflow.Now(ctx)
	return triggerContext, nil
}

// logicalTimestamp returns the time this trigger run logically represents, which is
// what DS and other date-derived parameters are computed from.
//
// This is the scheduled occurrence, not the moment execution happened. The two differ
// whenever an action runs late - most starkly during a catch-up backfill, where every
// replayed occurrence executes at once. Using the execution clock there would stamp all
// caught-up runs with today's date instead of the historical date each one stands for,
// collapsing an N-period backfill into N duplicate runs for a single period.
//
// A workflow engine that schedules an action encodes the occurrence as an RFC3339 suffix
// on the workflow ID ("my-trigger-2026-09-06T14:55:00Z"). When no such suffix is present -
// a manually started run, or any run under Cadence, which has no schedules - the execution
// clock is the best available answer and behavior is unchanged.
func logicalTimestamp(ctx workflow.Context) time.Time {
	return resolveLogicalTimestamp(workflow.GetInfo(ctx).ExecutionID(), workflow.Now(ctx))
}

// resolveLogicalTimestamp holds the mapping itself, split out from the workflow context
// so it can be tested directly. Falls back to executedAt when executionID carries no
// occurrence suffix.
func resolveLogicalTimestamp(executionID string, executedAt time.Time) time.Time {
	// Anchored at the end, and matched rather than split on the last "-", because the
	// timestamp contains dashes of its own ("...-2026-09-06T14:55:00Z").
	match := scheduledOccurrenceSuffix.FindString(executionID)
	if match == "" {
		return executedAt.UTC()
	}

	occurrence, err := time.Parse(time.RFC3339, strings.TrimPrefix(match, "-"))
	if err != nil {
		return executedAt.UTC()
	}
	return occurrence.UTC()
}

// batchRun executes trigger runs in batches with configurable wait times between batches
func batchRun(ctx workflow.Context, tr *v2pb.TriggerRun) error {
	log := workflow.GetLogger(ctx).With(
		zap.String("namespace", tr.Namespace),
		zap.String("trigger_name", tr.Name),
	)
	waitSeconds := defaultWaitSeconds
	if tr.Spec.Trigger.BatchPolicy != nil && tr.Spec.Trigger.BatchPolicy.Wait != nil {
		waitSeconds = int(tr.Spec.Trigger.BatchPolicy.Wait.Seconds)
	}
	if len(tr.Spec.Trigger.ParametersMap) == 0 {
		tr.Spec.Trigger.ParametersMap = map[string]*v2pb.PipelineExecutionParameters{
			defaultParameterID: {},
		}
	}
	var (
		batches [][]parameter.Params
		err     error
	)
	if err = workflow.ExecuteActivity(ctx, trigger.Activities.GenerateBatchRunParams, tr).Get(ctx, &batches); err != nil {
		log.Error("failed to generate batch run params", zap.String("operation", "batch_run"), zap.Error(err))
		return err
	}
	for idx, batch := range batches {
		for _, param := range batch {
			if _err := runPipeline(ctx, tr, param, false); _err != nil {
				log.Error("failed to run pipeline in batch", zap.String("operation", "batch_run"), zap.String("param_id", param.ParamID), zap.Error(_err))
				err = _err
			}
		}
		// wait for a period of time if not the last batch
		if idx < len(batches)-1 {
			workflow.Sleep(ctx, time.Second*time.Duration(waitSeconds))
		}
	}
	return nil
}

// concurrentRun executes trigger runs concurrently with configurable max concurrency
func concurrentRun(ctx workflow.Context, tr *v2pb.TriggerRun) error {
	log := workflow.GetLogger(ctx)
	if len(tr.Spec.Trigger.ParametersMap) == 0 {
		tr.Spec.Trigger.ParametersMap = map[string]*v2pb.PipelineExecutionParameters{
			defaultParameterID: {},
		}
	}
	var (
		params []parameter.Params
		err    error
	)
	if err = workflow.ExecuteActivity(ctx, trigger.Activities.GenerateConcurrentRunParams, tr).Get(ctx, &params); err != nil {
		log.Error("failed to generate concurrent run parameters", zap.String("operation", "concurrent_run"), zap.Error(err))
		return err
	}
	t := len(params)
	n := int(tr.Spec.Trigger.MaxConcurrency)
	if t < n {
		n = t
	}
	selector := workflow.NewSelector(ctx)
	// This function is executed upon future completion. It collects future's error, if any.
	futureF := func(f workflow.Future) {
		var v any
		if _err := f.Get(ctx, &v); _err != nil {
			log.Error("failed to get future result", zap.String("operation", "concurrent_run"), zap.Error(_err))
			err = _err
		}
	}
	// Run initial N params all at once
	for i := 0; i < n; i++ {
		param := params[i]
		log.Info("starting pipeline run async", zap.String("operation", "concurrent_run"), zap.String("param_id", param.ParamID), zap.Int("param_idx", i))
		f := runPipelineAsync(ctx, tr, param, true)
		selector.AddFuture(f, futureF)
	}
	// Run rest of the params gradually
	for i := 0; i < t; i++ {
		selector.Select(ctx)
		if n < t {
			param := params[n]
			log.Info("starting pipeline run async", zap.String("operation", "concurrent_run"), zap.String("param_id", param.ParamID), zap.Int("param_idx", n))
			f := runPipelineAsync(ctx, tr, param, true)
			selector.AddFuture(f, futureF)
			n++
		}
	}
	return err
}

// runPipeline creates and optionally monitors a pipeline run
func runPipeline(ctx workflow.Context, triggerRun *v2pb.TriggerRun, param parameter.Params, sensor bool) error {
	log := workflow.GetLogger(ctx)
	name := generatePipelineRunName(workflow.Now(ctx))

	var (
		createRequest      v2pb.CreatePipelineRunRequest
		executionTimestamp time.Time
		err                error
	)
	if param.BatchRerun.PipelineRun != nil {
		// Batch rerun resumes a prior run; it has no schedule-derived execution
		// timestamp or input parameters, so it skips generatePipelineRunRequest.
		executionTimestamp = workflow.Now(ctx)
		createRequest = generateBatchRerunPipelineRunRequest(triggerRun, name, param.BatchRerun.PipelineRun)
	} else {
		// Get parameter ID and execution timestamp directly from param methods
		logicalTs := ctx.Value(contextKeylogicalTs).(time.Time)
		paramID := param.GetParameterID()
		executionTimestamp = param.GetExecutionTimestamp(logicalTs)

		// Compute the previous scheduled time from the trigger's schedule so the pipeline
		// run can determine the gap to process via os.environ["LAST_SCHEDULE_TIMESTAMP"].
		lastTs := prevScheduledTime(triggerRun.Spec.Trigger, executionTimestamp)

		createRequest, err = generatePipelineRunRequest(triggerRun, paramID, name, executionTimestamp, lastTs)
		if err != nil {
			log.Error("failed to generate pipeline run request",
				zap.String("operation", "run_pipeline"),
				zap.Any("param", param),
				zap.Error(err))
			return err
		}
	}

	// Create pipeline run
	var pr *v2pb.PipelineRun
	if err = workflow.ExecuteActivity(ctx, trigger.Activities.CreatePipelineRun, createRequest).Get(ctx, &pr); err != nil {
		log.Error("failed to create pipeline run",
			zap.String("operation", "run_pipeline"),
			zap.Any("param", param),
			zap.String("pipeline_run_name", name),
			zap.Error(err))
		return err
	}
	log.Info("pipeline run created successfully",
		zap.String("operation", "run_pipeline"),
		zap.Any("param", param),
		zap.String("pipeline_run_name", pr.Name))

	// Update trigger context with run information
	triggerContext := ctx.Value(contextKeyTriggerContext).(Object)
	createdTimestamp := workflow.Now(ctx)
	info := param.GetTriggeredRun(pr.Name, executionTimestamp, createdTimestamp)
	triggerContext["TriggeredRuns"] = append(triggerContext["TriggeredRuns"].([]parameter.TriggeredRun), info)

	// Run sensor if needed
	if !sensor {
		return nil
	}
	sensorRequest := v2pb.GetPipelineRunRequest{
		Namespace: pr.Namespace,
		Name:      pr.Name,
	}
	sensorCtx := workflow.WithRetryPolicy(ctx, SensorRetryPolicyDefault)
	if err := workflow.ExecuteActivity(sensorCtx, trigger.Activities.PipelineRunSensor, sensorRequest).Get(sensorCtx, &pr); err != nil {
		log.Error("pipeline run sensor failed",
			zap.String("operation", "run_pipeline"),
			zap.String("pipeline_run_name", pr.Name),
			zap.Error(err))
		return err
	}
	return nil
}

// runPipelineAsync runs a pipeline asynchronously and returns a Future
func runPipelineAsync(ctx workflow.Context, triggerRun *v2pb.TriggerRun, param parameter.Params, sensor bool) workflow.Future {
	future, settable := workflow.NewFuture(ctx)
	workflow.Go(ctx, func(ctx workflow.Context) {
		err := runPipeline(ctx, triggerRun, param, sensor)
		settable.SetError(err)
	})
	return future
}

// generatePipelineRunRequest generates a pipeline run request due to trigger run, parameter id and execution timestamp
func generatePipelineRunRequest(
	triggerRun *v2pb.TriggerRun, paramID string, pipelineRunName string, ts time.Time,
	lastTs *time.Time,
) (v2pb.CreatePipelineRunRequest, error) {
	labels := map[string]string{
		PipelineRunExecutionTimestampLabel: fmt.Sprintf("%d", ts.Unix()),
		TriggerredByLabel:                  triggerRun.Name,
		SourceTriggerLabel:                 triggerRun.Name,
		PipelineNameLabel:                  triggerRun.Spec.Pipeline.Name,
	}
	if env, ok := triggerRun.ObjectMeta.Labels[mgapi.EnvironmentLabel]; ok {
		labels[mgapi.EnvironmentLabel] = env
	} else if env, ok := triggerRun.ObjectMeta.Labels[legacyEnvironmentLabel]; ok {
		// Falls back to the pre-rename key so a TriggerRun frozen into
		// workflow history before the rename still replays deterministically.
		labels[mgapi.EnvironmentLabel] = env
	}
	annotations := map[string]string{
		"michelangelo.uber.com/pipelinerun.engine": "condition",
		"michelangelo/UpdateTimestamp":             fmt.Sprintf("%d", ts.Unix()),
		"michelangelo/SpecUpdateTimestamp":         fmt.Sprintf("%d", ts.Unix()),
	}
	var pbStruct *pbtypes.Struct
	paramsMap := triggerRun.Spec.Trigger.ParametersMap
	if len(paramsMap) > 0 {
		p, ok := paramsMap[paramID]
		if ok {
			labels[ParameterIDLabel] = paramID
			pbStruct = generateUniflowPRInput(p)
		} else {
			return v2pb.CreatePipelineRunRequest{}, fmt.Errorf("invalid parameter id: %s", paramID)
		}
	}
	if lastTs != nil {
		if pbStruct == nil {
			pbStruct = &pbtypes.Struct{Fields: make(map[string]*pbtypes.Value)}
		}
		if pbStruct.Fields["environ"] == nil {
			pbStruct.Fields["environ"] = utils.NewStructValue(&pbtypes.Struct{Fields: make(map[string]*pbtypes.Value)})
		}
		pbStruct.Fields["environ"].GetStructValue().Fields["LAST_SCHEDULE_TIMESTAMP"] = utils.NewStringValue(
			fmt.Sprintf("%d", lastTs.Unix()),
		)
	}
	pr := &v2pb.PipelineRun{
		ObjectMeta: v1.ObjectMeta{
			Name:        pipelineRunName,
			Namespace:   triggerRun.Namespace,
			Labels:      labels,
			Annotations: annotations,
		},
		Spec: v2pb.PipelineRunSpec{
			Pipeline: &api.ResourceIdentifier{
				Namespace: triggerRun.Spec.Pipeline.Namespace,
				Name:      triggerRun.Spec.Pipeline.Name,
			},
			Input: pbStruct,
		},
	}
	if triggerRun.Spec.Actor != nil {
		pr.Spec.Actor = &v2pb.UserInfo{
			Name: triggerRun.Spec.Actor.Name,
		}
	}
	if triggerRun.Spec.Revision != nil {
		pr.Spec.Revision = &api.ResourceIdentifier{
			Namespace: triggerRun.Spec.Revision.Namespace,
			Name:      triggerRun.Spec.Revision.Name,
		}
	}
	// Copy notifications from trigger run to pipeline run
	if len(triggerRun.Spec.Notifications) > 0 {
		pr.Spec.Notifications = triggerRun.Spec.Notifications
	}
	pr.Labels[PipelineManifestTypeLabel] = triggerRun.Labels[PipelineManifestTypeLabel]
	return v2pb.CreatePipelineRunRequest{
		PipelineRun: pr,
	}, nil
}

// generateBatchRerunPipelineRunRequest builds a create request that resumes target, using
// the batch rerun trigger's own Pipeline/Revision/Actor/Notifications (the pipeline_runs
// being rerun already belong to that same Pipeline). ResumeFrom/ResumeUpTo come from the
// trigger's BatchRerun spec, applying to every resumed run in the batch.
func generateBatchRerunPipelineRunRequest(
	triggerRun *v2pb.TriggerRun, pipelineRunName string, target *api.ResourceIdentifier,
) v2pb.CreatePipelineRunRequest {
	labels := map[string]string{
		TriggerredByLabel:  triggerRun.Name,
		SourceTriggerLabel: triggerRun.Name,
		PipelineNameLabel:  triggerRun.Spec.Pipeline.Name,
	}
	if env, ok := triggerRun.ObjectMeta.Labels[mgapi.EnvironmentLabel]; ok {
		labels[mgapi.EnvironmentLabel] = env
	} else if env, ok := triggerRun.ObjectMeta.Labels[legacyEnvironmentLabel]; ok {
		labels[mgapi.EnvironmentLabel] = env
	}
	batchRerun := triggerRun.Spec.Trigger.GetBatchRerun()
	pr := &v2pb.PipelineRun{
		ObjectMeta: v1.ObjectMeta{
			Name:      pipelineRunName,
			Namespace: triggerRun.Namespace,
			Labels:    labels,
		},
		Spec: v2pb.PipelineRunSpec{
			Pipeline: &api.ResourceIdentifier{
				Namespace: triggerRun.Spec.Pipeline.Namespace,
				Name:      triggerRun.Spec.Pipeline.Name,
			},
			Resume: &v2pb.Resume{
				PipelineRun: target,
				ResumeFrom:  batchRerun.GetResumeFrom(),
				ResumeUpTo:  batchRerun.GetResumeUpTo(),
			},
		},
	}
	if triggerRun.Spec.Actor != nil {
		pr.Spec.Actor = &v2pb.UserInfo{Name: triggerRun.Spec.Actor.Name}
	}
	if triggerRun.Spec.Revision != nil {
		pr.Spec.Revision = &api.ResourceIdentifier{
			Namespace: triggerRun.Spec.Revision.Namespace,
			Name:      triggerRun.Spec.Revision.Name,
		}
	}
	if len(triggerRun.Spec.Notifications) > 0 {
		pr.Spec.Notifications = triggerRun.Spec.Notifications
	}
	pr.Labels[PipelineManifestTypeLabel] = triggerRun.Labels[PipelineManifestTypeLabel]
	return v2pb.CreatePipelineRunRequest{PipelineRun: pr}
}

// generateUniflowPRInput generates a uniflow pipeline run input due to pipeline execution parameters
func generateUniflowPRInput(dp *v2pb.PipelineExecutionParameters) *pbtypes.Struct {
	pbStruct := &pbtypes.Struct{
		Fields: make(map[string]*pbtypes.Value),
	}
	switch {
	// Generate the input for Canvas flex PipelineRun
	case dp.WorkflowConfig != nil || dp.TaskConfigs != nil:
		// Load WorkflowConfig to the pipeline run input
		pbStruct.Fields["workflow_config"] = utils.NewStructValue(dp.WorkflowConfig)

		// Load TaskConfigs to the pipeline run input
		taskStruct := &pbtypes.Struct{Fields: make(map[string]*pbtypes.Value)}
		if dp.TaskConfigs != nil {
			for k, v := range dp.TaskConfigs {
				taskStruct.Fields[k] = utils.NewStructValue(v)
			}
		}
		pbStruct.Fields["task_configs"] = utils.NewStructValue(taskStruct)

	// Generate the input for Uniflow PipelineRun
	case dp.Environ != nil || dp.KwArgs != nil || dp.Args != nil:
		// Load Environ to the pipeline run input
		envStruct := &pbtypes.Struct{Fields: make(map[string]*pbtypes.Value)}
		if dp.Environ != nil {
			for k, v := range dp.Environ {
				envStruct.Fields[k] = utils.NewStringValue(v)
			}
		}
		pbStruct.Fields["environ"] = utils.NewStructValue(envStruct)

		// Load Args to the pipeline run input
		argList := make([]*pbtypes.Value, 0)
		if dp.Args != nil {
			for _, argStruct := range dp.Args {
				argList = append(argList, utils.NewStructValue(argStruct))
			}
		}
		pbStruct.Fields["args"] = utils.NewListValue(&pbtypes.ListValue{Values: argList})

		// Load KwArgs to the pipeline run input
		kwArgsStruct := &pbtypes.Struct{Fields: make(map[string]*pbtypes.Value)}
		if dp.KwArgs != nil {
			kwArgsStruct = dp.KwArgs
		}
		pbStruct.Fields["kw_args"] = utils.NewStructValue(kwArgsStruct)
	}
	if len(dp.ParameterMap) > 0 {
		params := &pbtypes.Struct{Fields: make(map[string]*pbtypes.Value, len(dp.ParameterMap))}
		for k, v := range dp.ParameterMap {
			params.Fields[k] = utils.NewStringValue(v)
		}
		pbStruct.Fields["parameter_map"] = utils.NewStructValue(params)
	}
	return pbStruct
}

// generatePipelineRunName generates a unique name for a pipeline run based on timestamp
func generatePipelineRunName(t time.Time) string {
	// Generate random string for uniqueness
	randomStr := generateRandomString(8)
	// Format: pipeline-run-YYYYMMDD-HHMMSS-RANDOM
	return fmt.Sprintf("pipeline-run-%s-%s", t.Format("20060102-150405"), randomStr)
}

// generateRandomString generates a random hex string of specified length
func generateRandomString(length int) string {
	bytes := make([]byte, length/2)
	if _, err := rand.Read(bytes); err != nil {
		// Fallback to timestamp if random fails
		return fmt.Sprintf("%d", time.Now().UnixNano())[:length]
	}
	return hex.EncodeToString(bytes)[:length]
}

// prevScheduledTime returns the scheduled fire time immediately before executionTimestamp
// according to the trigger's schedule configuration.
//
// IMPORTANT — this is NOT the actual last-run timestamp from history.
// It is a purely deterministic value derived from the schedule interval:
//
//	LAST_SCHEDULE_TIMESTAMP = executionTimestamp - cron_interval
//
// Rationale: the trigger workflow does not query historical pipeline runs.
// Instead it uses the schedule's own periodicity as the authoritative interval,
// so the value is stable, reproducible on replay, and requires no I/O.
// This means:
//   - If a run was skipped or failed, the gap will still be exactly one interval.
//   - The value is what would have been scheduled, not what actually ran.
//   - Consumers (pipeline workflows) should treat it as "start of the window
//     this run is responsible for", not "timestamp of the previous successful run".
//
// For IntervalSchedule: lastTs = executionTimestamp - interval (exact subtraction).
// For CronSchedule: lastTs = the previous cron firing time computed by advancing
//
//	Next() from two estimated periods before executionTimestamp.
//
// For BatchRerun or unknown schedule types: returns nil (no meaningful interval).
func prevScheduledTime(t *v2pb.Trigger, executionTimestamp time.Time) *time.Time {
	if t == nil {
		return nil
	}

	switch s := t.TriggerType.(type) {
	case *v2pb.Trigger_IntervalSchedule:
		if s.IntervalSchedule == nil || s.IntervalSchedule.Interval == nil {
			return nil
		}
		interval := time.Duration(s.IntervalSchedule.Interval.Seconds)*time.Second +
			time.Duration(s.IntervalSchedule.Interval.Nanos)
		if interval <= 0 {
			return nil
		}
		prev := executionTimestamp.Add(-interval)
		return &prev

	case *v2pb.Trigger_CronSchedule:
		if s.CronSchedule == nil || s.CronSchedule.Cron == "" {
			return nil
		}
		schedule, err := cron.ParseStandard(s.CronSchedule.Cron)
		if err != nil {
			return nil
		}
		// Estimate the cron period by computing the next firing after executionTimestamp,
		// then start searching from two estimated periods back — this gives us an O(1)
		// search that needs at most 2-3 Next() calls in the common case.
		approxPeriod := schedule.Next(executionTimestamp).Sub(executionTimestamp)
		candidate := schedule.Next(executionTimestamp.Add(-2 * approxPeriod))
		if !candidate.Before(executionTimestamp) {
			return nil
		}
		prev := candidate
		for {
			next := schedule.Next(prev)
			if !next.Before(executionTimestamp) {
				break
			}
			prev = next
		}
		return &prev

	default:
		return nil
	}
}
