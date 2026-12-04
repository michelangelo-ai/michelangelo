package webhook

import (
	"context"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sync"
	"time"

	"github.com/uber-go/tally"
	"go.uber.org/fx"
	"go.uber.org/zap"
)

const (
	// certExpiryMetricName is the gauge reporting days until the serving
	// certificate expires.
	certExpiryMetricName = "k8s_cert_days_until_expiry"
	certExpiryCertType   = "server"
	certExpiryCertName   = "webhook_tls"
	certExpiryInterval   = 300 * time.Second
	servingCertFile      = "tls.crt"
)

// certExpiryParams is the fx parameters for the certificate expiry reporter.
// The metrics scope is optional so apps without one still start; the reporter
// then emits to a no-op scope.
type certExpiryParams struct {
	fx.In

	Config *Configuration
	Logger *zap.Logger
	Scope  tally.Scope `optional:"true"`
}

// StartCertExpiryReporter registers an fx lifecycle hook that periodically emits
// the days until the webhook serving certificate (tls.crt in the cert dir) expires.
func StartCertExpiryReporter(lc fx.Lifecycle, params certExpiryParams) {
	logger := params.Logger.With(zap.String("module", moduleName))
	scope := params.Scope
	if scope == nil {
		scope = tally.NoopScope
	}
	gauge := scope.Tagged(map[string]string{
		"cert_type": certExpiryCertType,
		"cert_name": certExpiryCertName,
	}).Gauge(certExpiryMetricName)
	certPath := filepath.Join(params.Config.CertDir, servingCertFile)

	var (
		cancel context.CancelFunc
		wg     sync.WaitGroup
	)
	lc.Append(fx.Hook{
		OnStart: func(context.Context) error {
			ctx, c := context.WithCancel(context.Background())
			cancel = c
			wg.Go(func() {
				runCertExpiryReporter(ctx, certPath, gauge, logger, certExpiryInterval)
			})
			return nil
		},
		OnStop: func(context.Context) error {
			if cancel != nil {
				cancel()
			}
			wg.Wait()
			return nil
		},
	})
}

// runCertExpiryReporter emits once immediately, then on every tick until ctx is done.
func runCertExpiryReporter(ctx context.Context, certPath string, gauge tally.Gauge, logger *zap.Logger, interval time.Duration) {
	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	for {
		emitCertExpiry(certPath, gauge, logger, time.Now())
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

// emitCertExpiry re-reads the certificate on every call so the value stays correct
// after a hot reload. On any read or parse error it logs and emits nothing.
func emitCertExpiry(certPath string, gauge tally.Gauge, logger *zap.Logger, now time.Time) {
	days, err := certDaysUntilExpiry(certPath, now)
	if err != nil {
		logger.Warn("failed to compute webhook cert expiry", zap.String("path", certPath), zap.Error(err))
		return
	}
	gauge.Update(days)
}

// certDaysUntilExpiry returns the days between now and the NotAfter of the first
// certificate in the PEM file at certPath. The value is negative once expired.
func certDaysUntilExpiry(certPath string, now time.Time) (float64, error) {
	data, err := os.ReadFile(certPath)
	if err != nil {
		return 0, fmt.Errorf("read certificate: %w", err)
	}
	for {
		var block *pem.Block
		block, data = pem.Decode(data)
		if block == nil {
			return 0, errors.New("no CERTIFICATE block found in PEM data")
		}
		if block.Type != "CERTIFICATE" {
			continue
		}
		cert, err := x509.ParseCertificate(block.Bytes)
		if err != nil {
			return 0, fmt.Errorf("parse certificate: %w", err)
		}
		return cert.NotAfter.Sub(now).Hours() / 24, nil
	}
}
