# Model Testing Guide

Hardware target: **4GB VRAM (RTX 3050 Ti) + 32GB RAM**

---

## Step 1 — Pull models you want to test

```bash
# Recommended order (fastest to slowest to pull + run)

ollama pull phi4-mini               # ~2.5GB  — full GPU, 128K context
ollama pull qwen2.5-coder:3b   -----     # ~2.0GB  — full GPU, code-trained, 32K context
ollama pull qwen2.5-coder:7b  ------      # ~4.5GB  — partial GPU, code-trained, 128K context
ollama pull qwen3.5:4b      ----        # ~3.4GB  — FULL GPU, multimodal, 262K context (NEW)
ollama pull deepseek-coder-v2:lite  # ~9.0GB  — CPU offload, MoE (fast despite size)
ollama pull qwen2.5-coder:14b       # ~9.0GB  — CPU offload, best quality
ollama pull phi3:medium-128k        # ~8.4GB  — current baseline (already have this)
```

You don't need all of them. Start with `phi4-mini` and `qwen2.5-coder:7b`.

---

## Step 2 — Run the test script

```bash
# From repo root — no venv needed, just needs `requests`
pip install requests

# Test all pulled models against default files
python scripts/test_models.py

# Test a specific model only
python scripts/test_models.py --model qwen2.5-coder:7b

# Test against a specific file in your repo
python scripts/test_models.py --file backend/app/agents/pipeline.py

# List all candidate models with specs
python scripts/test_models.py --list
```

Results are printed to the terminal and saved to `scripts/model_test_results.json`.

---

## What the script tests

For each model × file combination it:
1. Sends the first 8,000 chars of the file (mirrors what the real pipeline sends)
2. Uses the exact same system prompt + summarisation prompt as `context_generator.py`
3. Measures wall-clock time, tokens/sec, prompt tokens, completion tokens
4. **NEW**: Captures detailed timing breakdown:
   - **Model Load**: Time to load model into VRAM
   - **Prompt Eval**: Time to process the input tokens
   - **Generation**: Time to generate the output tokens
5. Prints the generated summary so you can read and compare quality

At the end it prints a cross-model comparison table with **detailed timing breakdown**:
```
Model                      Total  Load  Prompt  Eval  Tok/s  Est(8x)
────────────────────────────────────────────────────────────────
phi4-mini                  1820    150   450    1220   18.2    0.2m
qwen3.5:4b                 2100    180   520    1400   17.1    0.2m
qwen2.5-coder:7b           3400    280   780    2340    9.8    0.4m
qwen2.5-coder:14b          9200   1200  2100    5900    3.6    1.0m
```

Then shows a **TIMING BREAKDOWN** section showing load/prompt/eval percentages for each model, so you can see which phase is the bottleneck.

`Est(8x)` = estimated minutes for 50 files with 8 concurrent workers.

---

## Candidate model specs

| Model | VRAM | Context | Tier | Best for |
|-------|------|---------|------|----------|
| `phi4-mini` | ~2.5GB | 128K | Full GPU | Speed — fits entirely in 4GB VRAM |
| `phi3.5:mini` | ~2.4GB | 128K | Full GPU | Same as above, older generation |
| `qwen2.5-coder:3b` | ~2.0GB | 32K | Full GPU | Small repo, fastest possible |
| `qwen3.5:4b` | ~3.4GB | 262K | Full GPU | **NEW (Mar 2026) — beats qwen2.5-coder:7b on LiveCodeBench** |
| `qwen2.5-coder:7b` | ~4.5GB | 128K | Partial GPU | **Best balance — recommended if qwen3.5:4b not working** |
| `deepseek-coder-v2:lite` | ~9GB | 128K | CPU offload (MoE) | High quality, reasonable speed |
| `qwen2.5-coder:14b` | ~9GB | 128K | CPU offload | Max quality, slow |
| `phi3:medium-128k` | ~8.4GB | 128K | CPU offload | Current baseline

---

## What to look for in summaries

A **good** summary for a code file:
- Names the file's primary responsibility in the first sentence
- Mentions key classes/functions by name
- Notes how it connects to other files (imports/exports)
- Flags TODOs or incomplete features if present

A **bad** summary:
- Generic ("This file contains code for the application")
- Only covers the first few functions (truncation issue)
- Hallucinates function names not in the file
- Ignores the imports/exports

---

## Switching the model

Once you've picked a winner, set it in `backend/.env`:

```env
OLLAMA_MODEL=qwen2.5-coder:7b
```

No code changes needed — the pipeline reads this at startup.

---

## Expected results on your hardware (estimates)

| Model | Time per file | 50-file run (8x parallel) |
|-------|--------------|--------------------------|
| `phi4-mini` | ~1-2s | ~2-3 min |
| `qwen3.5:4b` | ~2-3s | ~3-4 min (NEW — best for 4GB VRAM) |
| `qwen2.5-coder:7b` | ~3-5s | ~4-6 min |
| `deepseek-coder-v2:lite` | ~5-8s | ~6-10 min |
| `qwen2.5-coder:14b` | ~10-15s | ~12-18 min |
| `phi3:medium-128k` (current) | ~8-12s | ~10-15 min |

These are estimates — actual speed depends on your CPU and how much CPU offload is needed.
