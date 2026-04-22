"""
Model Performance Tester for Project Continuum.

Tests candidate Ollama models against real code files from this repo and
measures summarisation quality + speed. Run this after pulling the models
you want to evaluate.

Usage:
    cd intelligent_project_manager
    python scripts/test_models.py

    # Test a specific model only:
    python scripts/test_models.py --model qwen2.5-coder:7b

    # Test against a specific file:
    python scripts/test_models.py --file backend/app/agents/pipeline.py

Prerequisites:
    - Ollama running (http://localhost:11434)
    - At least one of the candidate models pulled (see MODEL_CANDIDATES below)
    - No backend/venv needed — uses requests directly
"""

import argparse
import json
import time
import textwrap
from pathlib import Path

try:
    import requests
except ImportError:
    print("ERROR: 'requests' not installed. Run: pip install requests")
    raise SystemExit(1)

# ── Configuration ────────────────────────────────────────────────────────────

OLLAMA_BASE = "http://localhost:11434"

# Candidate models ranked by expected performance on this hardware (4GB VRAM + 32GB RAM).
# Pull with: ollama pull <name>
MODEL_CANDIDATES = [
    {
        "name": "phi3:medium-128k",
        "label": "phi3 medium 128k (current baseline)",
        "vram_gb": 8.4,
        "context_k": 128,
        "tier": "CPU offload (slow)",
        "note": "Current default — general model, large context",
    },
    {
        "name": "phi4-mini",
        "label": "phi4-mini (recommended: fast)",
        "vram_gb": 2.5,
        "context_k": 128,
        "tier": "Full GPU",
        "note": "Best fully-GPU option as of early 2026, smarter than phi3.5",
    },
    {
        "name": "phi3.5:mini",
        "label": "phi3.5 mini",
        "vram_gb": 2.4,
        "context_k": 128,
        "tier": "Full GPU",
        "note": "Predecessor to phi4-mini, good 128K context",
    },
    {
        "name": "qwen2.5-coder:3b",
        "label": "qwen2.5-coder 3b",
        "vram_gb": 2.0,
        "context_k": 32,
        "tier": "Full GPU",
        "note": "Code-trained, fast, smaller context window",
    },
    {
        "name": "qwen2.5-coder:7b",
        "label": "qwen2.5-coder 7b (recommended: quality)",
        "vram_gb": 4.5,
        "context_k": 128,
        "tier": "Partial GPU + RAM",
        "note": "Best balance — code-trained, 128K, mostly fits in 4GB VRAM",
    },
    {
        "name": "deepseek-coder-v2:lite",
        "label": "deepseek-coder-v2 lite (MoE)",
        "vram_gb": 9.0,
        "context_k": 128,
        "tier": "CPU offload (MoE — only ~2.8B active params)",
        "note": "16B MoE but runs like a ~3B model, excellent code understanding",
    },
    {
        "name": "qwen3.5:4b",
        "label": "qwen3.5 4b (new: recommended full-GPU)",
        "vram_gb": 3.4,
        "context_k": 262,
        "tier": "Full GPU",
        "note": "NEW (Mar 2026) — 262K context, multimodal, beats qwen2.5-coder:7b on LiveCodeBench despite smaller size. Best new option for 4GB VRAM.",
    },
    {
        "name": "qwen2.5-coder:14b",
        "label": "qwen2.5-coder 14b (max quality)",
        "vram_gb": 9.0,
        "context_k": 128,
        "tier": "CPU offload (slow)",
        "note": "Best local code quality, use if speed is not critical",
    },
]

# Test files — varied sizes and types from this repo
DEFAULT_TEST_FILES = [
    "backend/app/agents/pipeline.py",          # large orchestrator (~530 lines)
    "backend/app/agents/context_generator.py", # medium, LLM-heavy (~680 lines)
    "backend/app/services/persistence.py",     # medium, DB-heavy (~420 lines)
    "backend/app/config.py",                   # small config (~60 lines)
    "frontend/src/types/index.ts",             # small types file
]

# Prompt used — mirrors what context_generator._summarize_file sends
SYSTEM_PROMPT = (
    "You are a senior software engineer analyzing source code files. "
    "Produce concise, technical summaries that help a developer "
    "quickly understand a file's purpose and context."
)

FILE_SUMMARY_PROMPT = (
    "Summarize this source file briefly (2-4 sentences max). Cover:\n"
    "1. Its primary purpose\n"
    "2. How it connects to other parts of the codebase\n"
    "3. Any pending work (TODOs, FIXMEs, incomplete features)\n\n"
    "File: {file_path}\n"
    "```\n{content}\n```\n\n"
    "Respond with ONLY the summary, no headers or labels."
)

# How many chars of each file to send (mirrors the pipeline's medium-file cap)
CONTENT_CAP = 8_000


# ── Helpers ──────────────────────────────────────────────────────────────────

def get_available_models() -> list[str]:
    """Return list of model names currently pulled in Ollama."""
    try:
        resp = requests.get(f"{OLLAMA_BASE}/api/tags", timeout=5)
        resp.raise_for_status()
        return [m["name"] for m in resp.json().get("models", [])]
    except Exception as e:
        print(f"  WARNING: Could not reach Ollama at {OLLAMA_BASE}: {e}")
        return []


def call_ollama(model: str, file_path: str, content: str) -> dict:
    """
    Call Ollama's /api/chat endpoint and return detailed timing + response metrics.

    Returns:
        {
            "summary": str,
            "tokens_prompt": int,
            "tokens_completion": int,
            "duration_ms": float,
            "tokens_per_sec": float,
            "load_duration_ms": float,         # Time to load model into VRAM
            "prompt_eval_duration_ms": float,  # Time to process prompt
            "eval_duration_ms": float,         # Time to generate completion
            "error": str | None,
        }
    """
    content_capped = content[:CONTENT_CAP]
    if len(content) > CONTENT_CAP:
        content_capped += "\n\n... [truncated for test]"

    prompt = FILE_SUMMARY_PROMPT.format(
        file_path=file_path,
        content=content_capped,
    )

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user",   "content": prompt},
        ],
        "stream": False,
        "options": {"temperature": 0.1},
    }

    t0 = time.perf_counter()
    try:
        resp = requests.post(
            f"{OLLAMA_BASE}/api/chat",
            json=payload,
            timeout=300,
        )
        resp.raise_for_status()
        duration_ms = (time.perf_counter() - t0) * 1000

        data = resp.json()
        summary = data.get("message", {}).get("content", "").strip()
        tok_prompt = data.get("prompt_eval_count", 0)
        tok_comp   = data.get("eval_count", 0)
        tps = tok_comp / (duration_ms / 1000) if duration_ms > 0 else 0

        # Extract detailed timing from Ollama response (in nanoseconds, convert to ms)
        load_duration_ns = data.get("load_duration", 0)
        prompt_eval_ns = data.get("prompt_eval_duration", 0)
        eval_duration_ns = data.get("eval_duration", 0)

        load_ms = load_duration_ns / 1_000_000 if load_duration_ns else 0
        prompt_eval_ms = prompt_eval_ns / 1_000_000 if prompt_eval_ns else 0
        eval_ms = eval_duration_ns / 1_000_000 if eval_duration_ns else 0

        return {
            "summary":                  summary,
            "tokens_prompt":            tok_prompt,
            "tokens_completion":        tok_comp,
            "duration_ms":              duration_ms,
            "tokens_per_sec":           round(tps, 1),
            "load_duration_ms":         round(load_ms, 2),
            "prompt_eval_duration_ms":  round(prompt_eval_ms, 2),
            "eval_duration_ms":         round(eval_ms, 2),
            "error":                    None,
        }

    except Exception as e:
        duration_ms = (time.perf_counter() - t0) * 1000
        return {
            "summary":                 "",
            "tokens_prompt":           0,
            "tokens_completion":       0,
            "duration_ms":             duration_ms,
            "tokens_per_sec":          0.0,
            "load_duration_ms":        0.0,
            "prompt_eval_duration_ms": 0.0,
            "eval_duration_ms":        0.0,
            "error":                   str(e),
        }


def read_file(path: str) -> str | None:
    p = Path(path)
    if not p.exists():
        return None
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None


def print_divider(char="─", width=80):
    print(char * width)


def print_result(model_label: str, file_path: str, result: dict):
    print_divider()
    print(f"  Model : {model_label}")
    print(f"  File  : {file_path}")
    if result["error"]:
        print(f"  ERROR : {result['error']}")
    else:
        # Main timing summary
        print(f"  ⏱ Total Time   : {result['duration_ms']:.0f}ms")

        # Detailed timing breakdown
        load_ms = result.get("load_duration_ms", 0)
        prompt_ms = result.get("prompt_eval_duration_ms", 0)
        eval_ms = result.get("eval_duration_ms", 0)

        if load_ms > 0 or prompt_ms > 0 or eval_ms > 0:
            print(f"    ├─ Model Load  : {load_ms:>8.2f}ms  (load to VRAM)")
            print(f"    ├─ Prompt Eval : {prompt_ms:>8.2f}ms  (process {result['tokens_prompt']} tokens)")
            print(f"    └─ Generation  : {eval_ms:>8.2f}ms  (generate {result['tokens_completion']} tokens)")

        # Token metrics
        print(f"  📊 Tokens      : {result['tokens_prompt']} prompt  +  {result['tokens_completion']} completion  =  {result['tokens_prompt'] + result['tokens_completion']} total")
        print(f"  ⚡ Speed        : {result['tokens_per_sec']} tok/s")
        print()
        print("  Summary:")
        for line in textwrap.wrap(result["summary"], width=76):
            print(f"    {line}")


def save_results(results: list[dict], output_path: str):
    Path(output_path).write_text(
        json.dumps(results, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"\n  Results saved to: {output_path}")


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Test Ollama models for Project Continuum")
    parser.add_argument("--model",  help="Test only this model name (e.g. qwen2.5-coder:7b)")
    parser.add_argument("--file",   help="Test only this file path (relative to repo root)")
    parser.add_argument("--output", default="scripts/model_test_results.json",
                        help="Path to save JSON results (default: scripts/model_test_results.json)")
    parser.add_argument("--list",   action="store_true", help="List candidate models and exit")
    args = parser.parse_args()

    if args.list:
        print("\nCandidate models:\n")
        for m in MODEL_CANDIDATES:
            print(f"  {m['name']}")
            print(f"    Label  : {m['label']}")
            print(f"    VRAM   : ~{m['vram_gb']}GB  |  Context: {m['context_k']}K  |  Tier: {m['tier']}")
            print(f"    Note   : {m['note']}")
            print()
        return

    # Detect which models are actually available
    print("\nChecking Ollama for available models...")
    available = get_available_models()
    if not available:
        print("  No models found or Ollama not reachable. Make sure Ollama is running.")
        raise SystemExit(1)

    print(f"  Found {len(available)} pulled model(s): {', '.join(available)}\n")

    # Filter candidates to only those pulled
    candidates = MODEL_CANDIDATES
    if args.model:
        candidates = [m for m in MODEL_CANDIDATES if m["name"] == args.model]
        if not candidates:
            # Allow testing any model, not just listed candidates
            candidates = [{"name": args.model, "label": args.model,
                           "vram_gb": "?", "context_k": "?", "tier": "?", "note": ""}]

    testable = [m for m in candidates if any(
        avail.startswith(m["name"].split(":")[0]) or avail == m["name"]
        for avail in available
    )]

    if not testable:
        print("  None of the candidate models are pulled yet.")
        print("  Pull one or more with:\n")
        for m in candidates:
            print(f"    ollama pull {m['name']}")
        print()
        raise SystemExit(0)

    skipped = [m for m in candidates if m not in testable]
    if skipped:
        print(f"  Skipping {len(skipped)} model(s) not yet pulled: "
              f"{', '.join(m['name'] for m in skipped)}")
        print(f"  Testing {len(testable)} available model(s).\n")

    # Resolve test files
    test_files = [args.file] if args.file else DEFAULT_TEST_FILES
    repo_root  = Path(__file__).parent.parent

    all_results = []

    for model_info in testable:
        model_name  = model_info["name"]
        model_label = model_info["label"]

        print_divider("═")
        print(f"  MODEL: {model_label}")
        print(f"  Tier : {model_info['tier']}  |  Context: {model_info['context_k']}K  |  "
              f"Note: {model_info['note']}")
        print_divider("═")

        model_results = []

        for rel_path in test_files:
            full_path = repo_root / rel_path
            content   = read_file(str(full_path))

            if content is None:
                print(f"\n  [SKIP] {rel_path} — file not found")
                continue

            char_count = len(content)
            sent_chars = min(char_count, CONTENT_CAP)
            print(f"\n  Testing: {rel_path}  ({char_count:,} chars, sending {sent_chars:,})")

            result = call_ollama(model_name, rel_path, content)
            print_result(model_label, rel_path, result)

            model_results.append({
                "model":       model_name,
                "file":        rel_path,
                "char_count":  char_count,
                "chars_sent":  sent_chars,
                **result,
            })

        # Print per-model timing summary
        if model_results:
            successful = [r for r in model_results if not r["error"]]
            if successful:
                avg_ms  = sum(r["duration_ms"] for r in successful) / len(successful)
                avg_tps = sum(r["tokens_per_sec"] for r in successful) / len(successful)
                avg_load = sum(r.get("load_duration_ms", 0) for r in successful) / len(successful)
                avg_prompt = sum(r.get("prompt_eval_duration_ms", 0) for r in successful) / len(successful)
                avg_eval = sum(r.get("eval_duration_ms", 0) for r in successful) / len(successful)

                print_divider()
                print(f"  SUMMARY for {model_name}:")
                print(f"    Files tested : {len(successful)}/{len(test_files)}")
                print(f"    Avg time/file: {avg_ms:.0f}ms")

                # Show timing breakdown if available
                if avg_load > 0 or avg_prompt > 0 or avg_eval > 0:
                    print(f"      ├─ Load     : {avg_load:>7.2f}ms")
                    print(f"      ├─ Prompt   : {avg_prompt:>7.2f}ms")
                    print(f"      └─ Eval     : {avg_eval:>7.2f}ms")

                print(f"    Avg speed    : {avg_tps:.1f} tok/s")
                est_50_files = avg_ms * 50 / 1000 / 60
                print(f"    Est. 50 files: ~{est_50_files:.1f} min  "
                      f"(with 8 concurrent = ~{est_50_files/8:.1f} min)")

        all_results.extend(model_results)
        print()

    # Cross-model comparison table
    if len(testable) > 1 and all_results:
        print_divider("═")
        print("  CROSS-MODEL COMPARISON")
        print_divider("═")

        # Determine if we have timing data for detailed table
        has_timing = any(r.get("load_duration_ms", 0) > 0 for r in all_results)

        if has_timing:
            print(f"  {'Model':<30} {'Total':>8} {'Load':>8} {'Prompt':>8} {'Eval':>8} {'Tok/s':>8} {'Est(8x)':>12}")
            print_divider()
        else:
            print(f"  {'Model':<35} {'Avg ms':>8} {'Tok/s':>7} {'Est 50f (8x)':>15}")
            print_divider()

        from collections import defaultdict
        by_model: dict = defaultdict(list)
        for r in all_results:
            if not r["error"]:
                by_model[r["model"]].append(r)

        for m in testable:
            rows = by_model.get(m["name"], [])
            if rows:
                avg_ms  = sum(r["duration_ms"] for r in rows) / len(rows)
                avg_load = sum(r.get("load_duration_ms", 0) for r in rows) / len(rows)
                avg_prompt = sum(r.get("prompt_eval_duration_ms", 0) for r in rows) / len(rows)
                avg_eval = sum(r.get("eval_duration_ms", 0) for r in rows) / len(rows)
                avg_tps = sum(r["tokens_per_sec"] for r in rows) / len(rows)
                est_min = (avg_ms * 50 / 1000 / 60) / 8

                if has_timing and (avg_load > 0 or avg_prompt > 0 or avg_eval > 0):
                    print(f"  {m['name']:<30} {avg_ms:>8.0f} {avg_load:>8.0f} {avg_prompt:>8.0f} {avg_eval:>8.0f} {avg_tps:>8.1f} {est_min:>11.1f}m")
                elif not has_timing:
                    print(f"  {m['name']:<35} {avg_ms:>8.0f} {avg_tps:>7.1f} {est_min:>14.1f}m")

        print_divider()

        # Show detailed timing breakdown per model
        if has_timing:
            print("\n  TIMING BREAKDOWN (ms) — Understanding Model Load Characteristics\n")
            for m in testable:
                rows = by_model.get(m["name"], [])
                if rows:
                    avg_load = sum(r.get("load_duration_ms", 0) for r in rows) / len(rows)
                    avg_prompt = sum(r.get("prompt_eval_duration_ms", 0) for r in rows) / len(rows)
                    avg_eval = sum(r.get("eval_duration_ms", 0) for r in rows) / len(rows)
                    avg_total = avg_load + avg_prompt + avg_eval

                    if avg_total > 0:
                        load_pct = (avg_load / avg_total * 100) if avg_total > 0 else 0
                        prompt_pct = (avg_prompt / avg_total * 100) if avg_total > 0 else 0
                        eval_pct = (avg_eval / avg_total * 100) if avg_total > 0 else 0

                        tier = m.get("tier", "")
                        print(f"  {m['name']:<30} ({tier})")
                        print(f"    Load: {avg_load:>7.0f}ms ({load_pct:>5.1f}%)  │  Prompt: {avg_prompt:>7.0f}ms ({prompt_pct:>5.1f}%)  │  Eval: {avg_eval:>7.0f}ms ({eval_pct:>5.1f}%)")
                        print()

        print_divider("═")

    # Save JSON results
    if all_results:
        save_results(all_results, args.output)

    print("\nDone. Check the summaries above to compare quality.\n"
          "Set your preferred model in backend/.env → OLLAMA_MODEL=<name>\n")


if __name__ == "__main__":
    main()
