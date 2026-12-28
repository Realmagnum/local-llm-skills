#!/usr/bin/env bash
set -euo pipefail

LOCAL_DEPLOYMENT_FILE="${1:-}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKILLS_SRC="$REPO_ROOT/skills"
SKILL_NAMES=("local-llm-ops" "local-llm-benchmarking" "cuda-inference-engineering")

TARGETS=()
for candidate in "$HOME/.hermes/skills" "$HOME/.codex/skills" "$HOME/.claude/skills" "$HOME/.gemini/config/skills"; do
    parent="$(dirname "$candidate")"
    if [ -d "$parent" ]; then
        TARGETS+=("$candidate")
    fi
done

if [ "${#TARGETS[@]}" -eq 0 ]; then
    echo "No target skill directories found." >&2
    exit 1
fi

for target in "${TARGETS[@]}"; do
    mkdir -p "$target"
    for name in "${SKILL_NAMES[@]}"; do
        rm -rf "$target/$name"
        cp -R "$SKILLS_SRC/$name" "$target/$name"
        echo "[sync] $name -> $target/$name"
    done
    if [ -n "$LOCAL_DEPLOYMENT_FILE" ] && [ -f "$LOCAL_DEPLOYMENT_FILE" ]; then
        cp "$LOCAL_DEPLOYMENT_FILE" "$target/local-llm-ops/references/local-deployment.md"
        echo "[overlay] local-deployment.md -> $target/local-llm-ops/references/local-deployment.md"
    fi
done
echo "Done."
