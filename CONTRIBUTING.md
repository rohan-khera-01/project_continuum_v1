# Contributing to Project Continuum

Thank you for your interest! Here's how to get started.

## Setup

Follow the [README](README.md) to run the project locally.

## Making Changes

1. Fork the repo and create a feature branch: `git checkout -b feat/my-feature`
2. Make your changes with clear, focused commits
3. Run backend tests: `cd backend && python -m pytest`
4. Check frontend types: `cd frontend && npx tsc --noEmit`
5. Open a Pull Request — describe what you changed and why

## Areas That Need Help

- 🧪 More test coverage (backend unit + integration tests)
- 🌐 Language support beyond Python/TypeScript (Go, Rust, Java AST parsing)
- 🔌 New LLM provider integrations (Anthropic Claude, Mistral, Cohere)
- 📊 Richer dependency graph visualizations
- 🐳 Docker Compose setup for one-command deployment

## Code Style

- Python: follow existing patterns (async/await, loguru logging, Pydantic schemas)
- TypeScript: strict mode, CSS Modules for styles
- No new dependencies without discussion

## Reporting Bugs

Open a GitHub Issue with:
- Steps to reproduce
- Expected vs actual behavior
- Backend logs (from `backend/logs/`)
- Your OS, Python/Node versions
