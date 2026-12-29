# Third-Party Licenses & Attributions

This repository adapts selected MIT-licensed scripts and references engineering methodologies from third-party open-source projects.

## `alesha-pro/inference-optimization-playbook` (MIT License)

Used for:
- `skills/local-llm-benchmarking/scripts/fit_cost.py` (adapted with JSON output and library API)
- `skills/local-llm-benchmarking/scripts/route_sim.py` (adapted with library API)
- Methodology and experiment protocol concepts in `skills/local-llm-benchmarking/references/` and `skills/cuda-inference-engineering/references/`

Source: https://github.com/alesha-pro/inference-optimization-playbook

```text
MIT License

Copyright (c) 2026 alesha-pro

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## `sernote/kv-handbook` & `sernote/audit-prompt-caching` (MIT License)

Referenced for KV/prefix cache telemetry contract (`0` vs `unknown`), hybrid block thresholds, ITL interference methodology, and trigger-eval structure:
- https://github.com/sernote/kv-handbook
- https://github.com/sernote/audit-prompt-caching
