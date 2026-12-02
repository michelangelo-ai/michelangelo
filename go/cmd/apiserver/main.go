package main

import (
	"github.com/michelangelo-ai/michelangelo/go/api"
	"github.com/michelangelo-ai/michelangelo/go/api/crd"
	apihandler "github.com/michelangelo-ai/michelangelo/go/api/handler"
	"github.com/michelangelo-ai/michelangelo/go/auth"
	baseconfig "github.com/michelangelo-ai/michelangelo/go/base/config"
	"github.com/michelangelo-ai/michelangelo/go/base/env"
	"github.com/michelangelo-ai/michelangelo/go/base/zapfx"
	modelapihook "github.com/michelangelo-ai/michelangelo/go/components/model/apihook"
	pipelineapihook "github.com/michelangelo-ai/michelangelo/go/components/pipeline/apihook"
	pipelinerunapihook "github.com/michelangelo-ai/michelangelo/go/components/pipelinerun/apihook"
	projectapihook "github.com/michelangelo-ai/michelangelo/go/components/project/apihook"
	"github.com/michelangelo-ai/michelangelo/go/components/secretparams"
	triggerrunapihook "github.com/michelangelo-ai/michelangelo/go/components/triggerrun/apihook"
	"github.com/michelangelo-ai/michelangelo/go/logging"
	v2pb "github.com/michelangelo-ai/michelangelo/proto-go/api/v2"
	"github.com/uber-go/tally"
	uberconfig "go.uber.org/config"
	"go.uber.org/fx"
	"go.uber.org/zap"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/client-go/kubernetes/scheme"
)

const serverName = "ma-apiserver"

func main() {
	fx.New(
		opts(),
	).Run()
}

func opts() fx.Option {
	return fx.Options(
		env.Module,
		baseconfig.Module,
		zapfx.Module,
		fx.Invoke(printConfig),
		apihandler.APIServerModule,
		auth.AuthModule,
		logging.DummyAuditLogModule,
		fx.Provide(getTallyScope),
		fx.Provide(baseconfig.GetK8sConfig),
		fx.Provide(getYARPCConfig),
		fx.Provide(baseconfig.GetMetadataStorageConfig),
		fx.Provide(baseconfig.GetMySQLConfig),
		fx.Provide(provideMetadataStorage),
		fx.Provide(provideDispatcher),
		fx.Provide(getScheme),
		fx.Provide(apihandler.NewConfig),
		fx.Invoke(projectapihook.RegisterProjectAPIHook),
		// Cascade-delete: stamp the owning Pipeline ownerReference on runs at
		// creation. Also defaults api.EnvironmentLabel from the
		// operator-configured PipelineRunDefaultEnvironment.
		fx.Invoke(func(logger *zap.Logger, apiHandler api.Handler, scheme *runtime.Scheme, conf apihandler.Config, d *pipelineapihook.Declarative) {
			pipelinerunapihook.RegisterPipelineRunAPIHook(logger, apiHandler, scheme, conf.PipelineRunDefaultEnvironment, d)
		}),
		fx.Invoke(func(logger *zap.Logger, apiHandler api.Handler, scheme *runtime.Scheme, conf apihandler.Config) {
			triggerrunapihook.RegisterTriggerRunAPIHook(logger, apiHandler, scheme, conf.PipelineRunDefaultEnvironment)
		}),
		fx.Invoke(func(logger *zap.Logger, apiHandler api.Handler, conf apihandler.Config) {
			modelapihook.RegisterModelAPIHook(logger, apiHandler, conf.PipelineRunDefaultEnvironment)
		}),
		// Warn about or reject credential-like literals in pipeline parameters.
		fx.Provide(secretparams.NewConfig),
		fx.Invoke(secretparams.RegisterAPIHooks),
		fx.Provide(pipelineapihook.NewConfig),
		fx.Provide(pipelineapihook.NewDeclarative),
		fx.Invoke(registerDeclarativeHook),
		v2pb.CachedOutputSvcModule,
		v2pb.ClusterSvcModule,
		v2pb.DeploymentSvcModule,
		v2pb.InferenceServerSvcModule,
		v2pb.ModelFamilySvcModule,
		v2pb.ModelSvcModule,
		v2pb.PipelineRunSvcModule,
		v2pb.PipelineSvcModule,
		v2pb.ProjectSvcModule,
		v2pb.RayClusterSvcModule,
		v2pb.RayJobSvcModule,
		v2pb.RevisionSvcModule,
		v2pb.SparkJobSvcModule,
		v2pb.TriggerRunSvcModule,
		crd.Module,
		crd.SyncCRDs(v2pb.GroupVersion.Group,
			[]string{},
			v2pb.YamlSchemas),
		fx.Invoke(registerProcedures),
		fx.Invoke(startYARPCServer),
	)
}

func getTallyScope() (tally.Scope, error) {
	s, _ := tally.NewRootScopeWithDefaultInterval(tally.ScopeOptions{
		Prefix: serverName,
	})
	return s, nil
}

func getScheme() (*runtime.Scheme, error) {
	s := scheme.Scheme
	if err := v2pb.AddToScheme(s); err != nil {
		return nil, err
	}
	return s, nil
}

// registerDeclarativeHook logs the loaded declarative interpreter releases and
// registers the Pipeline API hook. A release load error fails apiserver start
// in NewDeclarative.
func registerDeclarativeHook(logger *zap.Logger, apiHandler api.Handler, conf pipelineapihook.Config, d *pipelineapihook.Declarative) {
	logger.Info("declarative pipelines",
		zap.Bool("enabled", conf.Enabled),
		zap.String("defaultInterpreter", conf.DefaultInterpreter),
		zap.Strings("releases", d.Versions()))
	pipelineapihook.RegisterPipelineAPIHook(apiHandler, d)
}

func printConfig(logger *zap.Logger, provider uberconfig.Provider) {
	logger.Info("Configuration", zap.Any("config", provider.Get(uberconfig.Root)))
}
