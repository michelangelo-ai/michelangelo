package apihook

import (
	"context"
	"fmt"

	"go.uber.org/zap"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	gogoproto "github.com/gogo/protobuf/proto"
	pbtypes "github.com/gogo/protobuf/types"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"

	"github.com/michelangelo-ai/michelangelo/go/api"
	"github.com/michelangelo-ai/michelangelo/go/api/utils"
	"github.com/michelangelo-ai/michelangelo/go/cascadedelete"
	pipelineapihook "github.com/michelangelo-ai/michelangelo/go/components/pipeline/apihook"
	pipelinerunutils "github.com/michelangelo-ai/michelangelo/go/components/pipelinerun/actors/utils"
	apipb "github.com/michelangelo-ai/michelangelo/proto-go/api"
	v2 "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
)

// pipelineKind is the Revision.Spec.BaseType.Kind value for Pipeline snapshots.
// Revisions also snapshot other resource kinds (models, deployments), which are
// not valid targets for a PipelineRun.
const pipelineKind = "Pipeline"

// platformManagedAnnotations are annotation keys Michelangelo owns and manages
// itself. They must never be copied from a Revision's snapshotted Pipeline onto
// a PipelineRun.
//
// MetadataStoragePrimaryKeyAnnotation is the dangerous one: it is the stable key
// the ingester uses to address a row in MySQL. Copying it from the Pipeline makes
// every revision-pinned run of that Pipeline inherit the Pipeline's primary key,
// so all of them upsert onto the single row keyed by the Pipeline's uid and
// silently overwrite each other's blobs. The rest are lifecycle markers that only
// make sense on the object that actually owns them.
var platformManagedAnnotations = map[string]struct{}{
	api.MetadataStoragePrimaryKeyAnnotation: {},
	api.ImmutableAnnotation:                 {},
	api.DeletingAnnotation:                  {},
	api.DeletePropagationAnnotation:         {},
}

// RegisterPipelineRunAPIHook registers the API hook that stamps the owning
// Pipeline as the controller ownerReference on PipelineRuns at creation, and
// stamps the owning Pipeline's type as the michelangelo/SourcePipelineType
// label. Both are best-effort: if the owning Pipeline can't be resolved,
// creation proceeds without them. It also defaults api.EnvironmentLabel when
// the caller did not supply one. defaultEnv is the operator-configured
// default environment label value (empty when unconfigured, in which case
// api.UnspecifiedEnvironment is used instead).
func RegisterPipelineRunAPIHook(logger *zap.Logger, apiHandler api.Handler, scheme *runtime.Scheme, defaultEnv string, d *pipelineapihook.Declarative) {
	v2.RegisterPipelineRunAPIHook(apiHook{
		logger:      logger,
		apiHandler:  apiHandler,
		scheme:      scheme,
		defaultEnv:  defaultEnv,
		declarative: d,
	})
}

type apiHook struct {
	v2.NoopPipelineRunAPIHook
	logger      *zap.Logger
	apiHandler  api.Handler
	scheme      *runtime.Scheme
	defaultEnv  string
	declarative *pipelineapihook.Declarative
}

func (a apiHook) BeforeCreate(ctx context.Context, request *v2.CreatePipelineRunRequest) error {
	setIfAbsent(request.PipelineRun, api.EnvironmentLabel, a.defaultEnvironment())

	explicitRevision := request.PipelineRun.Spec.GetRevision().GetName()

	// Fetch the live Pipeline once when a pipeline ref is present. Used both to
	// optionally pin status.latestRevision and to stamp ownerRef / notifications.
	pipeline := a.getReferencedPipeline(ctx, request.PipelineRun)

	// Resolve a revision into an inline PipelineSpec before ownerRef stamping, so
	// stamping and notification inheritance observe any backfilled Spec.Pipeline.
	//
	// Priority:
	//  1. Explicit Spec.Revision — must resolve; failure rejects the create.
	//  2. Else Pipeline.Status.LatestRevision — pin that snapshot when present.
	//     If the Revision CR is missing, fall back to the live Pipeline path.
	if explicitRevision != "" {
		if err := a.resolveRevision(ctx, request); err != nil {
			a.logger.Error("BeforeCreate: failed to resolve pinned revision",
				zap.String("revision", request.PipelineRun.Spec.GetRevision().GetName()),
				zap.String("pipelinerun", request.PipelineRun.GetName()),
				zap.Error(err))
			return err
		}
	} else if err := a.tryResolveLatestRevision(ctx, request, pipeline); err != nil {
		a.logger.Error("BeforeCreate: failed to resolve pipeline status.latestRevision",
			zap.String("pipelinerun", request.PipelineRun.GetName()),
			zap.Error(err))
		return err
	}

	// resolveRevision may have backfilled Spec.Pipeline from the revision's base
	// resource; fetch now if we did not already have the live Pipeline.
	if pipeline == nil {
		pipeline = a.getReferencedPipeline(ctx, request.PipelineRun)
	}

	if err := a.checkDeclarativeSource(ctx, request.PipelineRun, pipeline, explicitRevision); err != nil {
		return err
	}

	if pipeline == nil {
		a.logger.Info("BeforeCreate: no pipeline reference, skipping ownerRef/notifications")
		return nil
	}

	if len(request.PipelineRun.Spec.Notifications) == 0 && len(pipeline.Spec.Notifications) > 0 {
		request.PipelineRun.Spec.Notifications = pipeline.Spec.Notifications
		a.logger.Info("BeforeCreate: copied notifications from Pipeline to PipelineRun",
			zap.Int("count", len(pipeline.Spec.Notifications)))
	}

	api.StampSourcePipelineTypeLabelOnCreate(request.PipelineRun, pipeline.Spec.GetType().String())

	return cascadedelete.StampOwnerRefOnCreate(ctx, a.logger, a.scheme, request.PipelineRun, pipeline)
}

// BeforeUpdate defaults api.EnvironmentLabel when the caller did not supply
// one, the same as BeforeCreate. It is intentionally narrow: unlike Model's
// BeforeUpdate, PipelineRun has no source resource to inherit the label
// from, so this only ever fills in the configured default when the label is
// absent and never overwrites a value the caller (or a prior update) set. It
// also guards against a nil Annotations map, since callers/serialization can
// leave it unset and later merges into the map would otherwise panic.
func (a apiHook) BeforeUpdate(ctx context.Context, request *v2.UpdatePipelineRunRequest) error {
	if request.PipelineRun.Annotations == nil {
		request.PipelineRun.Annotations = map[string]string{}
		a.logger.Warn("BeforeUpdate: pipeline run annotations are nil, creating a new map",
			zap.String("pipelinerun", request.PipelineRun.GetName()))
	}

	setIfAbsent(request.PipelineRun, api.EnvironmentLabel, a.defaultEnvironment())
	return a.checkDeclarativeUpdate(ctx, request.PipelineRun)
}

func (a apiHook) checkDeclarativeUpdate(ctx context.Context, run *v2.PipelineRun) error {
	stored := &v2.PipelineRun{}
	if err := a.apiHandler.Get(ctx, run.Namespace, run.Name, &metav1.GetOptions{}, stored); err == nil {
		if sameRunSource(&stored.Spec, &run.Spec) {
			return nil
		}
		if startedDeclarative(stored) && !gogoproto.Equal(stored.Spec.Input, run.Spec.Input) {
			return status.Error(codes.FailedPrecondition, "the run input cannot change after the run starts")
		}
	}
	var referenced *v2.Pipeline
	if run.Spec.PipelineSpec == nil {
		referenced = a.getReferencedPipeline(ctx, run)
	}
	return a.checkDeclarativeSource(ctx, run, referenced, "")
}

// startedDeclarative reports whether run is a declarative run that has
// reached the workflow start. The workflow reads the run input only at start.
func startedDeclarative(run *v2.PipelineRun) bool {
	source := run.Status.GetSourcePipeline().GetPipeline()
	return source != nil &&
		source.Spec.GetManifest().GetType() == v2.PIPELINE_MANIFEST_TYPE_DECLARATIVE &&
		pipelinerunutils.GetStep(run, pipelinerunutils.ExecuteWorkflowStepName) != nil
}

func sameRunSource(a, b *v2.PipelineRunSpec) bool {
	return gogoproto.Equal(a.PipelineSpec, b.PipelineSpec) &&
		gogoproto.Equal(a.Pipeline, b.Pipeline) &&
		gogoproto.Equal(a.Revision, b.Revision) &&
		gogoproto.Equal(a.Input, b.Input)
}

// getReferencedPipeline loads Spec.Pipeline when set. Any Get failure (including
// not-found) returns nil: latestRevision pinning then no-ops (live fallback),
// and ownerRef/notification stamping is skipped.
func (a apiHook) getReferencedPipeline(ctx context.Context, run *v2.PipelineRun) *v2.Pipeline {
	pipelineRef := run.Spec.GetPipeline()
	if pipelineRef.GetName() == "" {
		return nil
	}

	namespace := resourceNamespace(pipelineRef, run.GetNamespace())
	a.logger.Info("BeforeCreate: fetching pipeline",
		zap.String("pipeline", pipelineRef.GetName()),
		zap.String("namespace", namespace),
		zap.String("pipelinerun", run.GetName()))

	pipeline := &v2.Pipeline{}
	if err := a.apiHandler.Get(ctx, namespace, pipelineRef.GetName(), &metav1.GetOptions{}, pipeline); err != nil {
		if utils.IsNotFoundError(err) {
			a.logger.Info("BeforeCreate: pipeline not found",
				zap.String("pipeline", pipelineRef.GetName()),
				zap.String("namespace", namespace))
			return nil
		}
		// Soft for ownerRef/notifications: a transient Get failure should not
		// block PipelineRun create. Callers that require the Pipeline (latest
		// revision pinning) treat nil as "no pin".
		a.logger.Warn("BeforeCreate: failed to get Pipeline",
			zap.String("pipeline", pipelineRef.GetName()),
			zap.String("namespace", namespace),
			zap.Error(err))
		return nil
	}
	return pipeline
}

func (a apiHook) checkDeclarativeSource(ctx context.Context, run *v2.PipelineRun, referenced *v2.Pipeline, explicitRevision string) error {
	spec := run.Spec.GetPipelineSpec()
	if spec == nil {
		if referenced != nil && referenced.Spec.GetManifest().GetType() == v2.PIPELINE_MANIFEST_TYPE_DECLARATIVE {
			if err := requireSourceInRunNamespace(run); err != nil {
				return err
			}
		}
		if p := a.runNamespacePipeline(ctx, run, referenced); p != nil {
			spec = &p.Spec
		}
	}
	return checkDeclarativeRun(run, spec, explicitRevision, a.declarative)
}

// runNamespacePipeline returns the Pipeline that the SourcePipeline actor runs
// for a run by name: the named Pipeline in the run namespace. The reference
// can name another namespace, so referenced is reused only when it comes from
// the run namespace. A Get failure returns nil. The hook then skips the
// declarative check, and the run controller still checks the pin digest.
func (a apiHook) runNamespacePipeline(ctx context.Context, run *v2.PipelineRun, referenced *v2.Pipeline) *v2.Pipeline {
	ref := run.Spec.GetPipeline()
	runNS := run.GetNamespace()
	if ref.GetName() == "" {
		return nil
	}
	if resourceNamespace(ref, runNS) == runNS {
		return referenced
	}
	pipeline := &v2.Pipeline{}
	if err := a.apiHandler.Get(ctx, runNS, ref.GetName(), &metav1.GetOptions{}, pipeline); err != nil {
		a.logger.Info("BeforeCreate: no pipeline in the run namespace for the declarative check",
			zap.String("pipeline", ref.GetName()),
			zap.String("namespace", runNS),
			zap.Error(err))
		return nil
	}
	return pipeline
}

// tryResolveLatestRevision sets Spec.Revision from pipeline.Status.LatestRevision
// and resolves it. Missing latestRevision (nil pipeline, unset pointer, empty
// name, or Revision CR not found) leaves the request unchanged so execution
// falls back to the live Pipeline. Other resolution errors reject the create.
func (a apiHook) tryResolveLatestRevision(ctx context.Context, request *v2.CreatePipelineRunRequest, pipeline *v2.Pipeline) error {
	if request.PipelineRun.Spec.GetPipelineSpec() != nil {
		// Dev-run / already-inlined spec wins; do not override with latestRevision.
		return nil
	}
	if pipeline == nil {
		return nil
	}

	latest := pipeline.Status.GetLatestRevision()
	if latest.GetName() == "" {
		a.logger.Info("BeforeCreate: pipeline has no status.latestRevision; falling back to live Pipeline",
			zap.String("pipeline", pipeline.Name),
			zap.String("namespace", pipeline.Namespace))
		return nil
	}

	revisionNamespace := resourceNamespace(latest, pipeline.Namespace)
	request.PipelineRun.Spec.Revision = &apipb.ResourceIdentifier{
		Name:      latest.GetName(),
		Namespace: revisionNamespace,
	}

	if err := a.resolveRevision(ctx, request); err != nil {
		// Clear the tentative pin so SourcePipelineActor still sees a plain
		// live-Pipeline run when the Revision CR is gone.
		request.PipelineRun.Spec.Revision = nil
		request.PipelineRun.Spec.PipelineSpec = nil
		if utils.IsNotFoundError(err) {
			a.logger.Info("BeforeCreate: status.latestRevision CR not found; falling back to live Pipeline",
				zap.String("revision", latest.GetName()),
				zap.String("namespace", revisionNamespace),
				zap.String("pipeline", pipeline.Name),
				zap.Error(err))
			return nil
		}
		return err
	}

	takeLivePin(request.PipelineRun.Spec.PipelineSpec, pipeline)

	a.logger.Info("BeforeCreate: pinned status.latestRevision into inline pipeline spec",
		zap.String("revision", latest.GetName()),
		zap.String("namespace", revisionNamespace),
		zap.String("pipeline", pipeline.Name),
		zap.String("pipelinerun", request.PipelineRun.GetName()))
	return nil
}

// resourceNamespace returns ref.Namespace, or fallback when the ref omits it.
func resourceNamespace(ref *apipb.ResourceIdentifier, fallback string) string {
	if ns := ref.GetNamespace(); ns != "" {
		return ns
	}
	return fallback
}

// resolveRevision loads the Revision CR pinned by Spec.Revision and normalises
// the request into the same shape as a dev-run: the snapshotted Pipeline's spec
// is assigned to Spec.PipelineSpec, so the execution path (SourcePipelineActor)
// needs no revision-aware logic and never reads the live, mutable Pipeline.
//
// It also:
//   - rejects the create when Spec.Pipeline is set and does not match the
//     revision's base resource (name or namespace), so we never execute B's
//     snapshot while stamping ownerRef / notifications from A;
//   - backfills Spec.Pipeline from the revision's base resource when the caller
//     supplied only a revision, so ownerRef stamping and notification
//     inheritance keep working;
//   - carries the snapshot's annotations (e.g. the uniflow image ID) onto the
//     PipelineRun, since the dev-run path builds the synthesized Pipeline's
//     annotations from the PipelineRun rather than a live Pipeline.
//
// Any resolution failure is returned as an error so the create is rejected.
func (a apiHook) resolveRevision(ctx context.Context, request *v2.CreatePipelineRunRequest) error {
	revisionRef := request.PipelineRun.Spec.GetRevision()

	if request.PipelineRun.Spec.GetPipelineSpec() != nil {
		return fmt.Errorf("pipeline run %q sets both spec.revision (%s) and an inline spec.pipelineSpec; supply exactly one",
			request.PipelineRun.GetName(), revisionRef.GetName())
	}

	namespace := resourceNamespace(revisionRef, request.PipelineRun.GetNamespace())

	rev := &v2.Revision{}
	if err := a.apiHandler.Get(ctx, namespace, revisionRef.GetName(), &metav1.GetOptions{}, rev); err != nil {
		// Returned unwrapped: the handler already reports namespace and name, and
		// callers classify it with utils.IsNotFoundError, which does not walk the
		// error chain.
		return err
	}

	// Revisions snapshot several resource kinds. Pinning a run to a non-Pipeline
	// revision is a caller bug and must be a loud error, not a fallback.
	kind := ""
	if baseType := rev.Spec.GetBaseType(); baseType != nil {
		kind = baseType.Kind
	}
	if kind != pipelineKind {
		return fmt.Errorf("revision %s/%s snapshots kind %q, not %q; it cannot be used for a pipeline run",
			namespace, revisionRef.GetName(), kind, pipelineKind)
	}

	if rev.Spec.GetContent() == nil {
		return fmt.Errorf("revision %s/%s has no snapshotted content", namespace, revisionRef.GetName())
	}

	pipeline := &v2.Pipeline{}
	if err := pbtypes.UnmarshalAny(rev.Spec.Content, pipeline); err != nil {
		return fmt.Errorf("unmarshal snapshotted pipeline from revision %s/%s: %w", namespace, revisionRef.GetName(), err)
	}

	pipelineRef := request.PipelineRun.Spec.GetPipeline()
	base := rev.Spec.GetBaseResource()
	runNS := request.PipelineRun.GetNamespace()
	if pipelineRef.GetName() == "" {
		request.PipelineRun.Spec.Pipeline = base
	} else if pipelineRef.GetName() != base.GetName() || resourceNamespace(pipelineRef, runNS) != resourceNamespace(base, runNS) {
		return fmt.Errorf("pipeline run %q references pipeline %s/%s but revision %s/%s snapshots %s/%s",
			request.PipelineRun.GetName(),
			resourceNamespace(pipelineRef, runNS), pipelineRef.GetName(),
			namespace, revisionRef.GetName(),
			resourceNamespace(base, runNS), base.GetName())
	}

	request.PipelineRun.Spec.PipelineSpec = &pipeline.Spec

	for k, v := range pipeline.GetAnnotations() {
		// Platform-managed annotations are never inherited from the snapshot; see
		// platformManagedAnnotations for why the primary-key annotation in particular
		// would corrupt the metadata store.
		if _, managed := platformManagedAnnotations[k]; managed {
			continue
		}
		if request.PipelineRun.Annotations == nil {
			request.PipelineRun.Annotations = map[string]string{}
		}
		// PipelineRun-supplied annotations win over the snapshot's.
		if _, ok := request.PipelineRun.Annotations[k]; !ok {
			request.PipelineRun.Annotations[k] = v
		}
	}

	a.logger.Info("BeforeCreate: resolved pinned revision into inline pipeline spec",
		zap.String("revision", revisionRef.GetName()),
		zap.String("namespace", namespace),
		zap.String("pipelinerun", request.PipelineRun.GetName()))

	return nil
}

// defaultEnvironment returns the configured default, or
// api.UnspecifiedEnvironment when the operator has configured none.
func (a apiHook) defaultEnvironment() string {
	if a.defaultEnv == "" {
		return api.UnspecifiedEnvironment
	}
	return a.defaultEnv
}

func setIfAbsent(run *v2.PipelineRun, key, value string) {
	if run.ObjectMeta.Labels == nil {
		run.ObjectMeta.Labels = map[string]string{}
	}
	if _, ok := run.ObjectMeta.Labels[key]; !ok {
		run.ObjectMeta.Labels[key] = value
	}
}
