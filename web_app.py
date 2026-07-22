#!/usr/bin/env python
"""Local web application for electrical CAD analysis and grounded LLM Q&A."""

from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from openai import APIError, APITimeoutError, OpenAI
from pydantic import BaseModel, Field
import yaml


APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "web" / "static"
DATA_DIR = Path(os.getenv("CAD_WEB_DATA_DIR", APP_DIR / "web-data")).resolve()
RULES_PATH = APP_DIR / "rules.yaml"
LLM_CONFIG_PATH = Path(
    os.getenv("LLM_CONFIG_PATH", APP_DIR / "llm_config.yaml")
).resolve()
MAX_UPLOAD_BYTES = int(os.getenv("CAD_MAX_UPLOAD_MB", "100")) * 1024 * 1024
ALLOWED_SUFFIXES = {".dwg", ".dxf"}

app = FastAPI(title="Electrical CAD Analyzer", version="0.1.0")
executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="cad-analysis")
jobs: dict[str, dict[str, Any]] = {}
jobs_lock = threading.Lock()


class QuestionRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)


@dataclass(frozen=True)
class LLMSettings:
    provider: str
    api_key: str
    base_url: str
    model: str
    timeout_seconds: float
    max_tokens: int
    temperature: float

    @property
    def configured(self) -> bool:
        return bool(self.api_key)


def resolve_api_key(value: Any) -> str:
    text = str(value or "").strip()
    if text.startswith("${") and text.endswith("}"):
        variable_name = text[2:-1].strip()
        return os.getenv(variable_name, "").strip()
    return text


def load_llm_settings(require_api_key: bool = True) -> LLMSettings:
    if not LLM_CONFIG_PATH.is_file():
        raise RuntimeError(f"LLM 配置文件不存在：{LLM_CONFIG_PATH}")
    with LLM_CONFIG_PATH.open(encoding="utf-8") as stream:
        document = yaml.safe_load(stream) or {}

    provider = str(document.get("provider", "")).strip().casefold()
    providers = document.get("providers")
    if not provider or not isinstance(providers, dict):
        raise RuntimeError("LLM 配置必须包含 provider 和 providers")
    provider_config = providers.get(provider)
    if not isinstance(provider_config, dict):
        raise RuntimeError(f"LLM 配置中没有 provider：{provider}")

    base_url = str(provider_config.get("base_url", "")).strip()
    model = str(provider_config.get("model", "")).strip()
    api_key = resolve_api_key(provider_config.get("api_key"))
    if not base_url or not model:
        raise RuntimeError(f"{provider} 配置必须包含 base_url 和 model")
    if require_api_key and not api_key:
        raise RuntimeError(
            f"{provider} 没有可用的 API Key，请检查 llm_config.yaml"
        )

    request_config = document.get("request") or {}
    return LLMSettings(
        provider=provider,
        api_key=api_key,
        base_url=base_url,
        model=model,
        timeout_seconds=float(request_config.get("timeout_seconds", 60)),
        max_tokens=int(request_config.get("max_tokens", 1500)),
        temperature=float(request_config.get("temperature", 0.2)),
    )


def update_job(job_id: str, **values: Any) -> None:
    with jobs_lock:
        jobs[job_id].update(values)


def get_job(job_id: str) -> dict[str, Any]:
    with jobs_lock:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="分析任务不存在")
        return dict(job)


def run_command(command: list[str], accepted_codes: set[int] = {0}) -> None:
    result = subprocess.run(
        command,
        cwd=APP_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode not in accepted_codes:
        details = (result.stderr or result.stdout).strip()
        raise RuntimeError(details or f"命令执行失败，退出码 {result.returncode}")


def find_oda_converter() -> Path:
    configured = os.getenv("ODA_FILE_CONVERTER")
    candidates = [
        Path(configured) if configured else None,
        Path.home()
        / "AppData"
        / "Local"
        / "Programs"
        / "ODA"
        / "ODAFileConverter 27.1.0"
        / "ODAFileConverter.exe",
        Path(r"C:\Program Files\ODA\ODAFileConverter\ODAFileConverter.exe"),
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate
    raise RuntimeError(
        "未找到 ODA File Converter。请安装转换器或设置 ODA_FILE_CONVERTER。"
    )


def convert_dwg(source: Path, job_dir: Path) -> Path:
    converter = find_oda_converter()
    input_dir = job_dir / "dwg-input"
    output_dir = job_dir / "dxf-output"
    input_dir.mkdir()
    output_dir.mkdir()
    isolated_source = input_dir / "drawing.dwg"
    shutil.copy2(source, isolated_source)
    run_command(
        [
            str(converter),
            str(input_dir),
            str(output_dir),
            "ACAD2018",
            "DXF",
            "0",
            "1",
            "*.DWG",
        ]
    )
    converted = output_dir / "drawing.dxf"
    if not converted.is_file():
        raise RuntimeError("ODA 转换结束，但没有生成 drawing.dxf")
    destination = job_dir / "drawing.dxf"
    shutil.copy2(converted, destination)
    return destination


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def build_result(prefix: Path) -> dict[str, Any]:
    components = load_json(prefix.with_name(f"{prefix.name}-components.json"))
    detections = load_json(prefix.with_name(f"{prefix.name}-detections.json"))
    validation = load_json(prefix.with_name(f"{prefix.name}-validation.json"))
    equipment = load_csv(prefix.with_name(f"{prefix.name}-equipment.csv"))
    finding_counts: dict[str, int] = {"pass": 0, "fail": 0, "review": 0}
    for item in validation["findings"]:
        finding_counts[item["status"]] = finding_counts.get(item["status"], 0) + 1
    return {
        "summary": {
            "detected_components": len(detections["detections"]),
            "equipment_rows": len(equipment),
            "text_labels": components["summary"]["text_labels"],
            "explicit_blocks": components["summary"]["component_instances"],
        },
        "component_counts": validation["component_counts"],
        "finding_counts": finding_counts,
        "findings": validation["findings"],
        "preview_url": None,
        "limitations": [
            "当前结果是图例模板匹配得到的候选，不保证覆盖全部元件。",
            "尚未重建导线、端子和上下游拓扑。",
            "涉及连接关系和安全合规的问题必须由工程师复核。",
        ],
    }


def analyze_job(job_id: str) -> None:
    job = get_job(job_id)
    job_dir = Path(job["job_dir"])
    source = Path(job["source_path"])
    prefix = job_dir / "result"
    try:
        update_job(job_id, status="running", stage="准备图纸", progress=5)
        if source.suffix.casefold() == ".dwg":
            update_job(job_id, stage="DWG 转换为 DXF", progress=10)
            dxf_path = convert_dwg(source, job_dir)
        else:
            dxf_path = source

        update_job(job_id, stage="解析图纸和设备表", progress=25)
        run_command(
            [
                sys.executable,
                str(APP_DIR / "parse_cad.py"),
                str(dxf_path),
                "--output-prefix",
                str(prefix),
            ]
        )

        update_job(job_id, stage="识别电气符号", progress=50)
        run_command(
            [
                sys.executable,
                str(APP_DIR / "detect_symbols.py"),
                str(dxf_path),
                "--output-prefix",
                str(prefix),
            ]
        )

        update_job(job_id, stage="执行基础规则", progress=88)
        run_command(
            [
                sys.executable,
                str(APP_DIR / "validate_design.py"),
                str(prefix.with_name(f"{prefix.name}-detections.json")),
                str(prefix.with_name(f"{prefix.name}-equipment.csv")),
                str(RULES_PATH),
                "--output-prefix",
                str(prefix.with_name(f"{prefix.name}-validation")),
            ],
            accepted_codes={0, 1},
        )

        update_job(job_id, stage="整理结果", progress=96)
        result = build_result(prefix)
        result["preview_url"] = f"/api/jobs/{job_id}/preview"
        update_job(
            job_id,
            status="completed",
            stage="识别完成",
            progress=100,
            result=result,
        )
    except (OSError, RuntimeError, json.JSONDecodeError) as error:
        update_job(
            job_id,
            status="failed",
            stage="分析失败",
            error=str(error),
        )


def build_llm_context(job: dict[str, Any]) -> dict[str, Any]:
    prefix = Path(job["job_dir"]) / "result"
    components = load_json(prefix.with_name(f"{prefix.name}-components.json"))
    detections = load_json(prefix.with_name(f"{prefix.name}-detections.json"))
    validation = load_json(prefix.with_name(f"{prefix.name}-validation.json"))
    equipment = load_csv(prefix.with_name(f"{prefix.name}-equipment.csv"))
    return {
        "drawing_summary": components["summary"],
        "component_counts": validation["component_counts"],
        "equipment_schedule": [
            {
                "row": index + 1,
                "name": item["name"],
                "model_or_specification": item["model_or_specification"],
            }
            for index, item in enumerate(equipment)
        ],
        "detections": [
            {
                "id": item["id"],
                "type": item["component_type"],
                "source_label": item["source_label"],
                "confidence": item["confidence"],
                "center": item["center"],
                "rotation_degrees": item["rotation_degrees"],
            }
            for item in detections["detections"]
        ],
        "validation_findings": validation["findings"],
        "known_limitations": [
            "检测结果不保证包含全部元件。",
            "尚未建立导线、端子、母线和网络拓扑。",
            "不能根据当前数据确认上下游、实际连接或最终安全合规性。",
        ],
    }


SYSTEM_INSTRUCTIONS = """你是电气 CAD 设计图问答助手。
只能依据提供的结构化分析数据回答，不得猜测图纸中未提取的信息。
回答要求：
1. 使用中文，先直接回答，再列出依据。
2. 引用具体的检测 ID、设备表行号或规则 ID。
3. 对低置信度检测明确标注“需要人工复核”。
4. 如果问题涉及连接关系、上下游、保护配合或安全结论，而上下文没有拓扑数据，必须明确说当前无法判断。
5. 不得把模板匹配候选描述成已经人工确认的事实。
6. 不得声称原始 CAD 图像已发送给模型；模型只收到结构化摘要。
"""


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/llm-config")
def llm_config() -> dict[str, Any]:
    try:
        settings = load_llm_settings(require_api_key=False)
    except (OSError, RuntimeError, ValueError, yaml.YAMLError) as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return {
        "provider": settings.provider,
        "model": settings.model,
        "configured": settings.configured,
    }


@app.post("/api/jobs")
async def create_analysis_job(file: UploadFile = File(...)) -> dict[str, str]:
    original_name = file.filename or "drawing"
    suffix = Path(original_name).suffix.casefold()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(status_code=400, detail="只支持 DWG 或 DXF 文件")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    job_id = uuid.uuid4().hex
    job_dir = DATA_DIR / job_id
    job_dir.mkdir()
    source_path = job_dir / f"source{suffix}"

    size = 0
    try:
        with source_path.open("wb") as stream:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="上传文件超过大小限制")
                stream.write(chunk)
    except (OSError, HTTPException):
        shutil.rmtree(job_dir, ignore_errors=True)
        raise
    finally:
        await file.close()

    with jobs_lock:
        jobs[job_id] = {
            "id": job_id,
            "filename": original_name,
            "job_dir": str(job_dir),
            "source_path": str(source_path),
            "status": "queued",
            "stage": "等待分析",
            "progress": 0,
            "error": None,
            "result": None,
            "chat_history": [],
        }
    executor.submit(analyze_job, job_id)
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def analysis_status(job_id: str) -> dict[str, Any]:
    job = get_job(job_id)
    return {
        "id": job["id"],
        "filename": job["filename"],
        "status": job["status"],
        "stage": job["stage"],
        "progress": job["progress"],
        "error": job["error"],
        "result": job["result"],
    }


@app.get("/api/jobs/{job_id}/preview")
def analysis_preview(job_id: str) -> FileResponse:
    job = get_job(job_id)
    if job["status"] != "completed":
        raise HTTPException(status_code=409, detail="识别尚未完成")
    preview = Path(job["job_dir"]) / "result-detections.png"
    if not preview.is_file():
        raise HTTPException(status_code=404, detail="标注图不存在")
    return FileResponse(preview, media_type="image/png")


@app.post("/api/jobs/{job_id}/ask")
def ask_design(job_id: str, request: QuestionRequest) -> dict[str, Any]:
    try:
        settings = load_llm_settings()
    except (OSError, RuntimeError, ValueError, yaml.YAMLError) as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    job = get_job(job_id)
    if job["status"] != "completed":
        raise HTTPException(status_code=409, detail="请等待识别完成后再提问")

    context = build_llm_context(job)
    history = job["chat_history"][-6:]
    prompt = {
        "question": request.question,
        "previous_conversation": history,
        "drawing_analysis": context,
    }
    client = OpenAI(
        api_key=settings.api_key,
        base_url=settings.base_url,
        timeout=settings.timeout_seconds,
    )
    try:
        response = client.chat.completions.create(
            model=settings.model,
            messages=[
                {"role": "system", "content": SYSTEM_INSTRUCTIONS},
                {
                    "role": "user",
                    "content": json.dumps(prompt, ensure_ascii=False),
                },
            ],
            max_tokens=settings.max_tokens,
            temperature=settings.temperature,
        )
    except (APIError, APITimeoutError) as error:
        raise HTTPException(
            status_code=502,
            detail=f"{settings.provider} 请求失败：{error}",
        ) from error
    answer = (response.choices[0].message.content or "").strip()
    if not answer:
        raise HTTPException(status_code=502, detail="LLM 没有返回回答")

    with jobs_lock:
        jobs[job_id]["chat_history"].append(
            {"question": request.question, "answer": answer}
        )
    return {
        "answer": answer,
        "provider": settings.provider,
        "model": settings.model,
    }
