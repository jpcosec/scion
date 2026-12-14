// Copyright 2026 Google LLC
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

package runtimebroker

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
)

const restartHookScript = "#!/bin/sh\necho project-hook\n"

// TestBuildStartContext_RestartKeepsProjectHook: a start or restart carries no
// Config, only the project pre-start hook the Hub re-sends. The launch options
// must keep it, or run.go re-stages an empty hook and deletes
// 30-project-custom (fork jpcosec/scion, 2026-12-14: the hook stopped running
// after `scion resume`).
func TestBuildStartContext_RestartKeepsProjectHook(t *testing.T) {
	for _, op := range []startOperation{opHTTPStart, opHTTPRestart} {
		t.Run(string(op), func(t *testing.T) {
			srv, _, _ := dispatchTestEnv(t, false)
			sc, err := srv.buildStartContext(context.Background(), startContextInputs{
				Name:                      "hook-agent",
				HTTPRequest:               httptest.NewRequest(http.MethodPost, "/api/v1/agents/hook-agent/start", nil),
				Operation:                 op,
				ProjectPreStartHookScript: restartHookScript,
			})
			if err != nil {
				t.Fatalf("buildStartContext: %v", err)
			}
			if sc.Opts.ProjectPreStartHookScript != restartHookScript {
				t.Fatalf("Opts.ProjectPreStartHookScript = %q, want the re-sent hook", sc.Opts.ProjectPreStartHookScript)
			}
		})
	}
}

// TestBuildStartContext_CreateConfigHookWins: on create the hook comes in
// Config and takes precedence over the separate start input.
func TestBuildStartContext_CreateConfigHookWins(t *testing.T) {
	srv, _, _ := dispatchTestEnv(t, false)
	sc, err := srv.buildStartContext(context.Background(), startContextInputs{
		Name:                      "hook-agent",
		Config:                    &CreateAgentConfig{ProjectPreStartHookScript: restartHookScript},
		HTTPRequest:               httptest.NewRequest(http.MethodPost, "/api/v1/agents", nil),
		Operation:                 opCreate,
		ProjectPreStartHookScript: "#!/bin/sh\nexit 1\n",
	})
	if err != nil {
		t.Fatalf("buildStartContext: %v", err)
	}
	if sc.Opts.ProjectPreStartHookScript != restartHookScript {
		t.Fatalf("Opts.ProjectPreStartHookScript = %q, want the Config hook", sc.Opts.ProjectPreStartHookScript)
	}
}
