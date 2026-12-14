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

//go:build !no_sqlite

package hub

import (
	"context"
	"testing"

	"github.com/GoogleCloudPlatform/scion/pkg/store"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

// TestDispatch_ProjectHookResentOnStartAndRestart: the project pre-start hook
// captured at create (AppliedConfig) is re-sent on start and restart, so the
// broker re-stages 30-project-custom instead of clearing it (fork
// jpcosec/scion, 2026-12-14: the hook stopped running after `scion resume`).
func TestDispatch_ProjectHookResentOnStartAndRestart(t *testing.T) {
	const script = "#!/bin/sh\necho project-hook\n"
	f := newEmptyPerAgentFixture(t, "project-hook", true)
	if f.agent.AppliedConfig == nil {
		f.agent.AppliedConfig = &store.AgentAppliedConfig{}
	}
	f.agent.AppliedConfig.ProjectPreStartHookScript = script

	require.NoError(t, f.dispatcher.DispatchAgentStart(context.Background(), f.agent, "", true))
	assert.Equal(t, script, f.client.lastStartExtras.ProjectPreStartHookScript)
	require.NoError(t, f.dispatcher.DispatchAgentRestart(context.Background(), f.agent))
	assert.Equal(t, script, f.client.lastRestartExtras.ProjectPreStartHookScript)

	payload := map[string]interface{}{}
	applyStartExtras(payload, StartExtras{ProjectPreStartHookScript: script})
	assert.Equal(t, script, payload["projectPreStartHookScript"], "wire key projectPreStartHookScript")
	payload = map[string]interface{}{}
	applyStartExtras(payload, StartExtras{})
	_, sent := payload["projectPreStartHookScript"]
	assert.False(t, sent, "no hook, no key")

	assert.Equal(t, "", appliedProjectPreStartHook(nil))
	assert.Equal(t, "", appliedProjectPreStartHook(&store.Agent{}))
}
