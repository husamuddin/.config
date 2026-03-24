# LazyGit AI Commit Helper

This setup adds a commit menu in LazyGit:
- **Write manually** → regular `git commit`
- **Generate with AI** → runs `ai-commit.py`

## Files
- `config.yml` — LazyGit keybindings and custom command
- `ai-commit.py` — staged-check + AI provider failover + commit prefill

## Current command wiring
In `config.yml`, key `c` runs:

```yaml
command: 'python3 "${XDG_CONFIG_HOME:-$HOME/.config}/lazygit/ai-commit.py" "{{.Form.Action}}" "claude, codex"'
```

The third argument is the ordered provider list.

## Provider failover
`ai-commit.py` tries providers in order and falls over to the next one on failure.

Currently supported providers:
- `claude`
- `codex`

If a provider in the list is not implemented, the script prints:
- `<provider> is not supported.`

## Behavior safeguards
- Stops immediately if no files are staged.
- Logs provider order and each failover step.
- Prefills the generated message into `git commit` editor so you can edit before confirming.
- If staged diff is too large, automatically sends a summary + truncated patch excerpt to avoid provider input-size failures.

## Optional customization
You can still set providers from env if you omit the third CLI argument:

```bash
AI_COMMIT_PROVIDERS="claude,codex"
```

You can tune the AI input budget (default: `850000` chars):

```bash
AI_COMMIT_MAX_INPUT_CHARS="850000"
```
