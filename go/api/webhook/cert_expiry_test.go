package webhook

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/pem"
	"math/big"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/testutil"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"go.uber.org/fx"
	"go.uber.org/fx/fxtest"
	"go.uber.org/zap"
	"go.uber.org/zap/zaptest"
)

// pemCertWithNotAfter returns a self-signed PEM certificate that expires at notAfter.
func pemCertWithNotAfter(t *testing.T, notAfter time.Time) []byte {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	require.NoError(t, err)
	tmpl := &x509.Certificate{
		SerialNumber: big.NewInt(1),
		Subject:      pkix.Name{CommonName: "test-webhook"},
		NotBefore:    notAfter.Add(-24 * time.Hour),
		NotAfter:     notAfter,
	}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &key.PublicKey, key)
	require.NoError(t, err)
	return pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})
}

func TestReportCertExpiry(t *testing.T) {
	t.Parallel()

	notAfter := time.Date(2027, 3, 1, 12, 0, 0, 0, time.UTC)

	tests := []struct {
		name    string
		entries func(t *testing.T) []certEntry
		want    map[string]float64
	}{
		{
			name: "value is the cert NotAfter as a Unix timestamp",
			entries: func(t *testing.T) []certEntry {
				p := filepath.Join(t.TempDir(), "tls.crt")
				require.NoError(t, os.WriteFile(p, pemCertWithNotAfter(t, notAfter), 0o600))
				return []certEntry{{label: "serving", path: p}}
			},
			want: map[string]float64{"serving": float64(notAfter.Unix())},
		},
		{
			name: "expired cert reports a timestamp in the past",
			entries: func(t *testing.T) []certEntry {
				p := filepath.Join(t.TempDir(), "tls.crt")
				require.NoError(t, os.WriteFile(p, pemCertWithNotAfter(t, notAfter.Add(-3650*24*time.Hour)), 0o600))
				return []certEntry{{label: "serving", path: p}}
			},
			want: map[string]float64{"serving": float64(notAfter.Add(-3650 * 24 * time.Hour).Unix())},
		},
		{
			name: "leaf-first chain reports the leaf",
			entries: func(t *testing.T) []certEntry {
				p := filepath.Join(t.TempDir(), "tls.crt")
				chain := append(pemCertWithNotAfter(t, notAfter), pemCertWithNotAfter(t, notAfter.Add(365*24*time.Hour))...)
				require.NoError(t, os.WriteFile(p, chain, 0o600))
				return []certEntry{{label: "serving", path: p}}
			},
			want: map[string]float64{"serving": float64(notAfter.Unix())},
		},
		{
			name: "two certs get one series each",
			entries: func(t *testing.T) []certEntry {
				dir := t.TempDir()
				a := filepath.Join(dir, "a.crt")
				b := filepath.Join(dir, "b.crt")
				require.NoError(t, os.WriteFile(a, pemCertWithNotAfter(t, notAfter), 0o600))
				require.NoError(t, os.WriteFile(b, pemCertWithNotAfter(t, notAfter.Add(48*time.Hour)), 0o600))
				return []certEntry{{label: "a", path: a}, {label: "b", path: b}}
			},
			want: map[string]float64{
				"a": float64(notAfter.Unix()),
				"b": float64(notAfter.Add(48 * time.Hour).Unix()),
			},
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			m := newCertExpiryMetrics(prometheus.NewRegistry())

			reportCertExpiry(tt.entries(t), m, zaptest.NewLogger(t))

			assert.Equal(t, len(tt.want), testutil.CollectAndCount(m.expiry))
			for label, want := range tt.want {
				assert.Equal(t, want, testutil.ToFloat64(m.expiry.WithLabelValues(label)), label)
				assert.Zero(t, testutil.ToFloat64(m.readErrors.WithLabelValues(label)), label)
			}
		})
	}
}

func TestReportCertExpiry_readError(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name string
		path func(t *testing.T) string
	}{
		{
			name: "missing file",
			path: func(t *testing.T) string { return filepath.Join(t.TempDir(), "tls.crt") },
		},
		{
			name: "empty file",
			path: func(t *testing.T) string {
				p := filepath.Join(t.TempDir(), "tls.crt")
				require.NoError(t, os.WriteFile(p, nil, 0o600))
				return p
			},
		},
		{
			name: "non-PEM file",
			path: func(t *testing.T) string {
				p := filepath.Join(t.TempDir(), "tls.crt")
				require.NoError(t, os.WriteFile(p, []byte("not a certificate"), 0o600))
				return p
			},
		},
		{
			name: "PEM block with corrupt DER",
			path: func(t *testing.T) string {
				p := filepath.Join(t.TempDir(), "tls.crt")
				bad := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: []byte("garbage")})
				require.NoError(t, os.WriteFile(p, bad, 0o600))
				return p
			},
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			m := newCertExpiryMetrics(prometheus.NewRegistry())

			assert.NotPanics(t, func() {
				reportCertExpiry([]certEntry{{label: "serving", path: tt.path(t)}}, m, zaptest.NewLogger(t))
			})

			assert.Zero(t, testutil.CollectAndCount(m.expiry), "no expiry series is created from an unreadable file")
			assert.Equal(t, 1.0, testutil.ToFloat64(m.readErrors.WithLabelValues("serving")))
		})
	}
}

func TestReportCertExpiry_readErrorKeepsLastValueAndOtherCerts(t *testing.T) {
	t.Parallel()

	notAfter := time.Date(2027, 3, 1, 12, 0, 0, 0, time.UTC)
	dir := t.TempDir()
	broken := filepath.Join(dir, "broken.crt")
	healthy := filepath.Join(dir, "healthy.crt")
	require.NoError(t, os.WriteFile(broken, pemCertWithNotAfter(t, notAfter), 0o600))
	require.NoError(t, os.WriteFile(healthy, pemCertWithNotAfter(t, notAfter.Add(24*time.Hour)), 0o600))
	entries := []certEntry{{label: "broken", path: broken}, {label: "healthy", path: healthy}}
	m := newCertExpiryMetrics(prometheus.NewRegistry())
	logger := zaptest.NewLogger(t)

	reportCertExpiry(entries, m, logger)
	require.NoError(t, os.WriteFile(broken, []byte("truncated"), 0o600))
	reportCertExpiry(entries, m, logger)

	assert.Equal(t, float64(notAfter.Unix()), testutil.ToFloat64(m.expiry.WithLabelValues("broken")), "last known NotAfter is kept")
	assert.Equal(t, 1.0, testutil.ToFloat64(m.readErrors.WithLabelValues("broken")))
	assert.Equal(t, float64(notAfter.Add(24*time.Hour).Unix()), testutil.ToFloat64(m.expiry.WithLabelValues("healthy")))
	assert.Zero(t, testutil.ToFloat64(m.readErrors.WithLabelValues("healthy")))
}

func TestReportCertExpiry_reReadsRotatedCert(t *testing.T) {
	t.Parallel()

	notAfter := time.Date(2027, 3, 1, 12, 0, 0, 0, time.UTC)
	renewed := notAfter.Add(90 * 24 * time.Hour)
	path := filepath.Join(t.TempDir(), "tls.crt")
	entries := []certEntry{{label: "serving", path: path}}
	m := newCertExpiryMetrics(prometheus.NewRegistry())
	logger := zaptest.NewLogger(t)

	require.NoError(t, os.WriteFile(path, pemCertWithNotAfter(t, notAfter), 0o600))
	reportCertExpiry(entries, m, logger)
	require.Equal(t, float64(notAfter.Unix()), testutil.ToFloat64(m.expiry.WithLabelValues("serving")))

	// A hot reload swaps in a renewed certificate.
	require.NoError(t, os.WriteFile(path, pemCertWithNotAfter(t, renewed), 0o600))
	reportCertExpiry(entries, m, logger)

	assert.Equal(t, float64(renewed.Unix()), testutil.ToFloat64(m.expiry.WithLabelValues("serving")))
}

func TestCertEntries(t *testing.T) {
	t.Parallel()

	got := certEntries("/certs")

	assert.Equal(t, []certEntry{
		{label: "serving", path: "/certs/tls.crt"},
		{label: "ca", path: "/certs/ca.crt"},
	}, got)
}

func TestStartCertExpiryReporter_exportsOnDefaultRegistry(t *testing.T) {
	t.Parallel()

	notAfter := time.Now().Add(20 * 24 * time.Hour).Truncate(time.Second)
	certDir := t.TempDir()
	require.NoError(t, os.WriteFile(filepath.Join(certDir, "tls.crt"), pemCertWithNotAfter(t, notAfter), 0o600))

	app := fxtest.New(
		t,
		fx.Provide(
			func() *Configuration { return &Configuration{CertDir: certDir} },
			func() *zap.Logger { return zaptest.NewLogger(t) },
		),
		fx.Invoke(StartCertExpiryReporter),
	)
	app.RequireStart()
	defer app.RequireStop()

	m := defaultCertExpiryMetrics()
	require.Eventually(t, func() bool {
		return testutil.ToFloat64(m.expiry.WithLabelValues("serving")) == float64(notAfter.Unix())
	}, 5*time.Second, 10*time.Millisecond)
}
