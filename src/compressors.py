"""A single text interface; tool diagnostics are never provider usage."""

from __future__ import annotations

import ast
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
from queue import Queue
import re
import signal
import subprocess
import tempfile
import threading
import time
from typing import Protocol

from .protection import digest


class CompressorError(RuntimeError):
    pass


@dataclass(frozen=True)
class CompressionResult:
    text: str
    tool_reported: dict
    telemetry: dict = field(default_factory=dict)
    audit: dict = field(default_factory=dict)


class Compressor(Protocol):
    metadata: dict

    def compress(self, text: str) -> CompressionResult: ...


def report(headers: list[str], name: str) -> dict:
    metrics = []
    for header in headers:
        number = r"(?:\d{1,3}(?:,\d{3})+|\d+)"
        match = re.search(rf"(?<![\w.,])({number})\s*→\s*({number})(?:\s*tokens)?\s*\(([+-]?\d+(?:\.\d+)?)%\)", header)
        if match:
            for metric_name, value, unit in (
                ("input_display", int(match[1].replace(",", "")), "squeez_input_estimate"),
                ("output_display", int(match[2].replace(",", "")), "squeez_output_estimate"),
                ("change_display", float(match[3]), "percent_tool_defined"),
            ):
                metrics.append({"name": metric_name, "value": value, "unit": unit, "kind": "tool_reported"})
    return {
        "kind": "tool_reported",
        "status": "reported" if headers else "not_applicable" if name == "none" else "not_reported",
        "headers": headers,
        "metrics": metrics,
        "not_provider_usage": True,
    }


def text_measurement(text: str) -> dict:
    encoded = text.encode("utf-8")
    return {
        "sha256": digest(encoded), "characters": len(text),
        "utf8_bytes": len(encoded), "lines": len(text.splitlines()),
    }


def compression_audit(source: str, adapter_input: str, output: str, *,
                      discarded_suffix: str = "", worker_id: int | None = None,
                      overflow_policy: str = "none",
                      discarded_suffix_artifact: str | None = None) -> dict:
    return {
        "kind": "measured_adapter_text_boundaries",
        "line_count_definition": "Python_str.splitlines",
        "overflow_policy": overflow_policy,
        "overflow_applied": bool(discarded_suffix),
        "discarded_suffix_artifact": discarded_suffix_artifact,
        "worker_id": worker_id,
        "source": text_measurement(source),
        "worker_input": text_measurement(adapter_input),
        "output": text_measurement(output),
        "discarded_suffix": text_measurement(discarded_suffix),
    }


class NoOpCompressor:
    def __init__(self, specification: dict, artifacts: Path):
        self.metadata = {"name": "none", "version": "unavailable", "binary_sha256": None, "options": specification["options"]}

    def compress(self, text: str) -> CompressionResult:
        return CompressionResult(
            text=text,
            tool_reported=report([], "none"),
            telemetry={"serialization_wait_seconds": 0.0, "adapter_execution_seconds": 0.0,
                       "worker_inference_seconds": None},
            audit=compression_audit(text, text, text),
        )

    def close(self) -> None:
        return


class SqueezCompressor:
    def __init__(self, specification: dict, artifacts: Path):
        binary_value = os.environ.get(specification["binary_env"])
        if not binary_value:
            raise CompressorError(f"Set {specification['binary_env']} to the pinned squeez executable")
        self.binary = Path(binary_value).resolve(strict=True)
        if not self.binary.is_file() or not os.access(self.binary, os.X_OK):
            raise CompressorError("The squeez binary is not executable")
        if digest(self.binary.read_bytes()) != specification["sha256"]:
            raise CompressorError("The squeez binary SHA-256 differs from the ledger")
        self.options = specification["options"]
        self.artifacts = artifacts
        self.artifacts.mkdir(parents=True, exist_ok=False)
        self.calls = 0
        self.lock = threading.Lock()
        with tempfile.TemporaryDirectory(prefix="version-", dir=artifacts) as temporary:
            stdout, _stderr = self._execute([str(self.binary), "--version"], Path(temporary))
        version = stdout.decode("utf-8").strip()
        if version != f"squeez {specification['version']}":
            raise CompressorError("The squeez reported version differs from the ledger")
        self.metadata = {
            "name": "squeez", "version": specification["version"],
            "binary_sha256": specification["sha256"], "options": self.options,
        }

    def _execute(self, command: list[str], directory: Path) -> tuple[bytes, bytes]:
        home = directory / "home"
        home.mkdir()
        environment = {
            "PATH": "/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8",
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_DATA_HOME": str(home / ".local/share"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "NO_COLOR": "1", "DO_NOT_TRACK": "1",
        }
        process = subprocess.Popen(
            command, cwd=directory, env=environment, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
        )
        try:
            stdout, stderr = process.communicate(timeout=self.options.get("timeout_seconds"))
        except BaseException as error:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout, stderr = process.communicate()
            (directory / "stdout.txt").write_bytes(stdout)
            (directory / "stderr.txt").write_bytes(stderr)
            if isinstance(error, subprocess.TimeoutExpired):
                raise CompressorError("squeez timed out; the process group was stopped") from None
            raise
        (directory / "stdout.txt").write_bytes(stdout)
        (directory / "stderr.txt").write_bytes(stderr)
        if process.returncode:
            raise CompressorError(f"squeez exited with status {process.returncode}; inspect its private stderr.txt")
        return stdout, stderr

    def compress(self, text: str) -> CompressionResult:
        if digest(self.binary.read_bytes()) != self.metadata["binary_sha256"]:
            raise CompressorError("The squeez binary changed during the run")
        with self.lock:
            self.calls += 1
            call = self.calls
        directory = self.artifacts / f"span-{call:05d}"
        directory.mkdir()
        (directory / "input.txt").write_bytes(text.encode("utf-8"))
        started = time.monotonic()
        stdout, _stderr = self._execute([str(self.binary), "wrap", "cat input.txt"], directory)
        elapsed = time.monotonic() - started
        try:
            transformed = stdout.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            raise CompressorError("squeez did not return valid UTF-8") from None
        headers = [line for line in transformed.splitlines() if line.startswith("# squeez ")]
        return CompressionResult(
            text=transformed,
            tool_reported=report(headers, "squeez"),
            telemetry={"serialization_wait_seconds": 0.0, "adapter_execution_seconds": elapsed,
                       "worker_inference_seconds": None},
            audit=compression_audit(text, text, transformed),
        )

    def close(self) -> None:
        return


ROOT = Path(__file__).resolve().parents[1]


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def source_path(value: str) -> Path:
    path = Path(value)
    return path.resolve(strict=True) if path.is_absolute() else (ROOT / path).resolve(strict=True)


def environment_path(name: str, *, resolve: bool = True) -> Path:
    value = os.environ.get(name)
    if not value or not Path(value).is_absolute():
        raise CompressorError(f"Set {name} to an absolute pinned artifact path")
    path = Path(value)
    if not path.exists():
        raise CompressorError(f"Pinned artifact from {name} does not exist")
    return path.resolve(strict=True) if resolve else path.absolute()


def checked_source(value: str, expected_sha256: str) -> Path:
    path = source_path(value)
    if not path.is_file() or digest(path.read_bytes()) != expected_sha256:
        raise CompressorError(f"Pinned source differs: {value}")
    return path


def file_digest(path: Path) -> str:
    checksum = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


class HeadroomPathsCompressor:
    def __init__(self, specification: dict, artifacts: Path):
        self.module_path = environment_path(specification["module_env"])
        if not self.module_path.is_file() or digest(self.module_path.read_bytes()) != specification["module_sha256"]:
            raise CompressorError("The Headroom lossless helper differs from the ledger")
        module_specification = importlib.util.spec_from_file_location("pinned_headroom_lossless_compaction", self.module_path)
        if module_specification is None or module_specification.loader is None:
            raise CompressorError("The Headroom helper cannot be loaded")
        self.module = importlib.util.module_from_spec(module_specification)
        module_specification.loader.exec_module(self.module)
        self.options = specification["options"]
        self.artifacts = artifacts
        self.artifacts.mkdir(parents=True, exist_ok=False)
        self.calls = 0
        self.calls_lock = threading.Lock()
        probe = "/long/shared/first.log\n/long/shared/second.log\n"
        transformed = self.module.compact_lossless(probe, self.options["allowed_kind"])
        if transformed == probe or self.module.path_unheading(transformed) != probe:
            raise CompressorError("The pinned Headroom paths helper failed its exact inverse check")
        self.metadata = {
            "name": "headroom", "version": specification["version"], "binary_sha256": None,
            "module_sha256": specification["module_sha256"], "wheel_sha256": specification["wheel_sha256"],
            "options": self.options, "preflight_roundtrip_byte_exact": True,
        }

    def compress(self, text: str) -> CompressionResult:
        if digest(self.module_path.read_bytes()) != self.metadata["module_sha256"]:
            raise CompressorError("The Headroom helper changed during the run")
        with self.calls_lock:
            self.calls += 1
            call = self.calls
        directory = self.artifacts / f"span-{call:05d}"
        directory.mkdir()
        (directory / "input.txt").write_text(text, encoding="utf-8")
        started = time.monotonic()
        candidate = self.module.compact_lossless(text, self.options["allowed_kind"])
        method = self.options["allowed_kind"] if candidate != text else "identity"
        if len(candidate.encode("utf-8")) >= len(text.encode("utf-8")):
            candidate, method = text, "identity"
        if len(candidate.splitlines()) < len(text.splitlines()):
            raise CompressorError("Headroom paths reduced displayed lines")
        restored = candidate if method == "identity" else self.module.path_unheading(candidate)
        if restored.encode("utf-8") != text.encode("utf-8"):
            raise CompressorError("Headroom paths did not restore the input byte-exactly")
        elapsed = time.monotonic() - started
        (directory / "output.txt").write_text(candidate, encoding="utf-8")
        (directory / "restored.txt").write_text(restored, encoding="utf-8")
        observation = {
            "kind": "adapter_observation", "status": "recorded", "not_provider_usage": True,
            "method": method, "inverse": None if method == "identity" else self.options["inverse"],
            "roundtrip_byte_exact": True,
        }
        write_json(directory / "observation.json", observation)
        return CompressionResult(
            text=candidate,
            tool_reported=observation,
            telemetry={"serialization_wait_seconds": 0.0, "adapter_execution_seconds": elapsed,
                       "worker_inference_seconds": None},
            audit=compression_audit(text, text, candidate),
        )

    def close(self) -> None:
        return


class LLMLingua2Compressor:
    def __init__(self, specification: dict, artifacts: Path):
        self.specification = specification
        self.python = environment_path(specification["python_env"], resolve=False)
        if not self.python.is_file() or not os.access(self.python, os.X_OK):
            raise CompressorError("The LLMLingua Python is not executable")
        self.model = environment_path(specification["model_env"])
        if not self.model.is_dir():
            raise CompressorError("The LLMLingua model path is not a directory")
        self.worker_path = checked_source(specification["worker_path"], specification["worker_sha256"])
        self.requirements_path = checked_source(
            specification["requirements_path"], specification["requirements_sha256"]
        )
        self.tokenizer_cache = environment_path(specification["tokenizer_cache_env"])
        if not self.tokenizer_cache.is_dir():
            raise CompressorError("The LLMLingua tokenizer cache is not a directory")
        self.fixtures = []
        for fixture in specification["fixtures"]:
            path = source_path(fixture["path"])
            if not path.is_file() or digest(path.read_bytes()) != fixture["input_sha256"]:
                raise CompressorError(f"LLMLingua fixture differs: {fixture['name']}")
            self.fixtures.append((fixture, path))
        self.options = specification["options"]
        self.artifacts = artifacts
        self.artifacts.mkdir(parents=True, exist_ok=False)
        (self.artifacts / "preflight").mkdir()
        self.calls = 0
        self.calls_lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.closed = False
        self.worker_count = self.options["worker_processes_per_run"]
        self.worker_pool: Queue = Queue(maxsize=self.worker_count)
        self.workers = []
        self.worker_specification = {
            "python_version": specification["python_version"],
            "requirements_path": str(self.requirements_path),
            "requirements_sha256": specification["requirements_sha256"],
            "model_id": specification["model_id"], "model_revision": specification["model_revision"],
            "model_files": specification["model_files"],
            "tokenizer_cache_path": str(self.tokenizer_cache),
            "tokenizer_cache_files": specification["tokenizer_cache_files"],
            "profile": {key: self.options[key] for key in (
                "method", "rate", "target_token", "force_tokens", "force_reserve_digit", "drop_consecutive",
                "chunk_end_tokens", "device", "torch_dtype", "seed", "torch_threads",
                "torch_interop_threads", "deterministic_algorithms",
            )},
        }
        try:
            self.workers = [self._spawn_worker(identifier) for identifier in range(1, self.worker_count + 1)]
            with ThreadPoolExecutor(max_workers=self.worker_count, thread_name_prefix="llmlingua-init") as executor:
                initialized = list(executor.map(self._initialize_worker, self.workers))
            self._validate_probe_agreement(initialized)
            for worker in self.workers:
                self.worker_pool.put_nowait(worker)
            first = initialized[0]["initialized"]
            probes = [probe for record in initialized for probe in record["probes"]]
            self.metadata = {
                "name": "llmlingua2", "version": specification["version"], "binary_sha256": None,
                "worker_sha256": specification["worker_sha256"],
                "requirements_sha256": specification["requirements_sha256"],
                "model_id": specification["model_id"], "model_revision": specification["model_revision"],
                "model_files": first["model_files"], "tokenizer_cache_files": first["tokenizer_cache_files"],
                "options": self.options,
                "worker_pool": {
                    "size": self.worker_count, "parallel_inference": self.options["parallel_inference"],
                    "runtime_by_worker": [
                        {"worker_id": record["worker_id"], "runtime": record["initialized"]["runtime"],
                         "model_load_seconds": record["initialized"]["load_seconds"]}
                        for record in initialized
                    ],
                },
                "determinism_probes": probes,
            }
        except BaseException:
            self._dispose_workers()
            raise

    def _spawn_worker(self, identifier: int) -> dict:
        directory = self.artifacts / f"worker-{identifier:02d}"
        directory.mkdir()
        home = directory / "home"
        home.mkdir()
        stderr_handle = (directory / "stderr.txt").open("xb")
        environment = {
            "PATH": "/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
            "TMPDIR": str(home), "HF_HOME": str(home / "huggingface"), "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1", "TOKENIZERS_PARALLELISM": "false", "CUDA_VISIBLE_DEVICES": "",
            "TIKTOKEN_CACHE_DIR": str(self.tokenizer_cache),
            "OMP_NUM_THREADS": str(self.options["torch_threads"]),
            "MKL_NUM_THREADS": str(self.options["torch_threads"]),
        }
        try:
            process = subprocess.Popen(
                [str(self.python), "-I", "-u", str(self.worker_path)], cwd=directory, env=environment,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr_handle,
                text=True, encoding="utf-8", start_new_session=True,
            )
        except BaseException:
            stderr_handle.close()
            raise
        return {"id": identifier, "directory": directory, "process": process, "stderr": stderr_handle}

    def _send(self, worker: dict, payload: dict) -> None:
        process = worker["process"]
        if process.poll() is not None or process.stdin is None:
            raise CompressorError(f"LLMLingua worker {worker['id']} exited; inspect its stderr.txt")
        process.stdin.write(json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n")
        process.stdin.flush()

    def _receive(self, worker: dict) -> dict:
        process = worker["process"]
        if process.stdout is None:
            raise CompressorError(f"LLMLingua worker {worker['id']} stdout is unavailable")
        line = process.stdout.readline()
        if not line:
            raise CompressorError(f"LLMLingua worker {worker['id']} exited; inspect its stderr.txt")
        try:
            response = json.loads(line)
        except json.JSONDecodeError:
            raise CompressorError(f"LLMLingua worker {worker['id']} returned invalid JSON") from None
        if not isinstance(response, dict):
            raise CompressorError(f"LLMLingua worker {worker['id']} returned a non-object")
        if response.get("ok") is False:
            raise CompressorError(f"LLMLingua worker {worker['id']} failed; inspect its stderr.txt")
        return response

    def _validate_initialized(self, response: dict, expected: dict) -> None:
        required = {"operation", "ok", "runtime", "model_files", "tokenizer_cache_files", "model_id", "model_revision", "profile", "load_seconds"}
        if set(response) != required or response["profile"] != expected["profile"]:
            raise CompressorError("LLMLingua worker metadata differs from the ledger")
        if (response["model_id"], response["model_revision"]) != (expected["model_id"], expected["model_revision"]):
            raise CompressorError("LLMLingua model identity differs from the ledger")
        expected_files = [{"name": name, "bytes": record["bytes"], "sha256": record["sha256"]}
                          for name, record in self.specification["model_files"].items()]
        if response["model_files"] != expected_files:
            raise CompressorError("LLMLingua model files differ from the ledger")
        expected_cache = [{"name": name, "bytes": record["bytes"], "sha256": record["sha256"]}
                          for name, record in self.specification["tokenizer_cache_files"].items()]
        if response["tokenizer_cache_files"] != expected_cache:
            raise CompressorError("LLMLingua tokenizer cache differs from the ledger")
        runtime = response["runtime"]
        if (runtime.get("python") != self.specification["python_version"]
                or runtime.get("token_boundary_model_name") != self.specification["model_id"]):
            raise CompressorError("LLMLingua runtime differs from the ledger")
        for key in ("load_seconds",):
            if type(response[key]) not in (int, float) or not math.isfinite(response[key]) or response[key] < 0:
                raise CompressorError("LLMLingua worker returned invalid timing")

    def _exchange(self, worker: dict, identifier, text: str) -> dict:
        self._send(worker, {"operation": "compress", "id": identifier, "text": text})
        response = self._receive(worker)
        required = {"operation", "ok", "id", "text", "inference_seconds", "tool_reported"}
        if set(response) != required or response["operation"] != "compressed" or response["id"] != identifier:
            raise CompressorError("LLMLingua worker response lineage differs")
        if not isinstance(response["text"], str):
            raise CompressorError("LLMLingua worker output is not text")
        elapsed = response["inference_seconds"]
        if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0:
            raise CompressorError("LLMLingua worker returned invalid inference time")
        return response

    def _initialize_worker(self, worker: dict) -> dict:
        self._send(worker, {"operation": "initialize", "model_path": str(self.model),
                            "specification": self.worker_specification})
        initialized = self._receive(worker)
        if initialized.get("operation") != "initialized" or initialized.get("ok") is not True:
            raise CompressorError(f"LLMLingua worker {worker['id']} initialization failed")
        self._validate_initialized(initialized, self.worker_specification)
        return {"worker_id": worker["id"], "initialized": initialized,
                "probes": self._probe_fixtures(worker)}

    def _probe_fixtures(self, worker: dict) -> list[dict]:
        directory = self.artifacts / "preflight" / f"worker-{worker['id']:02d}"
        directory.mkdir()
        probes = []
        for fixture, path in self.fixtures:
            text = path.read_text(encoding="utf-8")
            started = time.monotonic()
            response = self._exchange(worker, f"fixture-{worker['id']:02d}-{fixture['name']}", text)
            wall = time.monotonic() - started
            output_sha256 = digest(response["text"].encode("utf-8"))
            target = directory / fixture["name"]
            target.mkdir()
            (target / "input.txt").write_text(text, encoding="utf-8")
            (target / "output.txt").write_text(response["text"], encoding="utf-8")
            record = {"worker_id": worker["id"], "name": fixture["name"],
                      "input_sha256": fixture["input_sha256"],
                      "output_sha256": output_sha256, "wall_seconds": wall,
                      "worker_inference_seconds": response["inference_seconds"]}
            write_json(target / "observation.json", record)
            probes.append(record)
        return probes

    def _validate_probe_agreement(self, initialized: list[dict]) -> None:
        for fixture, _path in self.fixtures:
            outputs = {
                probe["output_sha256"]
                for record in initialized for probe in record["probes"]
                if probe["name"] == fixture["name"]
            }
            if len(outputs) != 1:
                raise CompressorError(f"LLMLingua cross-worker fixture output differs: {fixture['name']}")
            if outputs != {fixture["output_sha256"]}:
                raise CompressorError(f"LLMLingua determinism fixture changed: {fixture['name']}")

    def compress(self, text: str) -> CompressionResult:
        with self.state_lock:
            if self.closed:
                raise CompressorError("LLMLingua worker pool is closed")
        with self.calls_lock:
            self.calls += 1
            call = self.calls
        directory = self.artifacts / f"span-{call:05d}"
        directory.mkdir()
        (directory / "input.txt").write_text(text, encoding="utf-8")
        worker_input, discarded_suffix = text, ""
        (directory / "worker-input.txt").write_text(worker_input, encoding="utf-8")
        discarded_suffix_artifact = None
        if discarded_suffix:
            discarded_suffix_artifact = f"span-{call:05d}/discarded-suffix.txt"
            (directory / "discarded-suffix.txt").write_text(discarded_suffix, encoding="utf-8")
        wait_started = time.monotonic()
        worker = self.worker_pool.get()
        wait_seconds = time.monotonic() - wait_started
        try:
            execution_started = time.monotonic()
            response = self._exchange(worker, call, worker_input)
            execution_seconds = time.monotonic() - execution_started
        finally:
            self.worker_pool.put(worker)
        transformed = response["text"]
        (directory / "output.txt").write_text(transformed, encoding="utf-8")
        audit = compression_audit(
            text, worker_input, transformed, discarded_suffix=discarded_suffix,
            worker_id=worker["id"], overflow_policy="none",
            discarded_suffix_artifact=discarded_suffix_artifact,
        )
        observation = {
            "serialization_wait_seconds": wait_seconds, "adapter_execution_seconds": execution_seconds,
            "worker_inference_seconds": response["inference_seconds"], **audit,
        }
        write_json(directory / "observation.json", observation)
        return CompressionResult(
            text=transformed,
            tool_reported=response["tool_reported"],
            telemetry={key: observation[key] for key in (
                "serialization_wait_seconds", "adapter_execution_seconds", "worker_inference_seconds"
            )},
            audit=audit,
        )

    def _terminate(self, worker: dict) -> None:
        process = worker["process"]
        if process.poll() is not None:
            return
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)

    def _close_pipes(self, worker: dict) -> None:
        process = worker["process"]
        if process.stdin is not None and not process.stdin.closed:
            process.stdin.close()
        if process.stdout is not None and not process.stdout.closed:
            process.stdout.close()

    def _dispose_workers(self) -> None:
        for worker in self.workers:
            self._terminate(worker)
            self._close_pipes(worker)
            if not worker["stderr"].closed:
                worker["stderr"].close()

    def _close_worker(self, worker: dict) -> None:
        process = worker["process"]
        try:
            if process.poll() is not None:
                raise CompressorError(f"LLMLingua worker {worker['id']} exited before the close handshake")
            self._send(worker, {"operation": "close"})
            response = self._receive(worker)
            if response != {"operation": "closed", "ok": True}:
                raise CompressorError(f"LLMLingua worker {worker['id']} did not close cleanly")
            process.wait()
            if process.returncode != 0:
                raise CompressorError(f"LLMLingua worker {worker['id']} exited unsuccessfully")
        except CompressorError as error:
            self._terminate(worker)
            raise CompressorError(
                f"LLMLingua worker {worker['id']} did not close cleanly; inspect its stderr.txt"
            ) from error
        finally:
            self._close_pipes(worker)
            if not worker["stderr"].closed:
                worker["stderr"].close()

    def close(self) -> None:
        with self.state_lock:
            if self.closed:
                return
            self.closed = True
        available = []
        try:
            for _ in range(self.worker_count):
                available.append(self.worker_pool.get())
            errors = []
            with ThreadPoolExecutor(max_workers=self.worker_count, thread_name_prefix="llmlingua-close") as executor:
                futures = [executor.submit(self._close_worker, worker) for worker in available]
                for future in futures:
                    try:
                        future.result()
                    except CompressorError as error:
                        errors.append(error)
            if errors:
                raise CompressorError(
                    f"{len(errors)} LLMLingua worker(s) did not close cleanly"
                ) from errors[0]
        except BaseException:
            self._dispose_workers()
            raise


CAVEMAN_MODES = ("telegraphic_log_v1",)
CAVEMAN_OPTION_KEYS = frozenset({
    "mode",
    "collapse_repeats",
    "strip_filler_words",
    "strip_repeated_timestamps",
})
AST_PRUNE_MODES = ("signatures_and_errors", "strip_comments_docstrings")
AST_PRUNE_OPTION_KEYS = frozenset({"mode", "keep_docstrings", "prune_bodies"})

_ISO_TIMESTAMP_PREFIX_RE = re.compile(
    r"^\[?\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?\]?\s*"
)
_CODE_LINE_RE = re.compile(
    r"^(?:"
    r"\s*(?:def |async def |class |import |from \S+ import |return\b|raise\b|assert\b|"
    r"elif\b|else:|try:|except\b|finally:|with |async with |for |async for |while |@|>>>|"
    r"Traceback \(most recent call last\):|File \")"
    r"|(?: {4,}|\t).*(?:[=(){}\[\]:]|->|::)"
    r")"
)
_PROTECTED_SPAN_RE = re.compile(
    r"(`[^`]+`"
    r"|\"(?:\\.|[^\"\\])*\""
    r"|(?<![A-Za-z])'(?:\\.|[^'\\])*'"
    r"|https?://\S+"
    r"|\b[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.:+-]+)+"
    r"|\b[A-Za-z0-9_.-]+=[A-Za-z0-9_.:/+-]+"
    r"|\b[A-Za-z_][A-Za-z0-9_]*(?:_[A-Za-z0-9_]+)+\b"
    r"|\b[A-Z]{2,}[A-Z0-9_-]*\d+[A-Z0-9_-]*\b"
    r"|\b\d+(?:\.\d+)*(?:[A-Za-z%]+)?\b)"
)
_FILLER_PHRASE_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])(?:"
    r"please note that|kindly note that|please be advised that|"
    r"it is worth noting that|as you can see|as mentioned earlier|"
    r"just to clarify|for your information|it looks like|it seems like|"
    r"it appears that|at this point in time|as a matter of fact|"
    r"in the meantime|going forward|just wanted to let you know that|"
    r"we are currently in the process of|is currently in the process of|"
    r"currently in the process of|we are currently|thank you for your patience|"
    r"thanks for waiting|by the way|in addition to that|"
    r"with that being said|that being said|on the other hand|needless to say"
    r")(?![A-Za-z0-9_./:-])\s*,?",
    re.IGNORECASE,
)
_FILLER_WORD_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])(?:"
    r"please|kindly|actually|basically|essentially|literally|simply|"
    r"really|very|quite|rather|just|obviously|clearly|apparently|"
    r"generally|typically|normally|usually|currently|previously|"
    r"successfully|furthermore|moreover|additionally|however|therefore|"
    r"nonetheless|meanwhile|accordingly|consequently|definitely|"
    r"certainly|probably|perhaps|maybe|hopefully|honestly|frankly|"
    r"surely|indeed|anyway|anyways|okay|the|an"
    r")(?![A-Za-z0-9_./:-])",
    re.IGNORECASE,
)
_ARTICLE_A_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])(?:a(?![A-Za-z0-9_./:-])|A(?=\s+[a-z]))"
)
_IN_ORDER_TO_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])in order to(?![A-Za-z0-9_./:-])",
    re.IGNORECASE,
)


def _validate_caveman_options(raw_options: dict | None) -> dict:
    options = raw_options if raw_options is not None else {}
    if not isinstance(options, dict):
        raise CompressorError("caveman options must be a JSON object")
    unknown = set(options) - CAVEMAN_OPTION_KEYS
    if unknown:
        raise CompressorError(f"Unsupported caveman options: {', '.join(sorted(unknown))}")
    mode = options.get("mode", "telegraphic_log_v1")
    if mode not in CAVEMAN_MODES:
        raise CompressorError(f"Unsupported caveman mode: {mode}")
    resolved = {
        "mode": mode,
        "collapse_repeats": options.get("collapse_repeats", True),
        "strip_filler_words": options.get("strip_filler_words", True),
        "strip_repeated_timestamps": options.get("strip_repeated_timestamps", True),
    }
    for key in ("collapse_repeats", "strip_filler_words", "strip_repeated_timestamps"):
        if type(resolved[key]) is not bool:
            raise CompressorError(f"caveman option {key} must be a boolean")
    return resolved


def _strip_fillers_from_prose(segment: str) -> tuple[str, int]:
    count = 0

    def _replace_with_space(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return " "

    def _replace_in_order_to(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return "to"

    updated = _FILLER_PHRASE_RE.sub(_replace_with_space, segment)
    updated = _IN_ORDER_TO_RE.sub(_replace_in_order_to, updated)
    updated = _FILLER_WORD_RE.sub(_replace_with_space, updated)
    updated = _ARTICLE_A_RE.sub(_replace_with_space, updated)
    return updated, count


def _strip_fillers_from_line(line: str) -> tuple[str, int]:
    if not line.strip() or _CODE_LINE_RE.match(line):
        return line, 0
    leading_len = len(line) - len(line.lstrip(" \t"))
    leading = line[:leading_len]
    body = line[leading_len:]
    parts = _PROTECTED_SPAN_RE.split(body)
    total_removed = 0
    rebuilt: list[str] = []
    for index, part in enumerate(parts):
        if index % 2 == 1:
            rebuilt.append(part)
        else:
            cleaned, removed = _strip_fillers_from_prose(part)
            total_removed += removed
            rebuilt.append(cleaned)
    joined = "".join(rebuilt)
    if total_removed > 0:
        joined = re.sub(r"[ \t]{2,}", " ", joined)
        joined = re.sub(r"\s+([,.;:!?])", r"\1", joined)
        joined = re.sub(r":\s*,+\s*", ": ", joined)
        joined = re.sub(r"^[,;]\s*", "", joined.lstrip(" \t"))
    return leading + joined, total_removed


class CavemanProtocolCompressor:
    """Deterministic telegraphic/caveman-style pure-Python stdlib compressor."""

    def __init__(self, specification: dict | None = None, artifacts: Path | None = None):
        spec = specification or {}
        self.options = _validate_caveman_options(spec.get("options"))
        version = spec.get("version", "stdlib-1.0.0")
        self.metadata = {
            "name": "caveman",
            "version": version,
            "binary_sha256": None,
            "options": dict(self.options),
        }

    def compress(self, text: str) -> CompressionResult:
        started = time.monotonic()
        rules_applied: list[str] = []
        stripped_timestamp_count = 0
        stripped_filler_count = 0
        collapsed_lines = 0

        if not text:
            transformed = ""
        else:
            trailing_newline = text.endswith("\n")
            lines = text.splitlines()

            if self.options["strip_repeated_timestamps"]:
                timestamp_hits = [
                    bool(_ISO_TIMESTAMP_PREFIX_RE.match(line)) for line in lines
                ]
                if sum(timestamp_hits) >= 2:
                    new_lines: list[str] = []
                    for line, has_ts in zip(lines, timestamp_hits, strict=True):
                        if has_ts:
                            new_lines.append(_ISO_TIMESTAMP_PREFIX_RE.sub("", line, count=1))
                            stripped_timestamp_count += 1
                        else:
                            new_lines.append(line)
                    lines = new_lines
                    rules_applied.append("strip_repeated_timestamps")

            if self.options["strip_filler_words"]:
                updated_lines: list[str] = []
                for line in lines:
                    was_nonempty = bool(line.strip())
                    cleaned, removed = _strip_fillers_from_line(line)
                    stripped_filler_count += removed
                    if was_nonempty and not cleaned.strip():
                        continue
                    updated_lines.append(cleaned)
                if stripped_filler_count > 0:
                    rules_applied.append("strip_filler_words")
                lines = updated_lines

            normalized: list[str] = []
            ws_changed = False
            prev_blank = False
            for line in lines:
                stripped_right = line.rstrip(" \t")
                if not stripped_right:
                    if not prev_blank:
                        normalized.append("")
                        prev_blank = True
                    else:
                        ws_changed = True
                    if stripped_right != line:
                        ws_changed = True
                    continue
                prev_blank = False
                if _CODE_LINE_RE.match(stripped_right):
                    candidate_line = stripped_right
                else:
                    leading_len = len(stripped_right) - len(stripped_right.lstrip(" \t"))
                    leading = stripped_right[:leading_len]
                    body = stripped_right[leading_len:]
                    parts = _PROTECTED_SPAN_RE.split(body)
                    for index in range(0, len(parts), 2):
                        parts[index] = re.sub(r"[ \t]{2,}", " ", parts[index])
                    candidate_line = leading + "".join(parts).strip(" \t")
                if candidate_line != line:
                    ws_changed = True
                normalized.append(candidate_line)
            if ws_changed:
                rules_applied.append("normalize_whitespace")
            lines = normalized

            if self.options["collapse_repeats"]:
                collapsed: list[str] = []
                index = 0
                total = len(lines)
                while index < total:
                    current = lines[index]
                    if not current.strip():
                        collapsed.append(current)
                        index += 1
                        continue
                    run_end = index + 1
                    while run_end < total and lines[run_end] == current:
                        run_end += 1
                    run_length = run_end - index
                    if run_length >= 2:
                        collapsed.append(f"{current} (x{run_length})")
                        collapsed_lines += run_length - 1
                    else:
                        collapsed.append(current)
                    index = run_end
                if collapsed_lines > 0:
                    rules_applied.append("collapse_repeats")
                lines = collapsed

            transformed = "\n".join(lines)
            if trailing_newline and transformed:
                transformed += "\n"

        elapsed = time.monotonic() - started
        observation = {
            "kind": "adapter_observation",
            "status": "recorded",
            "not_provider_usage": True,
            "mode": self.options["mode"],
            "rules_applied": rules_applied,
            "collapsed_lines": collapsed_lines,
            "stripped_filler_count": stripped_filler_count,
            "stripped_timestamp_count": stripped_timestamp_count,
        }
        return CompressionResult(
            text=transformed,
            tool_reported=observation,
            telemetry={
                "serialization_wait_seconds": 0.0,
                "adapter_execution_seconds": elapsed,
                "worker_inference_seconds": None,
            },
            audit=compression_audit(text, text, transformed),
        )

    def close(self) -> None:
        return


def _validate_ast_prune_options(raw_options: dict | None) -> dict:
    options = raw_options if raw_options is not None else {}
    if not isinstance(options, dict):
        raise CompressorError("ast_prune options must be a JSON object")
    unknown = set(options) - AST_PRUNE_OPTION_KEYS
    if unknown:
        raise CompressorError(f"Unsupported ast_prune options: {', '.join(sorted(unknown))}")
    mode = options.get("mode", "signatures_and_errors")
    if mode not in AST_PRUNE_MODES:
        raise CompressorError(f"Unsupported ast_prune mode: {mode}")
    keep_docstrings = options.get("keep_docstrings", False)
    prune_bodies = options.get("prune_bodies", mode == "signatures_and_errors")
    if type(keep_docstrings) is not bool:
        raise CompressorError("ast_prune option keep_docstrings must be a boolean")
    if type(prune_bodies) is not bool:
        raise CompressorError("ast_prune option prune_bodies must be a boolean")
    return {
        "mode": mode,
        "keep_docstrings": keep_docstrings,
        "prune_bodies": prune_bodies,
    }


def _is_docstring_stmt(stmt: ast.stmt) -> bool:
    return (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, str)
    )


def _is_ellipsis_stmt(stmt: ast.stmt) -> bool:
    return (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and stmt.value.value is Ellipsis
    )


def _collect_error_stmts(stmts: list[ast.stmt]) -> list[ast.stmt]:
    collected: list[ast.stmt] = []
    for stmt in stmts:
        if isinstance(stmt, (ast.Raise, ast.Assert)):
            collected.append(stmt)
        elif isinstance(stmt, (ast.If, ast.For, ast.AsyncFor, ast.While)):
            collected.extend(_collect_error_stmts(stmt.body))
            collected.extend(_collect_error_stmts(stmt.orelse))
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            collected.extend(_collect_error_stmts(stmt.body))
        elif isinstance(stmt, ast.Try):
            collected.extend(_collect_error_stmts(stmt.body))
            for handler in stmt.handlers:
                collected.extend(_collect_error_stmts(handler.body))
            collected.extend(_collect_error_stmts(stmt.orelse))
            collected.extend(_collect_error_stmts(stmt.finalbody))
        elif hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar):
            collected.extend(_collect_error_stmts(stmt.body))
            for handler in stmt.handlers:
                collected.extend(_collect_error_stmts(handler.body))
            collected.extend(_collect_error_stmts(stmt.orelse))
            collected.extend(_collect_error_stmts(stmt.finalbody))
        elif hasattr(ast, "Match") and isinstance(stmt, ast.Match):
            for case in stmt.cases:
                collected.extend(_collect_error_stmts(case.body))
    return collected


class _AstPruner:
    def __init__(self, *, keep_docstrings: bool, prune_bodies: bool):
        self.keep_docstrings = keep_docstrings
        self.prune_bodies = prune_bodies
        self.docstrings_stripped = 0
        self.functions_pruned = 0

    def prune_module(self, module: ast.Module) -> ast.Module:
        body = list(module.body)
        if not self.keep_docstrings and body and _is_docstring_stmt(body[0]):
            body = body[1:]
            self.docstrings_stripped += 1
        module.body = self._transform_stmt_list(body)
        return module

    def _transform_stmt_list(self, stmts: list[ast.stmt]) -> list[ast.stmt]:
        transformed: list[ast.stmt] = []
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                transformed.append(self._prune_function(stmt))
            elif isinstance(stmt, ast.ClassDef):
                transformed.append(self._prune_class(stmt))
            else:
                self._transform_nested_blocks(stmt)
                transformed.append(stmt)
        return transformed

    def _transform_nested_blocks(self, stmt: ast.stmt) -> None:
        if isinstance(stmt, (ast.If, ast.For, ast.AsyncFor, ast.While)):
            stmt.body = self._transform_stmt_list(stmt.body)
            stmt.orelse = self._transform_stmt_list(stmt.orelse)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            stmt.body = self._transform_stmt_list(stmt.body)
        elif isinstance(stmt, ast.Try):
            stmt.body = self._transform_stmt_list(stmt.body)
            for handler in stmt.handlers:
                handler.body = self._transform_stmt_list(handler.body)
            stmt.orelse = self._transform_stmt_list(stmt.orelse)
            stmt.finalbody = self._transform_stmt_list(stmt.finalbody)
        elif hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar):
            stmt.body = self._transform_stmt_list(stmt.body)
            for handler in stmt.handlers:
                handler.body = self._transform_stmt_list(handler.body)
            stmt.orelse = self._transform_stmt_list(stmt.orelse)
            stmt.finalbody = self._transform_stmt_list(stmt.finalbody)
        elif hasattr(ast, "Match") and isinstance(stmt, ast.Match):
            for case in stmt.cases:
                case.body = self._transform_stmt_list(case.body)

    def _prune_class(self, node: ast.ClassDef) -> ast.ClassDef:
        body = list(node.body)
        if not self.keep_docstrings and body and _is_docstring_stmt(body[0]):
            body = body[1:]
            self.docstrings_stripped += 1
        node.body = self._transform_stmt_list(body)
        if not node.body:
            node.body = [ast.Expr(value=ast.Constant(value=...))]
        return node

    def _prune_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef):
        body = list(node.body)
        kept: list[ast.stmt] = []
        if body and _is_docstring_stmt(body[0]):
            if self.keep_docstrings:
                kept.append(body[0])
            else:
                self.docstrings_stripped += 1
            body = body[1:]

        if not self.prune_bodies:
            kept.extend(self._transform_stmt_list(body))
            if not kept:
                kept = [ast.Expr(value=ast.Constant(value=...))]
            node.body = kept
            return node

        pruned_any = False
        placeholders: list[ast.stmt] = []
        for stmt in body:
            if isinstance(stmt, (ast.Import, ast.ImportFrom, ast.Raise, ast.Assert)):
                kept.append(stmt)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                kept.append(self._prune_function(stmt))
            elif isinstance(stmt, ast.ClassDef):
                kept.append(self._prune_class(stmt))
            elif _is_ellipsis_stmt(stmt) or isinstance(stmt, ast.Pass):
                placeholders.append(stmt)
            else:
                pruned_any = True
                kept.extend(_collect_error_stmts([stmt]))

        if pruned_any:
            kept.append(ast.Expr(value=ast.Constant(value=...)))
            self.functions_pruned += 1
        elif placeholders:
            kept.extend(placeholders)

        if not kept:
            kept = [ast.Expr(value=ast.Constant(value=...))]
        node.body = kept
        return node


def _non_python_structural_fallback(text: str) -> tuple[str, int]:
    if not text:
        return "", 0
    trailing_newline = text.endswith("\n")
    lines = text.splitlines()
    kept: list[str] = []
    removed = 0
    for line in lines:
        is_blank = not line.strip()
        is_comment = line.lstrip().startswith("#")
        if kept:
            prev = kept[-1]
            if is_blank and not prev.strip():
                removed += 1
                continue
            if is_comment and prev == line:
                removed += 1
                continue
        kept.append(line)
    output = "\n".join(kept)
    if trailing_newline and output:
        output += "\n"
    return output, removed


class AstPruningCompressor:
    """Deterministic Python stdlib AST compressor with honest non-Python fallback."""

    def __init__(self, specification: dict | None = None, artifacts: Path | None = None):
        spec = specification or {}
        self.options = _validate_ast_prune_options(spec.get("options"))
        version = spec.get("version", "stdlib-1.0.0")
        self.metadata = {
            "name": "ast_prune",
            "version": version,
            "binary_sha256": None,
            "options": dict(self.options),
        }

    def compress(self, text: str) -> CompressionResult:
        started = time.monotonic()
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, TypeError):
            transformed, removed_lines = _non_python_structural_fallback(text)
            elapsed = time.monotonic() - started
            observation = {
                "kind": "adapter_observation",
                "status": "recorded",
                "not_provider_usage": True,
                "mode": self.options["mode"],
                "parse_status": "non_python_fallback",
                "fallback_strategy": "dedupe_consecutive_blank_and_hash_comment_lines",
                "fallback_removed_lines": removed_lines,
                "docstrings_stripped": 0,
                "functions_pruned": 0,
                "preserved_imports": 0,
                "preserved_raises": 0,
                "preserved_asserts": 0,
            }
            return CompressionResult(
                text=transformed,
                tool_reported=observation,
                telemetry={
                    "serialization_wait_seconds": 0.0,
                    "adapter_execution_seconds": elapsed,
                    "worker_inference_seconds": None,
                },
                audit=compression_audit(text, text, transformed),
            )

        pruner = _AstPruner(
            keep_docstrings=self.options["keep_docstrings"],
            prune_bodies=self.options["prune_bodies"],
        )
        pruned_tree = pruner.prune_module(tree)
        ast.fix_missing_locations(pruned_tree)
        transformed = ast.unparse(pruned_tree)
        if text.endswith("\n") and transformed:
            transformed += "\n"

        preserved_imports = sum(
            1 for node in ast.walk(pruned_tree) if isinstance(node, (ast.Import, ast.ImportFrom))
        )
        preserved_raises = sum(
            1 for node in ast.walk(pruned_tree) if isinstance(node, ast.Raise)
        )
        preserved_asserts = sum(
            1 for node in ast.walk(pruned_tree) if isinstance(node, ast.Assert)
        )
        elapsed = time.monotonic() - started
        observation = {
            "kind": "adapter_observation",
            "status": "recorded",
            "not_provider_usage": True,
            "mode": self.options["mode"],
            "parse_status": "parsed_python_ast",
            "fallback_strategy": None,
            "fallback_removed_lines": 0,
            "docstrings_stripped": pruner.docstrings_stripped,
            "functions_pruned": pruner.functions_pruned,
            "preserved_imports": preserved_imports,
            "preserved_raises": preserved_raises,
            "preserved_asserts": preserved_asserts,
        }
        return CompressionResult(
            text=transformed,
            tool_reported=observation,
            telemetry={
                "serialization_wait_seconds": 0.0,
                "adapter_execution_seconds": elapsed,
                "worker_inference_seconds": None,
            },
            audit=compression_audit(text, text, transformed),
        )

    def close(self) -> None:
        return


def check_compressor_artifacts(configuration: dict, name: str) -> None:
    specification = configuration["tools"][name]
    if name == "none":
        return
    if name == "caveman":
        _validate_caveman_options(specification.get("options"))
        return
    if name == "ast_prune":
        _validate_ast_prune_options(specification.get("options"))
        return
    if name == "squeez":
        binary = environment_path(specification["binary_env"])
        if not binary.is_file() or digest(binary.read_bytes()) != specification["sha256"]:
            raise CompressorError("The squeez binary differs from the ledger")
        return
    if name == "headroom":
        module = environment_path(specification["module_env"])
        if not module.is_file() or digest(module.read_bytes()) != specification["module_sha256"]:
            raise CompressorError("The Headroom helper differs from the ledger")
        return
    if name == "llmlingua2":
        python = environment_path(specification["python_env"], resolve=False)
        model = environment_path(specification["model_env"])
        cache = environment_path(specification["tokenizer_cache_env"])
        if not python.is_file() or not os.access(python, os.X_OK) or not model.is_dir() or not cache.is_dir():
            raise CompressorError("LLMLingua runtime paths are invalid")
        checked_source(specification["worker_path"], specification["worker_sha256"])
        checked_source(specification["requirements_path"], specification["requirements_sha256"])
        for fixture in specification["fixtures"]:
            checked_source(fixture["path"], fixture["input_sha256"])
        for filename, record in specification["model_files"].items():
            path = model / filename
            if not path.is_file():
                raise CompressorError(f"LLMLingua model file is missing: {filename}")
            if path.stat().st_size != record["bytes"] or file_digest(path) != record["sha256"]:
                raise CompressorError(f"LLMLingua model file differs: {filename}")
        for filename, record in specification["tokenizer_cache_files"].items():
            path = cache / filename
            if not path.is_file():
                raise CompressorError(f"LLMLingua tokenizer cache file is missing: {filename}")
            if path.stat().st_size != record["bytes"] or file_digest(path) != record["sha256"]:
                raise CompressorError(f"LLMLingua tokenizer cache file differs: {filename}")
        return
    raise ValueError(f"Unsupported compressor: {name}")


def make_compressor(configuration: dict, artifacts: Path) -> Compressor:
    factories = {
        "none": NoOpCompressor,
        "squeez": SqueezCompressor,
        "headroom": HeadroomPathsCompressor,
        "llmlingua2": LLMLingua2Compressor,
        "caveman": CavemanProtocolCompressor,
        "ast_prune": AstPruningCompressor,
    }
    name = configuration["name"]
    if name not in factories:
        raise ValueError(f"Unsupported compressor: {name}; implemented: {', '.join(factories)}")
    return factories[name](configuration["tools"][name], artifacts)
