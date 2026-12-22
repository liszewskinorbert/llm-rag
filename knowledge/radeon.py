"""Opt-in Radeon R9 290 profile. Importing ranking never requires an OpenCL driver."""

import logging
import os
import re
from random import Random
from statistics import median
from time import perf_counter
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock

logger = logging.getLogger(__name__)


def enabled():
    return os.getenv("RAG_GPU_PROFILE", "").strip().lower() in {"r9_290", "r9-290", "r9 290", "r9290"}


def _integer(name, default, minimum, maximum):
    try:
        value = int(os.getenv(name, default))
    except ValueError:
        return default
    return value if minimum <= value <= maximum else default


def ollama_defaults(*, embedding=False):
    """Only provide defaults. Explicit administrator overrides, including num_gpu=0, win."""
    if not enabled():
        return {}
    options = {"num_gpu": _integer("RAG_OLLAMA_GPU_LAYERS", 12, 0, 256)}
    # Ollama may use num_batch as the input token limit for non-causal encoders.
    if not embedding:
        options["num_batch"] = 128
    return options


def min_pairs():
    return _integer("RAG_OPENCL_MIN_PAIRS", 64, 1, 10000000)


# One GCN wavefront per pair. Requires only OpenCL C 1.2 and FP32.
# All work items reach every barrier, including for non-multiple-of-64 dimensions.
_KERNEL = """
__kernel void cosine_pairs(__global const float *queries, __global const float *rows,
                           __global float *scores, const int dimensions) {
    const size_t row = get_group_id(0), query = get_group_id(1);
    const int lane = get_local_id(0);
    __local float xy[64], xx[64], yy[64];
    float dot = 0.0f, sq_x = 0.0f, sq_y = 0.0f;
    for (int i = lane; i < dimensions; i += 64) {
        float x = queries[query * dimensions + i];
        float y = rows[row * dimensions + i];
        dot += x * y;
        sq_x += x * x;
        sq_y += y * y;
    }
    xy[lane] = dot;
    xx[lane] = sq_x;
    yy[lane] = sq_y;
    barrier(CLK_LOCAL_MEM_FENCE);
    for (int stride = 32; stride > 0; stride >>= 1) {
        if (lane < stride) {
            xy[lane] += xy[lane + stride];
            xx[lane] += xx[lane + stride];
            yy[lane] += yy[lane + stride];
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if (lane == 0) {
        float den = sqrt(xx[0]) * sqrt(yy[0]);
        scores[query * get_num_groups(0) + row] = den == 0.0f ? 0.0f : xy[0] / den;
    }
}
"""


class OpenCLRanker:
    """One serialized queue per process. No vectors are retained between calls."""

    # At most 8 MiB per input buffer and 1 MiB per output tile.
    BUFFER_BYTES = 8 * 1024 * 1024

    def __init__(self, device):
        import numpy as np
        import pyopencl as cl

        self.np = np
        self.cl = cl
        self.context = cl.Context(devices=[device])
        self.queue = cl.CommandQueue(self.context)
        program = cl.Program(self.context, _KERNEL).build(options=["-cl-std=CL1.2"])
        self.kernel = cl.Kernel(program, "cosine_pairs")
        self.name = " ".join(device.name.split())[:100]
        self.memory_mib = int(device.global_mem_size) // (1024 * 1024)
        # Catch broken or incompatible drivers before using any document data.
        unit = [1.0] + [0.0] * 64
        last = [0.0] * 64 + [1.0]
        zero = [0.0] * 65
        actual = self.score([unit, last], [unit, last, zero, [-x for x in unit], [1.0] + [0.0] * 63 + [1.0]])
        if not np.allclose(actual, [1.0, 1.0, 0.0, 0.0, 2**-0.5], atol=1e-5):
            raise ArithmeticError("OpenCL self-test")

    def _buffer(self, vectors):
        np, cl = self.np, self.cl
        matrix = np.asarray(vectors, dtype=np.float32, order="C")
        if matrix.ndim != 2 or not np.isfinite(matrix).all():
            raise ValueError("Invalid OpenCL input")
        return cl.Buffer(self.context, cl.mem_flags.READ_ONLY | cl.mem_flags.COPY_HOST_PTR, hostbuf=matrix)

    def score(self, queries, rows):
        """Max cosine against all queries, in the original row order."""
        np, cl = self.np, self.cl
        if not rows or not queries:
            return [0.0] * len(rows)
        dimensions = len(queries[0])
        if not 0 < dimensions <= 65536 or any(
            len(v) != dimensions for group in (queries, rows) for v in group
        ):
            raise ValueError("Invalid vector dimensions")
        block = self.BUFFER_BYTES // (dimensions * 4)
        row_count, query_count = min(block, 4096), min(block, 64)
        result = np.full(len(rows), -np.inf, dtype=np.float32)
        for start in range(0, len(rows), row_count):
            batch = rows[start : start + row_count]
            matrix = self._buffer(batch)
            best = result[start : start + len(batch)]
            for offset in range(0, len(queries), query_count):
                query_batch = queries[offset : offset + query_count]
                query_buffer = self._buffer(query_batch)
                scores = np.empty((len(query_batch), len(batch)), dtype=np.float32)
                output = cl.Buffer(self.context, cl.mem_flags.WRITE_ONLY, scores.nbytes)
                self.kernel(
                    self.queue,
                    (64 * len(batch), len(query_batch)),
                    (64, 1),
                    query_buffer,
                    matrix,
                    output,
                    np.int32(dimensions),
                )
                cl.enqueue_copy(self.queue, scores, output, is_blocking=True)
                np.maximum(best, scores.max(axis=0), out=best)
        if not np.isfinite(result).all() or np.abs(result).max() > 1.0001:
            raise ArithmeticError("Invalid OpenCL result")
        return np.clip(result, -1.0, 1.0).tolist()


def _select_device(devices, selector):
    """Match the driver's Hawaii name or an explicit substring on an AMD GPU."""
    matched = []
    for device in devices:
        vendor = device.vendor.lower()
        if device.vendor_id != 0x1002 and "advanced micro devices" not in vendor and "amd" not in vendor:
            continue
        name = " ".join(device.name.lower().split())
        if selector:
            match = selector in name
        else:
            match = re.search(r"\b(?:hawaii|gfx701)\b|\br9\s*(?:290x?|200 series)\b", name)
        if match:
            matched.append(device)
    return matched


@dataclass
class _Runtime:
    engine: OpenCLRanker | None
    reason: str = ""


_lock = Lock()


def _gpu_devices(cl):
    devices = []
    for platform in cl.get_platforms():
        try:
            devices.extend(platform.get_devices(device_type=cl.device_type.GPU))
        except cl.Error:
            continue
    return devices


def device_names():
    """For the local diagnostic command only. Do not publish other device names to the web UI."""
    try:
        import pyopencl as cl

        return [" ".join(f"{d.vendor} · {d.name}".split()) for d in _gpu_devices(cl)]
    except Exception:
        return []


@lru_cache(maxsize=1)
def _load(selector):
    try:
        import pyopencl as cl
    except Exception:
        return _Runtime(None, "Zainstaluj requirements-radeon.txt i sterownik OpenCL.")
    try:
        matched = _select_device(_gpu_devices(cl), selector)
        if not matched:
            return _Runtime(None, "Brak pasującej karty AMD. Sprawdź sterownik OpenCL i RAG_OPENCL_DEVICE.")
        if len(matched) > 1:
            return _Runtime(None, "Wykryto kilka kart. Wskaż jedną przez RAG_OPENCL_DEVICE.")
        return _Runtime(OpenCLRanker(matched[0]))
    except Exception as exc:
        if getattr(exc, "code", None) == -1001:
            return _Runtime(None, "Brak platformy OpenCL. Zainstaluj sterownik AMD z obsługą OpenCL.")
        # The details of a driver exception can include paths and build logs.
        logger.warning("OpenCL: inicjalizacja nieudana (%s). Włączono CPU.", type(exc).__name__)
        return _Runtime(None, "Nie udało się uruchomić OpenCL. Sprawdź sterownik i zrestartuj aplikację.")


def _runtime():
    if not enabled() or os.getenv("RAG_RADEON_OPENCL", "1").strip() == "0":
        return _Runtime(None, "OpenCL jest wyłączone.")
    return _load(os.getenv("RAG_OPENCL_DEVICE", "").strip().lower())


def opencl_status():
    with _lock:
        state = _runtime()
        gpu = state.engine
        if gpu is None:
            return {"active": False, "detail": state.reason}
        return {"active": True, "detail": f"{gpu.name} · {gpu.memory_mib} MiB", "min_pairs": min_pairs()}


def _gpu_scores(queries, rows):
    if not enabled() or len(queries) * len(rows) < min_pairs():
        return None
    if not queries[0] or not all(v and len(v) == len(queries[0]) for group in (queries, rows) for v in group):
        return None
    with _lock:
        state = _runtime()
        if state.engine is None:
            return None
        try:
            return state.engine.score(queries, rows)
        except ValueError:
            # Unexpected input is a property of this request, not the driver.
            return None
        except Exception as exc:
            # Discard partial results and stop retrying a failed driver on each request.
            state.engine = None
            state.reason = "Błąd obliczeń OpenCL. Sprawdź sterownik i uruchom aplikację ponownie."
            logger.warning("OpenCL: błąd (%s). Włączono CPU.", type(exc).__name__)
            return None


def _cpu_scores(queries, rows, cosine):
    if len(queries) == 1:
        return [cosine(queries[0], row) for row in rows]
    return [max(cosine(query, row) for query in queries) for row in rows]


def max_cosines(queries, rows, cosine, *, trace=None):
    """Keep the original CPU calculation for small workloads, bad inputs and driver failures."""
    if not queries or not rows:
        return [0.0] * len(rows)
    scores = _gpu_scores(queries, rows)
    if trace is not None:
        trace["similarity_backend"] = "OpenCL" if scores is not None else "CPU"
    return scores if scores is not None else _cpu_scores(queries, rows, cosine)


def benchmark(cosine):
    """Local synthetic test including host-to-device transfers. Never report CPU fallback as GPU time."""
    rng = Random(290)
    vectors = [[rng.uniform(-1, 1) for _ in range(1024)] for _ in range(257)]
    query, rows = vectors[:1], vectors[1:]
    with _lock:
        state = _runtime()
        if state.engine is None:
            raise RuntimeError(state.reason)
        cpu, gpu = [], []
        error = 0.0
        for _ in range(3):
            start = perf_counter()
            expected = _cpu_scores(query, rows, cosine)
            cpu.append((perf_counter() - start) * 1000)
            start = perf_counter()
            actual = state.engine.score(query, rows)
            gpu.append((perf_counter() - start) * 1000)
            error = max(error, max(abs(a - b) for a, b in zip(expected, actual, strict=True)))
    if error > 1e-5:
        raise ArithmeticError("OpenCL accuracy")
    return median(cpu), median(gpu), error
