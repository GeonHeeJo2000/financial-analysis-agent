"""PDF → Markdown 변환 (pymupdf4llm).

data/raw/ 아래의 모든 PDF를 변환해 data/parsed/{doc_id}.md 로 저장한다.
직접 내려받아 넣은 PDF처럼 manifest에 없는 파일도 처리하며, 이때 메타데이터는
폴더명(기관)과 파일명 앞의 날짜(YYYY-MM-DD)에서 추정해 manifest에 추가한다.
"""
import re
from pathlib import Path

import pymupdf4llm

from .collect import append_jsonl, load_manifest

INSTITUTIONS = {"bok": "한국은행", "fss": "금융감독원"}


def pdf_to_markdown(pdf_path: Path) -> str:
    # 기관 보도자료는 텍스트 PDF라 OCR이 필요 없다 (스캔본이면 use_ocr=True + OCR 엔진 설치)
    md = pymupdf4llm.to_markdown(str(pdf_path), show_progress=False, use_ocr=False)
    return re.sub(r"\n{3,}", "\n\n", md).strip()  # 과도한 빈 줄 정리


def _guess_meta(pdf: Path, data_dir: Path) -> dict:
    date = re.match(r"\d{4}-\d{2}-\d{2}", pdf.stem)
    return {
        "doc_id": pdf.stem, "institution": INSTITUTIONS.get(pdf.parent.name, pdf.parent.name),
        "title": pdf.stem, "date": date.group() if date else "", "department": "",
        "pdf_url": "", "path": str(pdf.relative_to(data_dir)),
    }


def parse_all(cfg, force: bool = False) -> int:
    cfg.parsed_dir.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(cfg.manifest_path)
    by_path = {m["path"]: m for m in manifest.values()}

    count = 0
    for pdf in sorted(cfg.raw_dir.rglob("*.pdf")):
        rel = str(pdf.relative_to(cfg.data_dir))
        meta = by_path.get(rel)
        if meta is None:
            meta = _guess_meta(pdf, cfg.data_dir)
            append_jsonl(cfg.manifest_path, meta)

        out = cfg.parsed_dir / f"{meta['doc_id']}.md"
        if out.exists() and not force:
            continue
        md = pdf_to_markdown(pdf)
        out.write_text(md, encoding="utf-8")
        count += 1
        print(f"[parse] {pdf.name} → {out.name} ({len(md):,}자)")
    return count
