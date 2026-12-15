package buildkite

import (
	"encoding/json"
	"fmt"
	"strings"
	"time"

	"github.com/cadence-workflow/starlark-worker/plugin/progress"
	"github.com/cadence-workflow/starlark-worker/workflow"
)

const (
	// Also used by Studio to exclude these observational steps from resume.
	progressStepPrefix = "buildkite-invoke-build/"
	maxDisplayNameSize = 128 // bytes, including any duplicate suffix
)

// buildProgress is the subset of task_progress used for Buildkite cards.
// Do not report cached output or activity IDs: these are not resumable tasks.
type buildProgress struct {
	Path        string `json:"task_path"`
	Name        string `json:"task_name"`
	DisplayName string `json:"task_display_name"`
	Log         string `json:"task_log,omitempty"`
	Message     string `json:"task_message,omitempty"`
	State       string `json:"task_state"`
	StartTime   string `json:"start_time"`
	EndTime     string `json:"end_time,omitempty"`
}

func (m *Module) startBuildProgress(ctx workflow.Context, pipeline, displayName string) buildProgress {
	label := m.reserveProgressLabel(pipeline, displayName)
	id := fmt.Sprintf("%s%d", progressStepPrefix, len(m.progressLabels))
	status := buildProgress{
		Path:        id,
		Name:        id,
		DisplayName: label,
		State:       progress.TaskStateRunning,
		StartTime:   workflow.Now(ctx).UTC().Format(time.DateTime),
	}
	status.report(ctx)
	return status
}

func (m *Module) reserveProgressLabel(pipeline, displayName string) string {
	base := boundedLabel(displayName, maxDisplayNameSize)
	if base == "" {
		base = boundedLabel("Buildkite: "+pipeline, maxDisplayNameSize)
	}
	if m.progressLabels == nil {
		m.progressLabels = make(map[string]struct{})
	}
	label := base
	for n := 2; ; n++ {
		if _, used := m.progressLabels[label]; !used {
			m.progressLabels[label] = struct{}{}
			return label
		}
		suffix := fmt.Sprintf(" (%d)", n)
		label = boundedLabel(base, maxDisplayNameSize-len(suffix)) + suffix
	}
}

func boundedLabel(value string, limit int) string {
	value = strings.TrimSpace(value)
	// Avoid a partial UTF-8 suffix (or malformed input) in the persisted label.
	return strings.TrimSpace(strings.ToValidUTF8(value[:min(len(value), limit)], ""))
}

func (p buildProgress) finish(ctx workflow.Context, submitted bool, err error) {
	p.EndTime = workflow.Now(ctx).UTC().Format(time.DateTime)
	switch {
	case err == nil:
		p.State = progress.TaskStateSucceeded
	case workflow.IsCanceledError(ctx, err):
		p.State = progress.TaskStateKilled
		p.Message = "Buildkite invocation canceled"
	default:
		p.State = progress.TaskStateFailed
		p.Message = "Buildkite submission failed"
		if submitted {
			p.Message = "Buildkite build did not pass"
		}
	}
	p.report(ctx)
}

func (p buildProgress) report(ctx workflow.Context) {
	payload, _ := json.Marshal(p)             // Strings only.
	_ = progress.Report(ctx, string(payload)) // Observational; do not change the build result.
}
