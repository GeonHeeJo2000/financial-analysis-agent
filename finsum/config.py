"""설정 파일(config.yaml)과 API 키(.env)를 읽어 하나의 객체로 제공한다."""
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class ModelSpec:
    name: str                                   # 예: "ollama/qwen3.5:9b"
    params: dict = field(default_factory=dict)  # completion()에 추가로 넘길 인자

    @property
    def provider(self) -> str:
        return self.name.split("/", 1)[0]


@dataclass
class Config:
    data_dir: Path
    results_dir: Path
    collect: dict
    summarize: dict
    models: list[ModelSpec]
    pricing: dict

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def parsed_dir(self) -> Path:
        return self.data_dir / "parsed"

    @property
    def manifest_path(self) -> Path:
        return self.raw_dir / "manifest.jsonl"


def load_config(path: str | Path = ROOT / "config.yaml") -> Config:
    load_dotenv(ROOT / ".env")
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return Config(
        data_dir=ROOT / raw["data_dir"],
        results_dir=ROOT / raw["results_dir"],
        collect=raw["collect"],
        summarize=raw["summarize"],
        models=[ModelSpec(m["name"], m.get("params") or {}) for m in raw["models"]],
        pricing=raw.get("pricing") or {},
    )
