"""LLM 호출 동안 시스템 리소스(GPU·CPU·RAM·전력)를 백그라운드에서 측정한다.

    with ResourceMonitor() as mon:
        ...  # LLM 호출
    print(mon.stats())

- 시스템 전체 사용량을 잰다. 로컬 모델은 Ollama 서버(별도 프로세스)가 GPU를 쓰기 때문.
- 상용 API 호출 중에는 GPU 값이 유휴 수준으로 나오며, 이것도 비교 데이터가 된다.
- GPU가 없거나 드라이버가 일부 항목(WSL의 전력 등)을 지원하지 않으면 해당 값은 None.
"""
import threading
import time

import psutil

try:
    import pynvml
    pynvml.nvmlInit()
    _GPU = pynvml.nvmlDeviceGetHandleByIndex(0)
except Exception:  # GPU/드라이버 없음
    _GPU = None


def _try(fn):
    try:
        return fn()
    except Exception:
        return None


def _sample() -> dict:
    s = {"cpu_pct": psutil.cpu_percent(), "ram_mb": psutil.virtual_memory().used / 2**20}
    if _GPU is not None:
        s["gpu_pct"] = _try(lambda: pynvml.nvmlDeviceGetUtilizationRates(_GPU).gpu)
        s["vram_mb"] = _try(lambda: pynvml.nvmlDeviceGetMemoryInfo(_GPU).used / 2**20)
        s["power_w"] = _try(lambda: pynvml.nvmlDeviceGetPowerUsage(_GPU) / 1000)
    return s


class ResourceMonitor:
    def __init__(self, interval: float = 0.2):
        self.interval = interval
        self.samples: list[dict] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        psutil.cpu_percent()  # 첫 호출은 항상 0이라 버림
        while not self._stop.wait(self.interval):
            self.samples.append(_sample())

    def __enter__(self):
        self._start = time.perf_counter()
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join()
        self.samples.append(_sample())  # 아주 짧은 호출도 최소 1개 샘플은 남긴다
        self.elapsed = time.perf_counter() - self._start

    def stats(self) -> dict:
        def col(key):
            return [s[key] for s in self.samples if s.get(key) is not None]

        def avg(key):
            v = col(key)
            return round(sum(v) / len(v), 1) if v else None

        def peak(key):
            v = col(key)
            return round(max(v), 1) if v else None

        power = avg("power_w")
        return {
            "cpu_avg_pct": avg("cpu_pct"), "ram_peak_mb": peak("ram_mb"),
            "gpu_avg_pct": avg("gpu_pct"), "vram_peak_mb": peak("vram_mb"),
            "power_avg_w": power,
            # 에너지(Wh) = 평균 전력(W) × 시간(h)
            "energy_wh": round(power * self.elapsed / 3600, 4) if power is not None else None,
        }
