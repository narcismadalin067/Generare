from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Iterator

import requests
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent
COMFY_URL = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
app = FastAPI(title="Wan Local Studio")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


def comfy_get(path: str) -> requests.Response:
    try:
        return requests.get(f"{COMFY_URL}{path}", timeout=5)
    except requests.RequestException as exc:
        raise HTTPException(503, f"ComfyUI nu este disponibil la {COMFY_URL}. Pornește ComfyUI. Detalii: {exc}") from exc


@app.get("/")
def home() -> FileResponse:
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/status")
def status() -> dict[str, Any]:
    try:
        response = comfy_get("/system_stats")
        response.raise_for_status()
        stats = response.json()
        devices = stats.get("devices", [])
        return {"connected": True, "url": COMFY_URL, "gpu": [d.get("name", "NVIDIA GPU") for d in devices], "system": stats.get("system", {})}
    except (HTTPException, requests.RequestException, ValueError):
        return {"connected": False, "url": COMFY_URL, "gpu": [], "message": "ComfyUI nu este pornit sau nu răspunde."}


@app.post("/api/inspect-workflow")
async def inspect_workflow(workflow_file: UploadFile = File(...)) -> dict[str, Any]:
    try:
        workflow = json.loads((await workflow_file.read()).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, "Fișierul nu este un JSON API valid exportat din ComfyUI.") from exc
    if not isinstance(workflow, dict):
        raise HTTPException(400, "Workflow-ul trebuie să fie un obiect JSON.")
    text_nodes = []
    for node_id, node in workflow.items():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs", {})
        if node.get("class_type") in {"CLIPTextEncode", "CLIPTextEncodeSDXL"} and isinstance(inputs, dict) and "text" in inputs:
            title = node.get("_meta", {}).get("title", "") if isinstance(node.get("_meta"), dict) else ""
            text_nodes.append({"id": str(node_id), "type": node.get("class_type"), "title": title, "text": str(inputs.get("text", ""))[:180]})
    if not text_nodes:
        raise HTTPException(400, "Nu am găsit noduri CLIPTextEncode cu câmp text. Exportă workflow-ul în format API.")
    return {"nodes": text_nodes, "count": len(text_nodes)}


@app.post("/api/generate")
async def generate(
    workflow_file: UploadFile = File(...),
    prompt: str = Form(...),
    prompt_node_id: str = Form(...),
    width: int = Form(0),
    height: int = Form(0),
    duration_seconds: float = Form(...),
    steps: int = Form(0),
    client_id: str = Form(...),
) -> dict[str, Any]:
    if not prompt.strip():
        raise HTTPException(400, "Scrie un prompt înainte de generare.")
    try:
        workflow = json.loads((await workflow_file.read()).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, "Workflow JSON invalid.") from exc
    node = workflow.get(prompt_node_id)
    if not isinstance(node, dict) or not isinstance(node.get("inputs"), dict) or "text" not in node["inputs"]:
        raise HTTPException(400, "Nodul de prompt selectat nu mai există în workflow.")
    if not 0.5 <= duration_seconds <= 5.0:
        raise HTTPException(400, "Durata trebuie să fie între 0,5 și 5 secunde pentru presetul de 12 GB VRAM.")
    node["inputs"]["text"] = prompt.strip()

    fps = 24.0
    for item in workflow.values():
        if isinstance(item, dict) and item.get("class_type") == "CreateVideo":
            candidate = item.get("inputs", {}).get("fps")
            if isinstance(candidate, (int, float)) and candidate > 0:
                fps = float(candidate)
                break
    target_frames = math.ceil(duration_seconds * fps)
    # Wan TI2V latent length is expected in 4n+1 frame increments.
    frames = max(9, 4 * math.ceil((target_frames - 1) / 4) + 1)

    for item in workflow.values():
        if not isinstance(item, dict) or not isinstance(item.get("inputs"), dict):
            continue
        inputs = item["inputs"]
        node_type = item.get("class_type")
        if width and height:
            if node_type in {"EmptyImage", "EmptyLatentImage", "Wan22ImageToVideoLatent"}:
                if "width" in inputs and "height" in inputs:
                    inputs["width"], inputs["height"] = width, height
        if frames and node_type == "Wan22ImageToVideoLatent" and "length" in inputs:
            inputs["length"] = frames
        if steps and node_type in {"KSampler", "KSamplerAdvanced"} and "steps" in inputs:
            inputs["steps"] = steps

    try:
        response = requests.post(f"{COMFY_URL}/prompt", json={"prompt": workflow, "client_id": client_id}, timeout=30)
        response.raise_for_status()
        data = response.json()
    except requests.RequestException as exc:
        raise HTTPException(503, f"Nu am putut trimite workflow-ul către ComfyUI: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(502, "ComfyUI a returnat un răspuns invalid.") from exc
    prompt_id = data.get("prompt_id")
    if not prompt_id:
        raise HTTPException(502, f"ComfyUI nu a acceptat workflow-ul: {data}")
    return {
        "prompt_id": prompt_id,
        "message": "Generarea a fost trimisă către ComfyUI.",
        "requested_duration_seconds": duration_seconds,
        "frames": frames,
        "fps": fps,
        "actual_duration_seconds": round(frames / fps, 3),
    }


@app.get("/api/job/{prompt_id}")
def job_status(prompt_id: str) -> dict[str, Any]:
    if not prompt_id.replace("-", "").isalnum():
        raise HTTPException(400, "ID de generare invalid.")
    response = comfy_get(f"/history/{prompt_id}")
    if response.status_code == 404:
        return {"done": False, "status": "În așteptare"}
    try:
        response.raise_for_status()
        history = response.json().get(prompt_id, {})
    except (requests.RequestException, ValueError) as exc:
        raise HTTPException(502, "Nu am putut citi progresul din ComfyUI.") from exc
    if not history:
        return {"done": False, "status": "În lucru"}
    outputs = []
    for node_output in history.get("outputs", {}).values():
        for key in ("videos", "gifs", "images"):
            for item in node_output.get(key, []):
                if item.get("filename"):
                    outputs.append({"filename": item["filename"], "subfolder": item.get("subfolder", ""), "type": item.get("type", "output")})
    return {"done": True, "status": "Finalizat", "outputs": outputs, "prompt_id": prompt_id}


@app.get("/api/view")
def view_output(filename: str, subfolder: str = "", file_type: str = "output") -> StreamingResponse:
    # Only allow a filename, not a path, to prevent path traversal through this proxy.
    if not filename or Path(filename).name != filename or any(part in filename for part in ("/", "\\", "..")):
        raise HTTPException(400, "Nume de fișier invalid.")
    if subfolder and (Path(subfolder).is_absolute() or ".." in Path(subfolder).parts or "\\" in subfolder):
        raise HTTPException(400, "Subfolder invalid.")
    if file_type not in {"output", "temp", "input"}:
        raise HTTPException(400, "Tip de fișier invalid.")
    try:
        upstream = requests.get(
            f"{COMFY_URL}/view",
            params={"filename": filename, "subfolder": subfolder, "type": file_type},
            stream=True,
            timeout=(5, 60),
        )
    except requests.RequestException as exc:
        raise HTTPException(503, f"Nu pot accesa fișierul din ComfyUI: {exc}") from exc
    if upstream.status_code != 200:
        upstream.close()
        raise HTTPException(upstream.status_code, "ComfyUI nu a găsit fișierul video.")
    media_type = upstream.headers.get("Content-Type", "application/octet-stream")
    safe_name = filename.replace('"', "")
    def stream() -> Iterator[bytes]:
        try:
            for chunk in upstream.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    yield chunk
        finally:
            upstream.close()
    return StreamingResponse(stream(), media_type=media_type, headers={"Content-Disposition": f'inline; filename="{safe_name}"'})
