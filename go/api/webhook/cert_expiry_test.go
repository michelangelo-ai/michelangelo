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

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"github.com/uber-go/tally"
	"go.uber.org/fx"
	"go.uber.org/fx/fxtest"
	"go.uber.org/zap"
	"go.uber.org/zap/zaptest"
)

const testGaugeKey = "k8s_cert_days_until_expiry+cert_name=webhook_tls,cert_type=server"

// recordingGauge records every Update call. tally's test scope registers a gauge at 0
// on creation, so it cannot distinguish "never updated" from "updated to 0".
type recordingGauge struct{ updates []float64 }

func (g *recordingGauge) Update(v float64) { g.updates = append(g.updates, v) }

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

func TestCertDaysUntilExpiry(t *testing.T) {
	t.Parallel()

	now := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)

	tests := []struct {
		name string
		path func(t *testing.T) string
		want float64
	}{
		{
			name: "30 days left",
			path: func(t *testing.T) string {
				p := filepath.Join(t.TempDir(), "tls.crt")
				require.NoError(t, os.WriteFile(p, pemCertWithNotAfter(t, now.Add(30*24*time.Hour)), 0o600))
				return p
			},
			want: 30,
		},
		{
			name: "36 hours left",
			path: func(t *testing.T) string {
				p := filepath.Join(t.TempDir(), "tls.crt")
				require.NoError(t, os.WriteFile(p, pemCertWithNotAfter(t, now.Add(36*time.Hour)), 0o600))
				return p
			},
			want: 1.5,
		},
		{
			name: "expired one day ago is negative",
			path: func(t *testing.T) string {
				p := filepath.Join(t.TempDir(), "tls.crt")
				require.NoError(t, os.WriteFile(p, pemCertWithNotAfter(t, now.Add(-24*time.Hour)), 0o600))
				return p
			},
			want: -1,
		},
		{
			name: "leaf is the first cert in a chain",
			path: func(t *testing.T) string {
				p := filepath.Join(t.TempDir(), "tls.crt")
				chain := append(pemCertWithNotAfter(t, now.Add(10*24*time.Hour)), pemCertWithNotAfter(t, now.Add(400*24*time.Hour))...)
				require.NoError(t, os.WriteFile(p, chain, 0o600))
				return p
			},
			want: 10,
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got, err := certDaysUntilExpiry(tt.path(t), now)
			require.NoError(t, err)
			assert.InDelta(t, tt.want, got, 1e-9)
		})
	}
}

func TestEmitCertExpiry(t *testing.T) {
	t.Parallel()

	now := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)

	tests := []struct {
		name string
		path func(t *testing.T) string
		want []float64
	}{
		{
			name: "valid cert emits days until expiry",
			path: func(t *testing.T) string {
				p := filepath.Join(t.TempDir(), "tls.crt")
				require.NoError(t, os.WriteFile(p, pemCertWithNotAfter(t, now.Add(14*24*time.Hour)), 0o600))
				return p
			},
			want: []float64{14},
		},
		{
			name: "missing file emits nothing",
			path: func(t *testing.T) string {
				return filepath.Join(t.TempDir(), "tls.crt")
			},
		},
		{
			name: "non-PEM file emits nothing",
			path: func(t *testing.T) string {
				p := filepath.Join(t.TempDir(), "tls.crt")
				require.NoError(t, os.WriteFile(p, []byte("not a certificate"), 0o600))
				return p
			},
		},
		{
			name: "PEM block with corrupt DER emits nothing",
			path: func(t *testing.T) string {
				p := filepath.Join(t.TempDir(), "tls.crt")
				bad := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: []byte("garbage")})
				require.NoError(t, os.WriteFile(p, bad, 0o600))
				return p
			},
		},
		{
			name: "empty file emits nothing",
			path: func(t *testing.T) string {
				p := filepath.Join(t.TempDir(), "tls.crt")
				require.NoError(t, os.WriteFile(p, nil, 0o600))
				return p
			},
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			gauge := &recordingGauge{}

			assert.NotPanics(t, func() {
				emitCertExpiry(tt.path(t), gauge, zaptest.NewLogger(t), now)
			})
			assert.Equal(t, tt.want, gauge.updates)
		})
	}
}

func TestEmitCertExpiry_ReReadsFileOnEachCall(t *testing.T) {
	t.Parallel()

	now := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	path := filepath.Join(t.TempDir(), "tls.crt")
	gauge := &recordingGauge{}
	logger := zaptest.NewLogger(t)

	require.NoError(t, os.WriteFile(path, pemCertWithNotAfter(t, now.Add(5*24*time.Hour)), 0o600))
	emitCertExpiry(path, gauge, logger, now)

	// Simulate a hot reload that swaps in a renewed certificate.
	require.NoError(t, os.WriteFile(path, pemCertWithNotAfter(t, now.Add(730*24*time.Hour)), 0o600))
	emitCertExpiry(path, gauge, logger, now)

	assert.Equal(t, []float64{5, 730}, gauge.updates)
}

func TestStartCertExpiryReporter_EmitsTaggedGauge(t *testing.T) {
	t.Parallel()

	certDir := t.TempDir()
	require.NoError(t, os.WriteFile(filepath.Join(certDir, "tls.crt"), pemCertWithNotAfter(t, time.Now().Add(20*24*time.Hour+time.Hour)), 0o600))
	scope := tally.NewTestScope("", nil)

	app := fxtest.New(
		t,
		fx.Provide(
			func() *Configuration { return &Configuration{CertDir: certDir} },
			func() *zap.Logger { return zaptest.NewLogger(t) },
			func() tally.Scope { return scope },
		),
		fx.Invoke(StartCertExpiryReporter),
	)
	app.RequireStart()
	defer app.RequireStop()

	require.Eventually(t, func() bool {
		g, ok := scope.Snapshot().Gauges()[testGaugeKey]
		return ok && g.Value() > 20
	}, 5*time.Second, 10*time.Millisecond)
	assert.Equal(t,
		map[string]string{"cert_type": "server", "cert_name": "webhook_tls"},
		scope.Snapshot().Gauges()[testGaugeKey].Tags(),
	)
}

func TestStartCertExpiryReporter_WithoutScopeStarts(t *testing.T) {
	t.Parallel()

	app := fxtest.New(
		t,
		fx.Provide(
			func() *Configuration { return &Configuration{CertDir: t.TempDir()} },
			func() *zap.Logger { return zaptest.NewLogger(t) },
		),
		fx.Invoke(StartCertExpiryReporter),
	)
	app.RequireStart()
	app.RequireStop()
}
