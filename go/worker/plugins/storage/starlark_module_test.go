package storage

import (
	"context"
	"errors"
	"testing"

	"github.com/cadence-workflow/starlark-worker/service"
	"github.com/stretchr/testify/mock"
	"github.com/stretchr/testify/suite"
	"go.starlark.net/starlark"

	"github.com/michelangelo-ai/michelangelo/go/worker/activities/storage"
)

type StorageModuleTestSuite struct {
	suite.Suite
	service.TestSuite
	env *service.TestEnvironment
}

func TestStorageModuleSuite(t *testing.T) {
	suite.Run(t, new(StorageModuleTestSuite))
}

func (s *StorageModuleTestSuite) SetupTest() {
	s.env = s.NewTestEnvironment(s.T(), &service.TestEnvironmentParams{
		RootDirectory: "testdata",
		Plugins:       map[string]service.IPlugin{pluginID: Plugin},
	})
}

func (s *StorageModuleTestSuite) TearDownTest() {
	s.env.Cadence.AssertExpectations(s.T())
	s.env.Temporal.AssertExpectations(s.T())
}

func (s *StorageModuleTestSuite) TestReadIfExists_Found() {
	env := s.env.Cadence.GetTestWorkflowEnvironment()
	env.RegisterActivity(storage.Activities.ReadIfExists)
	env.OnActivity(storage.Activities.ReadIfExists, mock.Anything, "s3://bucket/cache/a.json").Once().
		Return(&storage.ReadIfExistsResult{Found: true, Value: map[string]any{"k": "v"}}, nil)

	s.env.Cadence.ExecuteFunction("/test.star", "test_read_if_exists", starlark.Tuple{starlark.String("s3://bucket/cache/a.json")}, nil, nil)
	var res map[string]any
	s.Require().NoError(s.env.Cadence.GetResult(&res))
	s.Require().Equal(true, res["found"])
	s.Require().Equal(map[string]any{"k": "v"}, res["value"])
}

func (s *StorageModuleTestSuite) TestReadIfExists_NotFound() {
	env := s.env.Cadence.GetTestWorkflowEnvironment()
	env.RegisterActivity(storage.Activities.ReadIfExists)
	env.OnActivity(storage.Activities.ReadIfExists, mock.Anything, "s3://bucket/cache/missing.json").Once().
		Return(&storage.ReadIfExistsResult{Found: false}, nil)

	s.env.Cadence.ExecuteFunction("/test.star", "test_read_if_exists", starlark.Tuple{starlark.String("s3://bucket/cache/missing.json")}, nil, nil)
	var res map[string]any
	s.Require().NoError(s.env.Cadence.GetResult(&res))
	s.Require().Equal(false, res["found"])
	s.Require().Nil(res["value"])
}

func (s *StorageModuleTestSuite) TestReadIfExists_ActivityError() {
	env := s.env.Cadence.GetTestWorkflowEnvironment()
	env.RegisterActivity(storage.Activities.ReadIfExists)
	env.OnActivity(storage.Activities.ReadIfExists, mock.Anything, mock.Anything).
		Return(nil, errors.New("boom"))

	s.env.Cadence.ExecuteFunction("/test.star", "test_read_if_exists", starlark.Tuple{starlark.String("s3://bucket/cache/a.json")}, nil, nil)
	var res map[string]any
	s.Require().Error(s.env.Cadence.GetResult(&res))
}

func (s *StorageModuleTestSuite) TestRead() {
	env := s.env.Cadence.GetTestWorkflowEnvironment()
	env.RegisterActivity(storage.Activities.Read)
	env.OnActivity(storage.Activities.Read, mock.Anything, "s3://bucket/run/result.json").Once().
		Return(func(_ context.Context, _ string) (any, error) { return map[string]any{"ok": true}, nil })

	s.env.Cadence.ExecuteFunction("/test.star", "test_read", starlark.Tuple{starlark.String("s3://bucket/run/result.json")}, nil, nil)
	var res map[string]any
	s.Require().NoError(s.env.Cadence.GetResult(&res))
	s.Require().Equal(true, res["ok"])
}

func (s *StorageModuleTestSuite) TestHasReadIfExists() {
	s.env.Cadence.ExecuteFunction("/test.star", "test_has_read_if_exists", nil, nil, nil)
	var res bool
	s.Require().NoError(s.env.Cadence.GetResult(&res))
	s.Require().True(res)
}
