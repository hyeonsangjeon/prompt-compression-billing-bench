.DEFAULT_GOAL := help
.PHONY: eval test check export-telemetry tokenizer clean help

UV_RUN ?= uv run --locked
TOKENIZER_DIR ?= _work/tokenizer
EVAL_OUT ?= _work/eval

TOKENIZER_TABLE = $(TOKENIZER_DIR)/fb374d419588a4632f3f557e76b4b70aebbca790
FIRST_STUDY_SUMMARY = data/experiment/preliminary-comparison-summary.json

help: ## Show available targets and default configuration
	@printf 'Usage: make <target> [UV_RUN=...] [TOKENIZER_DIR=...] [EVAL_OUT=...]\n\n'
	@printf 'Defaults:\n'
	@printf '  UV_RUN        = %s\n' '$(UV_RUN)'
	@printf '  TOKENIZER_DIR = %s\n' '$(TOKENIZER_DIR)'
	@printf '  EVAL_OUT      = %s\n\n' '$(EVAL_OUT)'
	@printf 'Targets:\n'
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z0-9_-]+:.*## / {printf "  %-18s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

tokenizer: ## Prepare the hash-checked o200k_base tokenizer cache (idempotent)
	@if [ ! -f "$(TOKENIZER_TABLE)" ]; then \
		$(UV_RUN) python run.py static --prepare-tokenizer "$(TOKENIZER_DIR)"; \
	fi

eval: tokenizer ## Run and verify offline synthetic eval, telemetry export, and figure checks (zero API keys)
	TIKTOKEN_CACHE_DIR="$(TOKENIZER_DIR)" $(UV_RUN) python -m src.offline_eval run --output "$(EVAL_OUT)"
	TIKTOKEN_CACHE_DIR="$(TOKENIZER_DIR)" $(UV_RUN) python -m src.offline_eval verify "$(EVAL_OUT)"
	$(UV_RUN) python -m src.telemetry_export export \
		--input "$(EVAL_OUT)/summary.json" \
		--source-kind offline-eval \
		--otel-out "$(EVAL_OUT)/otel-traces.json" \
		--langfuse-out "$(EVAL_OUT)/langfuse-export.json"
	$(UV_RUN) python -m src.telemetry_export verify \
		--otel "$(EVAL_OUT)/otel-traces.json" \
		--langfuse "$(EVAL_OUT)/langfuse-export.json"
	$(UV_RUN) python -m src.eda --check && \
		$(UV_RUN) python -m src.outcome_cost_accounting --check && \
		$(UV_RUN) python -m src.cache_breakeven_figure --check
	@printf '\nOffline evaluation verified (zero API keys, zero provider calls, measured_billed=not_measured).\n'
	@printf '  Report:    %s/report.md\n' "$(EVAL_OUT)"
	@printf '  Summary:   %s/summary.json\n' "$(EVAL_OUT)"
	@printf '  OTLP/JSON: %s/otel-traces.json\n' "$(EVAL_OUT)"
	@printf '  Langfuse:  %s/langfuse-export.json\n' "$(EVAL_OUT)"

export-telemetry: ## Export and verify first-study public aggregate OTel and Langfuse telemetry
	$(UV_RUN) python -m src.telemetry_export export \
		--input "$(FIRST_STUDY_SUMMARY)" \
		--source-kind first-study-aggregate \
		--otel-out "$(EVAL_OUT)/otel-first-study.json" \
		--langfuse-out "$(EVAL_OUT)/langfuse-first-study.json"
	$(UV_RUN) python -m src.telemetry_export verify \
		--otel "$(EVAL_OUT)/otel-first-study.json" \
		--langfuse "$(EVAL_OUT)/langfuse-first-study.json"

test: tokenizer ## Run the full offline unittest suite with the prepared tokenizer cache
	TIKTOKEN_CACHE_DIR="$(TOKENIZER_DIR)" $(UV_RUN) python -m unittest discover -s tests -v

check: test ## Run full tests, recorded evidence checks, figure checks, and publication-grade file audit
	@for file in evidence/*.json; do \
		$(UV_RUN) python evidence.py check "$$file" || exit 1; \
	done
	$(UV_RUN) python -m src.eda --check
	$(UV_RUN) python -m src.outcome_cost_accounting --check
	$(UV_RUN) python -m src.cache_breakeven_figure --check
	$(UV_RUN) python evidence.py audit-files .

clean: ## Remove generated offline evaluation outputs in $(EVAL_OUT) only
	@if [ -z "$(EVAL_OUT)" ] || [ "$(EVAL_OUT)" = "/" ] || [ "$(EVAL_OUT)" = "." ] || [ "$(EVAL_OUT)" = ".." ]; then \
		printf 'Refusing unsafe EVAL_OUT=%s\n' "$(EVAL_OUT)" >&2; \
		exit 2; \
	fi
	rm -rf -- "$(EVAL_OUT)"
