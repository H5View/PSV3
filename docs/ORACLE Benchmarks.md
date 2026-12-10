# ORACLE Benchmarks

## Method

Nine cases come from real public records. Each case contains a dated record excerpt or structured field summary, an original source URL, and fixed answer and citation keys. The cases cover eight categories. The cross-source cases ask whether a NASA EONET entry and a GDACS report share an identity, and whether two financial releases establish a causal relationship. Questions about absent information require an explicit null.

Run the benchmark with the local Ollama service and the three available tags.

~~~powershell
.\.venv\Scripts\python.exe -m phantom benchmark --output .scratch\oracle-results.json
~~~

The runner uses temperature 0, a 4,096-token context, a 1,024-token response budget and case-specific JSON schemas. GPT-OSS uses low thinking. Ollama turns thinking off for the other candidates. Add `--models` to select local tags or `--repeats` for repeated trials. The [case set and gold answers](../phantom/engine/benchmark_cases.json) are included in the repository.

Facts are scored across 24 questions per model, counting failed requests against the end-to-end score. An unsupported claim is a non-null answer that is incorrect or uses a citation set different from the gold evidence. A cross-source answer counts only when the conclusion and citations are both correct.

## 2026-12-10 workstation results

Windows, Ollama 0.40.19, NVIDIA RTX 3060 12 GB and RTX 5070 Ti 16 GB. Each tested tag was unloaded before its first case.

| Model | Valid JSON | Facts correct | Citations correct | Unsupported claims | Classification | Cross-source | Median wall | Median eval speed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Gemma `gemma4:12b` | 9/9 | 23/24 | 22/24 | 1/20 (5%) | 7/9 | 3/3 | 1.005 s | 125.58 tokens/s |
| GPT-OSS `gpt-oss:20b` | 8/9 | 20/24 | 18/24 | 3/18 (17%) | 6/9 | 3/3 | 1.606 s | 74.42 tokens/s |
| Qwen `qwen3.5:9b` | 9/9 | 21/24 | 22/24 | 3/20 (15%) | 5/9 | 3/3 | 1.023 s | 83.46 tokens/s |

| Model | First request | Peak device VRAM increase | Peak system RAM increase |
| --- | ---: | ---: | ---: |
| Gemma | 19.124 s | 8,770 MiB | 4,974 MiB |
| GPT-OSS | timed out at 150.029 s | 12,875 MiB | 2,663 MiB |
| Qwen | 22.700 s | 6,470 MiB | 2,449 MiB |

The GPT-OSS transport timeout occurred on the first case. Its eight returned responses all passed JSON validation. Peak RAM and VRAM increases are system-wide differences from the start of each model run. Ollama reported resident VRAM of 1,093 MiB for Gemma, 12,362 MiB for GPT-OSS, and 5,347 MiB for Qwen. Device telemetry and Ollama's reported resident allocation measure different quantities.

The Phase I Gemma tag remains the default. The test set is too small to establish a general production winner. The runtime tag is configurable with `PS_OLLAMA_MODEL`. See [Operations](Operations.md) and the [Phase III roadmap](Roadmap.md).

## Phase III corpus expansion

Phase III adds 103 cases in [Phase III benchmark cases](../phantom/engine/benchmark_cases_phase3.json) alongside the 9 Phase II cases (112 total). The expanded runner in [benchmark.py](../phantom/engine/benchmark.py) tracks `geography_correct` alongside `cross_source_correct`, records `model_already_resident` to distinguish cold vs warm runs, and evaluates abstention on unstated dates, coordinates, and future updates.
