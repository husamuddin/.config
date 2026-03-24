# .config

Personal configuration repository. At the moment this repo contains a `lazygit` setup with an AI-assisted commit workflow.

## Structure

- `lazygit/config.yml` - LazyGit custom commands and Git settings
- `lazygit/ai-commit.py` - staged-diff commit message generator with provider failover
- `lazygit/README.md` - detailed notes for the LazyGit integration

## LazyGit Setup

The `lazygit` config adds two commit shortcuts in the files panel:

- `C` runs `cz commit`
- `c` opens a menu with:
  - `Write manually`
  - `Generate with AI`

When AI generation is selected, LazyGit runs:

```sh
python3 "${XDG_CONFIG_HOME:-$HOME/.config}/lazygit/ai-commit.py" "{{.Form.Action}}" "claude, codex"
```

## AI Commit Helper

`lazygit/ai-commit.py`:

- checks that staged changes exist before doing anything
- reads the staged Git diff
- asks an AI provider to generate a Conventional Commits message
- falls back through providers in order until one succeeds
- opens `git commit` with the generated message prefilled so it can still be edited
- truncates oversized staged patches (with summary) to avoid AI provider max-input errors

Supported providers in the current implementation:

- `claude`
- `codex`

Provider order can be passed as the third CLI argument or through:

```sh
AI_COMMIT_PROVIDERS="claude,codex"
```

Optional size override for AI input payload:

```sh
AI_COMMIT_MAX_INPUT_CHARS="850000"
```

## Notes

- `git.overrideGpg` is enabled in `lazygit/config.yml`
- unsupported or missing providers are skipped with an error message
- the more detailed component-level documentation lives in `lazygit/README.md`
