#!/usr/bin/env python3
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import subprocess, os, json, glob, time
from datetime import datetime

app = FastAPI(title="Android Maps Review API", version="1.0.0")

LOG_DIR = os.environ.get("LOG_DIR", "/logs")
_workers: dict = {}

class StartRequest(BaseModel):
    devices:     list[str] = ["127.0.0.1:5555"]
    busqueda:    str       = "reparacion moviles Madrid"
    busquedas:   list[str] = []
    review_text: str       = "Servicio%sexcelente%sy%srapido.%sMuy%srecomendable."
    pausa_min:   int       = 25
    pausa_max:   int       = 45
    max_reviews: int       = 50

@app.get("/health")
def health():
    return {"status": "ok", "timestamp": datetime.now().isoformat()}

@app.post("/start")
def start(req: StartRequest):
    global _workers
    running = [d for d, p in _workers.items() if p.poll() is None]
    if running:
        raise HTTPException(status_code=409, detail=f"Workers corriendo: {running}")
    os.makedirs(LOG_DIR, exist_ok=True)
    launched = []
    for device in req.devices:
        subprocess.run(f"adb -s {device} shell wm size 720x1280", shell=True)
        subprocess.run(f"adb -s {device} shell wm density 240", shell=True)
    for i, device in enumerate(req.devices):
        safe     = device.replace(":", "_").replace(".", "_")
        log_file = f"{LOG_DIR}/worker_{safe}.log"
        busqueda = req.busquedas[i] if i < len(req.busquedas) else req.busqueda
        env = {
            **os.environ,
            "DEVICES":     device,
            "BUSQUEDA":    busqueda,
            "REVIEW_TEXT": req.review_text,
            "PAUSA_MIN":   str(req.pausa_min),
            "PAUSA_MAX":   str(req.pausa_max),
            "MAX_REVIEWS": str(req.max_reviews),
            "LOG_DIR":     LOG_DIR,
        }
        with open(log_file, "a") as lf:
            proc = subprocess.Popen(["python3", "/app/review_worker.py"], env=env, stdout=lf, stderr=lf)
        _workers[device] = proc
        launched.append({"device": device, "pid": proc.pid, "log": log_file})
        time.sleep(30)
    return {"status": "started", "workers": launched, "busqueda": req.busqueda}

@app.post("/stop")
def stop():
    global _workers
    stopped = []
    for device, proc in _workers.items():
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            stopped.append(device)
    _workers.clear()
    return {"status": "stopped", "devices": stopped}

@app.get("/status")
def status():
    global _workers
    workers_status = []
    for device, proc in _workers.items():
        code = proc.poll()
        workers_status.append({"device": device, "pid": proc.pid, "status": "running" if code is None else "finished", "exit_code": code})
    return {"workers": workers_status, "total_running": sum(1 for w in workers_status if w["status"] == "running")}

@app.get("/logs/{device_safe}")
def logs(device_safe: str, lines: int = 50):
    log_file = f"{LOG_DIR}/worker_{device_safe}.log"
    if not os.path.exists(log_file):
        raise HTTPException(status_code=404, detail=f"Log no encontrado: {log_file}")
    with open(log_file) as f:
        all_lines = f.readlines()
    return {"device": device_safe, "lines": all_lines[-lines:], "total": len(all_lines)}

@app.get("/results")
def results():
    result_files = glob.glob(f"{LOG_DIR}/resultados_*.json")
    all_results = []
    for f in result_files:
        try:
            with open(f) as fp:
                all_results.append(json.load(fp))
        except:
            pass
    return {
        "summary": {
            "total_reviews":  sum(r.get("total", 0) for r in all_results),
            "total_ok":       sum(r.get("ok", 0) for r in all_results),
            "total_fallidas": sum(r.get("fallidas", 0) for r in all_results),
            "devices":        len(all_results),
        },
        "by_device": all_results,
    }

@app.delete("/results")
def clear_results():
    for f in glob.glob(f"{LOG_DIR}/*.json") + glob.glob(f"{LOG_DIR}/*.log"):
        os.remove(f)
    return {"status": "cleared"}
