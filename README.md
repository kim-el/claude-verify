claude-verify
=============

Verification engineering harness for Claude Code. One command to find bugs before they reach production.

```
/verify              # 5-phase offline pipeline (3-4 min)
/verify --e2e        # + boundary detection & mock-based integration testing
```

## How it works

```
Phase 0: Language detection → Python, Rust, TypeScript, Go
Phase 1: Property-based tests → edge cases, invariants, round-trips
Phase 1.5: Interaction matrix → A→B, B→C pipelines, shared state
Phase 2: Fix-retry loop → run tests, fix failures, retry (max 3)
Phase 3: Adversarial review → second LLM tries to break the code
Phase 4: Structured report → PASS/FAIL with all fixes documented
Phase 5: E2E integration (--e2e) → detect boundaries, build mocks, run app
```

## Real numbers from the first run

| Metric | Before | After |
|--------|--------|-------|
| Bugs found | 0 | 18 |
| Bugs fixed | 0 | 8 |
| Property tests | 0 | 12 |
| Time | ~90 min (manual cycle) | 4 min |

On [`telegram_claude_bridge.py`](https://github.com/kim-el/aria-telegram-bridge): caught a byte-offset bug, poll-loop chunk loss, temp file leak, bare except swallowing signals, log rotation timeout, and 3 more — all offline, without deploying.

## What makes this different

| Technique | Industry Tool | In claude-verify? |
|-----------|--------------|-------------------|
| Property-based testing | Hypothesis, fast-check, proptest | Phase 1 |
| Interaction testing | Model-based testing, state machines | Phase 1.5 |
| Adversarial review | LLM code review, red teaming | Phase 3 |
| Mutation testing | Pitest, Stryker, mutmut | Not yet |
| Boundary detection | Semgrep, CodeQL, static analysis | Phase 5 |
| Fuzzing | OSS-Fuzz, AFL++, libFuzzer | Not yet |

The individual techniques are industry standard. The integration into a single zero-config pipeline is what's novel.

## Install

```bash
cp -r claude-verify ~/.claude/skills/verify
```

Or symlink:

```bash
ln -s $(pwd)/claude-verify ~/.claude/skills/verify
```

## Requires

- Claude Code
- Python 3.10+ (for boundary detector; the pipeline itself is language-agnostic)

## License

MIT
