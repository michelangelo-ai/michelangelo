package minio

import (
	"context"
	"fmt"
	"io"
	"net/url"

	"github.com/michelangelo-ai/michelangelo/go/base/blobstore"
	"github.com/minio/minio-go/v7"
)

var (
	_ blobstore.BlobStoreClient = (*minioClient)(nil)
	_ blobstore.LimitedGetter   = (*minioClient)(nil)
)

const noLimit = -1

// minioClient is a wrapper around the MinIO S3 client.
// It provides methods to interact with S3-compatible storage.
type minioClient struct {
	s3Client *minio.Client
	scheme   string
}

// Get retrieves an object from S3 storage, reads its content,
// unmarshals the JSON data, and returns the result.
// The blobURI is expected to be in the format "s3://bucket/path".
func (a *minioClient) Get(ctx context.Context, blobURI string) ([]byte, error) {
	return a.get(ctx, blobURI, noLimit)
}

// GetLimited retrieves at most limit+1 bytes of a blob from MinIO.
// A result longer than limit tells the caller that the blob is larger than limit.
func (a *minioClient) GetLimited(ctx context.Context, blobURI string, limit int64) ([]byte, error) {
	return a.get(ctx, blobURI, limit)
}

func (a *minioClient) get(ctx context.Context, blobURI string, limit int64) ([]byte, error) {
	// Split the path into bucket and file path.
	parsedURL, err := url.Parse(blobURI)
	if err != nil {
		return nil, fmt.Errorf("failed to parse url: %w", err)
	}
	if parsedURL.Scheme != a.scheme {
		return nil, fmt.Errorf("scheme %s is not supported by minio client", parsedURL.Scheme)
	}
	bucket := parsedURL.Host
	filePath := parsedURL.Path[1:]

	// Retrieve the object from the specified bucket and file path.
	output, err := a.s3Client.GetObject(ctx, bucket, filePath, minio.GetObjectOptions{})
	if err != nil {
		return nil, wrapGetError("failed to get object", blobURI, err)
	}

	var r io.Reader = output
	if limit != noLimit {
		r = io.LimitReader(output, limit+1)
	}
	data, err := io.ReadAll(r)
	if err != nil {
		return nil, wrapGetError("failed to read object", blobURI, err)
	}
	// Close the object to release any associated resources.
	if err = output.Close(); err != nil {
		return nil, fmt.Errorf("failed to close object: %w", err)
	}

	return data, nil
}

// Scheme returns the scheme identifier used by this client.
func (a *minioClient) Scheme() string {
	return a.scheme
}

// isNotFound reports whether err is an S3 "no such key" or "no such bucket" response.
func isNotFound(err error) bool {
	resp := minio.ToErrorResponse(err)
	switch resp.Code {
	case "NoSuchKey", "NoSuchBucket":
		return true
	}
	return false
}

// wrapGetError wraps a GetObject/read error. A missing key or bucket is wrapped
// with blobstore.ErrNotFound, keeping the original minio.ErrorResponse in the
// chain so callers can still use errors.As on it.
func wrapGetError(msg, blobURI string, err error) error {
	if isNotFound(err) {
		return fmt.Errorf("%s: %w: %s: %w", msg, blobstore.ErrNotFound, blobURI, err)
	}
	return fmt.Errorf("%s: %w", msg, err)
}
