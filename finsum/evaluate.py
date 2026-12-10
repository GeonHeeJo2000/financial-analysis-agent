"""참조 요약 없이 계산할 수 있는 자동 평가 지표.

- number_precision: 요약에 나온 숫자 중 원문에도 있는 숫자의 비율 (수치 환각 탐지)
- compression: 요약 길이 / 원문 길이
ROUGE·BERTScore·G-Eval 같은 참조 기반/LLM 기반 평가는 docs/POC_GUIDE.md 참고.
"""
import re

_NUM = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    nums = {n.replace(",", "") for n in _NUM.findall(text)}
    # "2.50"과 "2.5"를 같은 값으로 보기 위해 소수점 끝의 0을 정리
    return {n.rstrip("0").rstrip(".") if "." in n else n for n in nums}


def number_precision(summary_text: str, source_text: str) -> float | None:
    found = _numbers(summary_text)
    if not found:
        return None  # 숫자가 없는 요약은 평가 대상 아님
    return round(len(found & _numbers(source_text)) / len(found), 3)


def compression(summary_text: str, source_text: str) -> float:
    return round(len(summary_text) / max(len(source_text), 1), 4)
