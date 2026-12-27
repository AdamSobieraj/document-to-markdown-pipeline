#!/usr/bin/env bash
# Settings - LM Studio
export ANTHROPIC_BASE_URL="http://192.168.50.128:1234"
export ANTHROPIC_AUTH_TOKEN="lmstudio"
export ANTHROPIC_API_KEY=""
export ANTHROPIC_MODEL="local-model"

# Context window size - set the same (or slightly less) as in LM Studio
export CLAUDE_CODE_AUTO_COMPACT_WINDOW="240000"
export CLAUDE_CODE_MAX_OUTPUT_TOKENS="32000"

# Launch Claude
exec claude "$@"