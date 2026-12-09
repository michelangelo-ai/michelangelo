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

	"github.com/prometheus/client_golang/prometheus"
	"go.uber.org/fx"
	"go.uber.org/zap"
	"sigs.k8s.io/controller-runtime/pkg/metrics"
)

const (
	// servingCertFile is the file controller-runtime's webhook server loads its
	// serving certificate from in CertDir.
	servingCertFile = "tls.crt"

	// caCertFile is the CA certificate in CertDir. It is served as the
	// CRD conversion caBundle, so the API server stops trusting the webhook
	// once it expires.
	caCertFile = "ca.crt"

	// certExpiryInterval is how often each certificate is re-read. Certificates
	// are renewed weeks before expiry and alerts fire on a scale of days, so
	// a coarse interval is enough; it only has to pick up a rotated file
	// reasonably soon and keep the file reads negligible. Hardcoded on purpose:
	// nothing needs to tune it per environment.
	certExpiryInterval = 5 * time.Minute

	// Label values for the cert label.
	certLabelServing = "serving"
	certLabelCA      = "ca"
)

// certEntry names one certificate file to monitor. The label becomes the value
// of the "cert" label on the exported series.
type certEntry struct {
	label string
	path  string
}

// certEntries returns the certificates monitored for the webhook server.
// To monitor another certificate, add an entry here; the metrics and the alert
// rule that groups by "cert" pick it up without further changes.
func certEntries(certDir string) []certEntry {
	return []certEntry{
		{label: certLabelServing, path: filepath.Join(certDir, servingCertFile)},
		{label: certLabelCA, path: filepath.Join(certDir, caCertFile)},
	}
}

// certExpiryMetrics holds the collectors for certificate expiry reporting.
type certExpiryMetrics struct {
	// expiry is the NotAfter of each certificate as a Unix timestamp. A
	// timestamp (rather than days remaining) keeps the value correct between
	// reads and lets one alert rule compute the remaining time with time().
	expiry *prometheus.GaugeVec
	// readErrors counts failed reads or parses. On a failed read the expiry
	// gauge keeps the last known NotAfter, which stays truthful as time
	// passes (the alert still fires); deleting the series instead would make
	// the alert go silent exactly when the file is broken.
	readErrors *prometheus.CounterVec
}

// newCertExpiryMetrics creates the collectors and registers them on reg.
func newCertExpiryMetrics(reg prometheus.Registerer) *certExpiryMetrics {
	m := &certExpiryMetrics{
		expiry: prometheus.NewGaugeVec(
			prometheus.GaugeOpts{
				Name: "webhook_cert_expiry_timestamp_seconds",
				Help: "Expiry time (NotAfter) of a webhook certificate as a Unix timestamp, by cert",
			},
			[]string{"cert"},
		),
		readErrors: prometheus.NewCounterVec(
			prometheus.CounterOpts{
				Name: "webhook_cert_expiry_read_errors_total",
				Help: "Total number of failed webhook certificate reads or parses, by cert",
			},
			[]string{"cert"},
		),
	}
	reg.MustRegister(m.expiry, m.readErrors)
	return m
}

// defaultCertExpiryMetrics registers the collectors on the controller-runtime
// registry once per process, like the other OSS Prometheus metrics.
var defaultCertExpiryMetrics = sync.OnceValue(func() *certExpiryMetrics {
	return newCertExpiryMetrics(metrics.Registry)
})

// certExpiryParams is the fx parameters for the certificate expiry reporter.
type certExpiryParams struct {
	fx.In

	Config *Configuration
	Logger *zap.Logger
}

// StartCertExpiryReporter registers an fx lifecycle hook that periodically
// exports the expiry time of the webhook certificates.
func StartCertExpiryReporter(lc fx.Lifecycle, params certExpiryParams) {
	logger := params.Logger.With(zap.String("module", moduleName))
	entries := certEntries(params.Config.CertDir)
	m := defaultCertExpiryMetrics()

	var (
		cancel context.CancelFunc
		wg     sync.WaitGroup
	)
	lc.Append(fx.Hook{
		OnStart: func(context.Context) error {
			ctx, c := context.WithCancel(context.Background())
			cancel = c
			wg.Go(func() {
				runCertExpiryReporter(ctx, entries, m, logger, certExpiryInterval)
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

// runCertExpiryReporter reports once immediately, then on every tick until ctx is done.
func runCertExpiryReporter(ctx context.Context, entries []certEntry, m *certExpiryMetrics, logger *zap.Logger, interval time.Duration) {
	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	for {
		reportCertExpiry(entries, m, logger)
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

// reportCertExpiry re-reads every certificate so the value follows a hot
// reload. A failure on one certificate is logged and counted and does not
// affect the others.
func reportCertExpiry(entries []certEntry, m *certExpiryMetrics, logger *zap.Logger) {
	for _, e := range entries {
		notAfter, err := certNotAfter(e.path)
		if err != nil {
			m.readErrors.WithLabelValues(e.label).Inc()
			logger.Warn("failed to read webhook cert expiry",
				zap.String("cert", e.label), zap.String("path", e.path), zap.Error(err))
			continue
		}
		m.expiry.WithLabelValues(e.label).Set(float64(notAfter.Unix()))
	}
}

// certNotAfter returns the NotAfter of the first certificate in the PEM file at path.
func certNotAfter(path string) (time.Time, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return time.Time{}, fmt.Errorf("read certificate: %w", err)
	}
	for {
		var block *pem.Block
		block, data = pem.Decode(data)
		if block == nil {
			return time.Time{}, errors.New("no CERTIFICATE block found in PEM data")
		}
		if block.Type != "CERTIFICATE" {
			continue
		}
		cert, err := x509.ParseCertificate(block.Bytes)
		if err != nil {
			return time.Time{}, fmt.Errorf("parse certificate: %w", err)
		}
		return cert.NotAfter, nil
	}
}
