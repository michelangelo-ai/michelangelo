// Package storage provides functionality for reading data using different storage protocols.
package storage

import (
	"context"
	"errors"
	"fmt"

	"github.com/cadence-workflow/starlark-worker/activity"
	"github.com/cadence-workflow/starlark-worker/workflow"
	jsoniter "github.com/json-iterator/go"
	tactivity "go.temporal.io/sdk/activity"
	"go.temporal.io/sdk/temporal"
	"go.uber.org/yarpc/yarpcerrors" // YARPC errors for standardized error codes.
	"go.uber.org/zap"               // Logger for structured logging.

	"github.com/michelangelo-ai/michelangelo/go/base/blobstore"
)

// Activities is a package-level variable that holds the activities implementation.
var Activities = (*activities)(nil)

// activities holds implementations for different storage protocols.
// The map keys represent protocol names, and the values are Storage implementations.
type activities struct {
	blobStore *blobstore.BlobStore
}

// ReadIfExistsResult is the result of ReadIfExists. Value is only set when Found is true.
type ReadIfExistsResult struct {
	Found bool `json:"found"`
	Value any  `json:"value"`
}

// Read reads the JSON blob at url and returns it decoded.
// A missing blob returns a non-retryable "not-found" error, so the activity fails at
// once instead of retrying until it expires. Other errors keep their old form.
func (a *activities) Read(ctx context.Context, url string) (any, error) {
	logger := activity.GetLogger(ctx)
	logger.Info("activity-start", zap.Any("url", url))

	data, err := a.blobStore.Get(ctx, url)
	if err != nil {
		if errors.Is(err, blobstore.ErrNotFound) {
			return nil, notFoundError(ctx, err.Error())
		}
		return nil, wrapError(ctx, err)
	}
	return decode(ctx, data)
}

// ReadIfExists reads the JSON blob at url like Read, but returns Found=false instead
// of an error when the blob does not exist. The cache-hit path uses it so an expired
// cached result is treated as a cache miss.
func (a *activities) ReadIfExists(ctx context.Context, url string) (*ReadIfExistsResult, error) {
	logger := activity.GetLogger(ctx)
	logger.Info("activity-start", zap.Any("url", url))

	data, err := a.blobStore.Get(ctx, url)
	if err != nil {
		if errors.Is(err, blobstore.ErrNotFound) {
			logger.Info("blob-not-found", zap.Any("url", url))
			return &ReadIfExistsResult{Found: false}, nil
		}
		return nil, wrapError(ctx, err)
	}
	value, err := decode(ctx, data)
	if err != nil {
		return nil, err
	}
	return &ReadIfExistsResult{Found: true, Value: value}, nil
}

// decode unmarshals JSON data into a generic value.
func decode(ctx context.Context, data []byte) (any, error) {
	var result any
	if err := jsoniter.Unmarshal(data, &result); err != nil {
		return nil, wrapError(ctx, err)
	}
	return result, nil
}

// wrapError wraps err in a custom error whose reason is "<yarpc code>: <message>".
// This is the activity's original error format; it stays retryable.
func wrapError(ctx context.Context, err error) error {
	return workflow.NewCustomError(
		ctx,
		fmt.Sprintf("%s: %s", yarpcerrors.FromError(err).Code().String(), err.Error()),
	)
}

// notFoundError returns a non-retryable "not-found" error.
// On Temporal, starlark-worker's NewCustomError is recorded as type TemporalCustomError
// and never matches a retry policy's non-retryable types, so a native non-retryable
// ApplicationError is returned instead. On Cadence the custom error reason is matched
// against NonRetriableErrorReasons, which include "not-found".
func notFoundError(ctx context.Context, message string) error {
	details := map[string]interface{}{"error": message}
	if tactivity.IsActivity(ctx) {
		return temporal.NewNonRetryableApplicationError(message, yarpcerrors.CodeNotFound.String(), nil, details)
	}
	return workflow.NewCustomError(ctx, yarpcerrors.CodeNotFound.String(), details)
}
