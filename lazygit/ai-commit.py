#!/usr/bin/env python3

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable

PROMPT = (
    "Generate a conventional commit message following the Conventional Commits "
    "spec. The first line must be 'type(scope): subject' (max 72 chars). If the "
    "changes are non-trivial, add a blank line followed by a concise body "
    "explaining what changed and why. Types: feat, fix, docs, style, refactor, "
    "perf, test, chore. Output ONLY the commit message, no markdown, no code "
    "blocks."
)

DEFAULT_PROVIDERS = ["claude", "codex"]
DEFAULT_MAX_AI_INPUT_CHARS = 850_000


class Spinner:
    def __init__(self, text: str):
        self._text = text
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._chars = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
        self._lock = threading.Lock()

    def set_text(self, text: str) -> None:
        with self._lock:
            self._text = text

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._thread.join(timeout=1.0)
        sys.stderr.write("\r\033[2K")
        sys.stderr.flush()

    def _run(self) -> None:
        while not self._stop_event.is_set():
            for char in self._chars:
                if self._stop_event.is_set():
                    return
                with self._lock:
                    text = self._text
                sys.stderr.write(f"\r\033[36m{char}\033[0m {text}")
                sys.stderr.flush()
                time.sleep(0.1)


def run_command(args, stdin_text=None):
    return subprocess.run(
        args,
        input=stdin_text,
        text=True,
        capture_output=True,
        check=False,
    )


def has_staged_changes() -> bool:
    result = run_command(["git", "diff", "--cached", "--name-only"])
    if result.returncode != 0:
        stderr = result.stderr.strip() or "Unknown git error while checking staged files."
        raise RuntimeError(stderr)
    return bool(result.stdout.strip())


def normalize_provider_list(raw: str) -> list[str]:
    providers = [item.strip().lower() for item in raw.split(",") if item.strip()]
    return providers or DEFAULT_PROVIDERS


def get_max_ai_input_chars() -> int:
    raw_value = os.environ.get("AI_COMMIT_MAX_INPUT_CHARS", str(DEFAULT_MAX_AI_INPUT_CHARS)).strip()
    try:
        parsed_value = int(raw_value)
    except ValueError:
        return DEFAULT_MAX_AI_INPUT_CHARS
    return max(10_000, parsed_value)


def get_staged_change_summary() -> str:
    sections: list[str] = []

    name_status = run_command(["git", "diff", "--staged", "--name-status"])
    if name_status.returncode == 0 and name_status.stdout.strip():
        sections.append("Files changed (name-status):\n" + name_status.stdout.strip())

    stat = run_command(["git", "diff", "--staged", "--stat"])
    if stat.returncode == 0 and stat.stdout.strip():
        sections.append("Diff stat:\n" + stat.stdout.strip())

    shortstat = run_command(["git", "diff", "--staged", "--shortstat"])
    if shortstat.returncode == 0 and shortstat.stdout.strip():
        sections.append("Short stat:\n" + shortstat.stdout.strip())

    if not sections:
        return ""

    return "\n\n".join(sections)


def prepare_diff_for_ai(diff_text: str, max_chars: int) -> tuple[str, bool]:
    if len(diff_text) <= max_chars:
        return diff_text, False

    summary = get_staged_change_summary()
    summary_block = ""
    if summary:
        summary_block = f"Staged changes summary:\n{summary}\n\n"

    notice = (
        f"[ai-commit] Full staged patch exceeded AI input budget ({len(diff_text):,} chars > {max_chars:,} chars).\n"
        "[ai-commit] Sending summary + patch excerpt to avoid provider failure.\n\n"
    )

    base_text = summary_block + notice + "Patch excerpt:\n"
    budget_for_patch = max_chars - len(base_text)

    if budget_for_patch <= 0:
        return (summary_block + notice).strip(), True

    patch_excerpt = diff_text[:budget_for_patch]
    last_newline = patch_excerpt.rfind("\n")
    if last_newline > 0:
        patch_excerpt = patch_excerpt[:last_newline]

    prepared = base_text + patch_excerpt
    if len(prepared) > max_chars:
        prepared = prepared[:max_chars]

    return prepared, True


def run_prompt_arg_provider(provider: str, diff_text: str):
    if shutil.which(provider) is None:
        return None, f"{provider} is not installed."

    result = run_command([provider, PROMPT], stdin_text=diff_text)
    message = result.stdout.strip()
    if result.returncode == 0 and message:
        return message, ""

    details = result.stderr.strip() or "no stderr output"
    return None, f"{provider} failed with exit {result.returncode}: {details}"


def generate_with_claude(diff_text: str):
    message, error = run_prompt_arg_provider("claude", diff_text)
    if message:
        print("[ai-commit] Claude generated a commit message.", file=sys.stderr)
    return message, error


def extract_codex_message(jsonl_output: str) -> str:
    last_message = ""
    for raw_line in jsonl_output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "item.completed":
            item = event.get("item") or {}
            if item.get("type") == "agent_message":
                text = (item.get("text") or "").strip()
                if text:
                    last_message = text
    return last_message


def generate_with_codex(diff_text: str):
    if shutil.which("codex") is None:
        return None, "codex is not installed."

    codex_input = f"{PROMPT}\n\nGit diff:\n{diff_text}\n"
    result = run_command(
        ["codex", "exec", "--skip-git-repo-check", "--json", "-"],
        stdin_text=codex_input,
    )

    if result.returncode != 0:
        err = result.stderr.strip() or "(no stderr)"
        return None, f"codex failed with exit {result.returncode}: {err}"

    message = extract_codex_message(result.stdout)
    if not message:
        return None, "codex returned no agent_message in JSON output."

    print("[ai-commit] Codex generated a commit message.", file=sys.stderr)
    return message, ""


def generate_with_provider_chain(diff_text: str, spinner: Spinner, providers: list[str]) -> str:
    handlers: dict[str, Callable[[str], tuple[str | None, str]]] = {
        "claude": generate_with_claude,
        "codex": generate_with_codex,
    }

    errors: list[str] = []
    total = len(providers)

    for index, provider in enumerate(providers, start=1):
        spinner.set_text(f"Trying {provider} ({index}/{total})...")
        print(f"[ai-commit] Trying provider {index}/{total}: {provider}", file=sys.stderr)

        handler = handlers.get(provider)
        if handler is None:
            message, error = None, f"{provider} is not supported."
        else:
            message, error = handler(diff_text)

        if message:
            if index > 1:
                print(f"[ai-commit] Switched to provider: {provider}", file=sys.stderr)
            return message

        errors.append(f"{provider}: {error}")
        if index < total:
            next_provider = providers[index]
            print(
                f"[ai-commit] Provider '{provider}' failed: {error} Falling over to '{next_provider}'.",
                file=sys.stderr,
            )
        else:
            print(f"[ai-commit] Provider '{provider}' failed: {error}", file=sys.stderr)

    raise RuntimeError("All providers failed:\n" + "\n".join(f"- {line}" for line in errors))


def run_git_commit_with_prefill(message: str) -> int:
    real_editor = os.environ.get("EDITOR", "vi")

    with tempfile.NamedTemporaryFile(prefix="lazygit-commit-", delete=False) as msg_file:
        msg_path = msg_file.name
        msg_file.write(message.encode("utf-8"))

    with tempfile.NamedTemporaryFile(prefix="lazygit-editor-", suffix=".sh", delete=False) as editor_file:
        editor_path = editor_file.name
        quoted_editor = sh_quote(real_editor)
        script = f"""#!/bin/bash
set -e
cat {sh_quote(msg_path)} > "$1.new"
echo >> "$1.new"
cat "$1" >> "$1.new"
mv "$1.new" "$1"
exec {quoted_editor} "$1"
"""
        editor_file.write(script.encode("utf-8"))

    os.chmod(editor_path, 0o700)

    env = os.environ.copy()
    env["GIT_EDITOR"] = editor_path

    try:
        result = subprocess.run(["git", "commit"], env=env, check=False)
        return result.returncode
    finally:
        for path in (msg_path, editor_path):
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass


def sh_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else "manual"

    if action == "manual":
        return subprocess.run(["git", "commit"], check=False).returncode

    if action != "ai":
        print(f"[ai-commit] Unsupported action: {action}. Use 'manual' or 'ai'.", file=sys.stderr)
        return 1

    providers_arg = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("AI_COMMIT_PROVIDERS", "claude,codex")
    providers = normalize_provider_list(providers_arg)
    print(f"[ai-commit] Provider order: {', '.join(providers)}", file=sys.stderr)

    try:
        if not has_staged_changes():
            print("[ai-commit] No staged files found. Stage files before using AI commit.", file=sys.stderr)
            return 1
    except RuntimeError as exc:
        print(f"[ai-commit] Failed to check staged files: {exc}", file=sys.stderr)
        return 1

    diff_result = run_command(["git", "diff", "--staged"])
    if diff_result.returncode != 0:
        print("[ai-commit] Failed to read staged diff.", file=sys.stderr)
        if diff_result.stderr.strip():
            print(diff_result.stderr.strip(), file=sys.stderr)
        return 1

    max_input_chars = get_max_ai_input_chars()
    prepared_diff, was_truncated = prepare_diff_for_ai(diff_result.stdout, max_input_chars)
    if was_truncated:
        print(
            f"[ai-commit] Staged diff was truncated to {len(prepared_diff):,} chars for AI providers.",
            file=sys.stderr,
        )

    spinner = Spinner("Preparing AI commit message...")

    def stop_spinner_and_exit(signum, _frame):
        spinner.stop()
        raise SystemExit(1)

    signal.signal(signal.SIGINT, stop_spinner_and_exit)
    signal.signal(signal.SIGTERM, stop_spinner_and_exit)

    spinner.start()
    try:
        message = generate_with_provider_chain(prepared_diff, spinner, providers)
    except Exception as exc:
        spinner.stop()
        print(f"[ai-commit] {exc}", file=sys.stderr)
        return 1

    spinner.stop()
    print("[ai-commit] Opening commit editor with generated message.", file=sys.stderr)
    return run_git_commit_with_prefill(message)


if __name__ == "__main__":
    sys.exit(main())
