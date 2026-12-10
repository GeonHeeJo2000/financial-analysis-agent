"""LiteLLM으로 상용/로컬 LLM을 같은 방식으로 호출하고, 토큰·지연·비용·리소스를 기록한다."""
import os
import time

import litellm
import requests

from .config import ModelSpec
from .monitor import ResourceMonitor

litellm.suppress_debug_info = True

# 상용 API: "모델 1개 조회" 엔드포인트로 키 유효성 + 모델 접근 권한을 확인한다 (토큰 소모 없음)
MODEL_LOOKUP = {
    "anthropic": ("ANTHROPIC_API_KEY", "https://api.anthropic.com/v1/models/{model}",
                  lambda key: {"x-api-key": key, "anthropic-version": "2023-06-01"}),
    "openai": ("OPENAI_API_KEY", "https://api.openai.com/v1/models/{model}",
               lambda key: {"Authorization": f"Bearer {key}"}),
}
HTTP_REASONS = {
    401: "API 키가 유효하지 않음 (잘못된 키 또는 폐기된 키)",
    403: "이 키에 해당 모델 사용 권한이 없음",
    404: "모델이 없거나 이 키로 접근할 수 없음 (모델명 확인)",
    429: "요청 한도 초과",
}
# 실제 호출에서 이 오류가 나면 이후 문서도 모두 실패하므로 해당 모델 실행을 중단한다
FATAL_ERRORS = (litellm.AuthenticationError, litellm.PermissionDeniedError,
                litellm.NotFoundError, litellm.PaymentRequiredError)


def ollama_base() -> str:
    return os.getenv("OLLAMA_API_BASE") or "http://localhost:11434"


def _check_commercial(spec: ModelSpec) -> str | None:
    env_name, url, make_headers = MODEL_LOOKUP[spec.provider]
    key = os.getenv(env_name)
    if not key:
        return f".env의 {env_name}가 비어 있음"
    model = spec.name.split("/", 1)[1]
    try:
        resp = requests.get(url.format(model=model), headers=make_headers(key), timeout=10)
    except requests.RequestException as e:
        return f"API 서버 연결 실패: {type(e).__name__}"
    if resp.ok:
        return None
    return HTTP_REASONS.get(resp.status_code, f"HTTP {resp.status_code}: {resp.text[:120]}")


def _check_ollama(spec: ModelSpec) -> str | None:
    try:
        tags = requests.get(f"{ollama_base()}/api/tags", timeout=3).json()
    except requests.RequestException:
        return f"Ollama 서버({ollama_base()})에 연결할 수 없음 → `ollama serve` 실행 필요"
    model = spec.name.split("/", 1)[1]
    if model not in {m["name"] for m in tags.get("models", [])}:
        return f"모델이 없음 → `ollama pull {model}` 실행 필요"
    return None


def _check_by_calling(spec: ModelSpec, settings: dict) -> str | None:
    """짧은 실제 생성 요청. 조회 API로는 알 수 없는 문제(크레딧 부족, 사용 한도,
    파라미터 미지원 등)까지 확인한다. 로컬 모델은 이 호출이 GPU 로딩(warm-up)도 겸한다."""
    try:
        call_llm(spec, [{"role": "user", "content": "OK라고만 답하세요."}],
                 {**settings, "max_tokens": 16}, pricing={})
    except Exception as e:
        message = getattr(e, "message", str(e))
        return f"실호출 실패 [{type(e).__name__}] {message[:150]}"
    return None


def check_available(spec: ModelSpec, settings: dict | None = None) -> str | None:
    """모델을 쓸 수 있으면 None, 아니면 이유를 반환한다.

    1단계(항상, 무료): 상용 모델은 공급자의 모델 조회 API로 키 유효성·모델 접근 권한을,
                      로컬 모델은 Ollama 서버 실행 여부와 모델 다운로드 여부를 확인한다.
    2단계(settings를 주면): 짧은 실제 생성 요청을 보낸다. 상용 모델은 소량의 토큰 비용이 든다.
    """
    if spec.provider in MODEL_LOOKUP:
        reason = _check_commercial(spec)
    elif spec.provider.startswith("ollama"):
        reason = _check_ollama(spec)
    else:
        reason = None  # 그 밖의 공급자는 사전 확인 없이 2단계에 맡긴다
    if reason is None and settings is not None:
        reason = _check_by_calling(spec, settings)
    return reason


def _cost_usd(spec: ModelSpec, response, pricing: dict) -> float | None:
    """config.yaml의 pricing → LiteLLM 내장 가격표 순으로 비용을 계산한다. 모르면 None."""
    if spec.provider.startswith("ollama"):
        return 0.0  # 로컬 모델은 API 비용 없음 (전력은 energy_wh로 따로 기록)
    usage = response.usage
    if spec.name in pricing:
        p = pricing[spec.name]
        return (usage.prompt_tokens * p["input"] + usage.completion_tokens * p["output"]) / 1e6
    try:
        return litellm.completion_cost(completion_response=response)
    except Exception:
        return None  # 가격표에 없는 모델: 0으로 두면 결과가 왜곡되므로 비워둔다


def call_llm(spec: ModelSpec, messages: list[dict], settings: dict,
             pricing: dict, mock_response: str | None = None) -> tuple[str, dict]:
    """LLM 1회 호출 → (응답 텍스트, 측정값 dict)

    mock_response를 주면 실제 API를 부르지 않고 그 문자열을 응답으로 돌려준다(파이프라인 점검용).
    """
    kwargs = dict(
        model=spec.name, messages=messages,
        max_tokens=settings["max_tokens"], timeout=settings["timeout_sec"],
        **spec.params,  # temperature, num_ctx 등 모델별 옵션
    )
    if spec.provider.startswith("ollama"):
        kwargs["api_base"] = ollama_base()
    if mock_response is not None:
        kwargs["mock_response"] = mock_response

    with ResourceMonitor() as mon:
        start = time.perf_counter()
        response = litellm.completion(**kwargs)
        latency = time.perf_counter() - start

    usage = response.usage
    choice = response.choices[0]
    metrics = {
        "latency_s": round(latency, 3),
        "input_tokens": usage.prompt_tokens,
        "output_tokens": usage.completion_tokens,
        "output_tok_per_s": round(usage.completion_tokens / latency, 1) if latency else None,
        "cost_usd": _cost_usd(spec, response, pricing),
        # 출력 한도(max_tokens)에 걸려 잘렸는지. 추론형 모델이 사고 과정에 토큰을 다 쓰면 True가 된다
        "truncated": choice.finish_reason == "length",
        **mon.stats(),
    }
    return choice.message.content or "", metrics
