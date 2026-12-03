from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import requests
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent
COMFY_URL = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
app = FastAPI(title="Wan Local Studio")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


def comfy_get(path: str) -> requests.Response:
    try:
        return requests.get(f"{COMFY_URL}{path}", timeout=5)
    except requests.RequestException as exc:
        raise HTTPException(503, f"ComfyUI is not reachable at {COMFY_URL}. Start ComfyUI first. Details: {exc}") from exc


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
        gpu_names = [d.get("name", "NVIDIA GPU") for d in devices]
        return {"connected": True, "url": COMFY_URL, "gpu": gpu_names, "system": stats.get("system", {})}
    except HTTPException:
        return {"connected": False, "url": COMFY_URL, "gpu": [], "message": "ComfyUI nu este pornit sau nu răspunde."}
    except (requests.RequestException, ValueError):
        return {"connected": False, "url": COMFY_URL, "gpu": [], "message": "ComfyUI nu a returnat un răspuns valid."}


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
            text_nodes.append({"id": str(node_id), "type": node.get("class_type"), "text": str(inputs.get("text", ""))[:180]})
    if not text_nodes:
        raise HTTPException(400, "Nu am găsit noduri CLIPTextEncode cu câmp text. Exportă workflow-ul în format API.")
    return {"nodes": text_nodes, "count": len(text_nodes)}


@app.post("/api/generate")
async def generate(workflow_file: UploadFile = File(...), prompt: str = Form(...), prompt_node_id: str = Form(...), width: int = Form(0), height: int = Form(0)) -> dict[str, Any]:
    if not prompt.strip():
        raise HTTPException(400, "Scrie un prompt înainte de generare.")
    try:
        workflow = json.loads((await workflow_file.read()).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, "Workflow JSON invalid.") from exc
    node = workflow.get(prompt_node_id)
    if not isinstance(node, dict) or not isinstance(node.get("inputs"), dict) or "text" not in node["inputs"]:
        raise HTTPException(400, "Nodul de prompt selectat nu mai există în workflow.")
    node["inputs"]["text"] = prompt.strip()
    if width and height:
        for item in workflow.values():
            if isinstance(item, dict) and item.get("class_type") in {"EmptyImage", "EmptyLatentImage"}:
                inputs = item.get("inputs", {})
                if "width" in inputs and "height" in inputs:
                    inputs["width"], inputs["height"] = width, height
    try:
        response = requests.post(f"{COMFY_URL}/prompt", json={"prompt": workflow}, timeout=30)
        response.raise_for_status()
        data = response.json()
    except requests.RequestException as exc:
        raise HTTPException(503, f"Nu am putut trimite workflow-ul către ComfyUI: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(502, "ComfyUI a returnat un răspuns invalid.") from exc
    prompt_id = data.get("prompt_id")
    if not prompt_id:
        raise HTTPException(502, f"ComfyUI nu a acceptat workflow-ul: {data}")
    return {"prompt_id": prompt_id, "message": "Generarea a fost trimisă către ComfyUI."}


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
