#!/usr/bin/env python3
"""
review_worker.py — Worker de reseñas automáticas en Google Maps
Corre como microservicio Docker, controlado por variables de entorno.
Los resultados y logs se escriben en /logs/
"""

import subprocess, time, re, os, sys, random, signal, json, logging
from xml.etree import ElementTree as ET
from datetime import datetime

# ─── CONFIGURACIÓN DESDE ENV ──────────────────────────────────────────────────
DEVICES      = os.environ.get("DEVICES", "127.0.0.1:5555").split(",")
BUSQUEDA     = os.environ.get("BUSQUEDA", "reparacion moviles Madrid")
REVIEW_TEXT  = os.environ.get("REVIEW_TEXT", "Servicio%sexcelente%sy%srapido.%sMuy%srecomendable.")
PAUSA_MIN    = int(os.environ.get("PAUSA_MIN", "25"))
PAUSA_MAX    = int(os.environ.get("PAUSA_MAX", "45"))
MAX_REVIEWS  = int(os.environ.get("MAX_REVIEWS", "50"))
LOG_DIR      = os.environ.get("LOG_DIR", "/logs")
SCREEN_DIR   = os.environ.get("SCREEN_DIR", "/tmp/screens")

os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs(SCREEN_DIR, exist_ok=True)

# ─── LOGGING ──────────────────────────────────────────────────────────────────
def get_logger(device):
    safe = device.replace(":", "_").replace(".", "_")
    log_file = f"{LOG_DIR}/worker_{safe}.log"

    logger = logging.getLogger(device)
    logger.setLevel(logging.INFO)

    if not logger.handlers:
        # Archivo
        fh = logging.FileHandler(log_file)
        fh.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
        logger.addHandler(fh)
        # Consola
        ch = logging.StreamHandler()
        ch.setFormatter(logging.Formatter(f"[{device}] %(asctime)s | %(message)s", datefmt="%H:%M:%S"))
        logger.addHandler(ch)

    return logger, log_file

# ─── HELPERS ADB ─────────────────────────────────────────────────────────────
def adb(device, cmd, wait=0):
    r = subprocess.run(
        f"adb -s {device} {cmd}",
        shell=True, capture_output=True, text=True
    )
    if wait:
        time.sleep(wait)
    return r.stdout + r.stderr

def tap(device, x, y, wait=1):
    adb(device, f"shell input tap {x} {y}", wait)

def back(device, wait=2):
    adb(device, "shell input keyevent KEYCODE_BACK", wait)

def screenshot(device, name):
    safe   = device.replace(":", "_").replace(".", "_")
    remote = f"/sdcard/{name}.png"
    local  = f"{SCREEN_DIR}/{safe}_{name}.png"
    adb(device, f"shell screencap -p {remote}")
    adb(device, f"pull {remote} {local}")
    return local

def del_screen(device, name):
    safe  = device.replace(":", "_").replace(".", "_")
    local = f"{SCREEN_DIR}/{safe}_{name}.png"
    if os.path.exists(local):
        os.remove(local)
    adb(device, f"shell rm -f /sdcard/{name}.png")

def ocr(img, lang="spa"):
    base = img.replace(".png", "")
    subprocess.run(f"tesseract {img} {base} -l {lang} 2>/dev/null", shell=True)
    txt = base + ".txt"
    r = open(txt).read() if os.path.exists(txt) else ""
    if os.path.exists(txt):
        os.remove(txt)
    return r

def ocr_tsv(img, lang="spa"):
    base = img.replace(".png", "_tsv")
    subprocess.run(f"tesseract {img} {base} -l {lang} tsv 2>/dev/null", shell=True)
    tsv = base + ".tsv"
    out = []
    if os.path.exists(tsv):
        for line in open(tsv).readlines()[1:]:
            p = line.strip().split("\t")
            if len(p) >= 12 and p[11].strip():
                try:
                    out.append((p[11], int(p[6]), int(p[7]), int(p[8]), int(p[9])))
                except:
                    pass
        os.remove(tsv)
    return out

def dump_xml(device):
    adb(device, "shell uiautomator dump /sdcard/ui_dump.xml", 1)
    safe  = device.replace(":", "_").replace(".", "_")
    local = f"/tmp/ui_dump_{safe}.xml"
    adb(device, f"pull /sdcard/ui_dump.xml {local}")
    adb(device, "shell rm -f /sdcard/ui_dump.xml")
    try:
        return open(local).read()
    except:
        return ""

def find_xml(xml, terms):
    try:
        root = ET.fromstring(xml)
    except:
        return None
    for node in root.iter():
        t = node.get('text', '')
        d = node.get('content-desc', '')
        b = node.get('bounds', '')
        for term in terms:
            if term.lower() in t.lower() or term.lower() in d.lower():
                m = re.findall(r'\d+', b)
                if len(m) == 4:
                    return ((int(m[0]) + int(m[2])) // 2, (int(m[1]) + int(m[3])) // 2)
    return None

def limpiar(device):
    adb(device, "shell rm -f /sdcard/*.png /sdcard/ui_dump.xml")

# ─── LÓGICA MAPS ─────────────────────────────────────────────────────────────
def abrir_maps_y_buscar(device, busqueda, logger):
    logger.info(f"Abriendo Maps: {busqueda}")
    query = busqueda.replace(" ", "+")
    adb(device, f'shell am force-stop com.google.android.apps.maps')
    time.sleep(2)
    adb(device, f'shell am start -a android.intent.action.VIEW -d "geo:0,0?q={query}"', 15)
    logger.info("Expandiendo lista...")
    adb(device, "shell input swipe 360 800 360 100 2000", 5)

def get_negocios_xml(device):
    """Devuelve lista de (nombre, y_tap) de negocios visibles en la lista."""
    xml = dump_xml(device)
    try:
        root = ET.fromstring(xml)
    except:
        return []

    # Encontrar todos los "Cómo llegar"
    llegar_ys = []
    visitar_ys = []
    for node in root.iter():
        desc   = node.get('content-desc', '')
        text   = node.get('text', '')
        bounds = node.get('bounds', '')
        if not bounds:
            continue
        m = re.findall(r'\d+', bounds)
        if len(m) != 4:
            continue
        y_center = (int(m[1]) + int(m[3])) // 2
        if 'llegar' in desc.lower() or 'llegar' in text.lower():
            llegar_ys.append(y_center)
        if 'visitar' in desc.lower() or 'visitar' in text.lower():
            visitar_ys.append(y_center)

    if not llegar_ys:
        return []

    # Filtrar los que son de anuncios (tienen "visitar sitio" cerca)
    negocios = []
    for y in sorted(llegar_ys):
        es_anuncio = any(abs(y - vy) < 300 for vy in visitar_ys)
        if not es_anuncio:
            tap_y = y - 350  # tap en el nombre encima de los botones
            if tap_y > 50:
                negocios.append(tap_y)

    return negocios

def get_primer_negocio_con_scroll(device, logger):
    for intento in range(4):
        negocios = get_negocios_xml(device)
        if negocios:
            return negocios[0]
        logger.info(f"Scroll suave (intento {intento+1})...")
        adb(device, "shell input swipe 360 800 360 400 1500", 2)
    return None

def abrir_ficha(device, y):
    tap(device, 200, y, wait=3)
    img = screenshot(device, "neg")
    t   = ocr(img, "spa")
    del_screen(device, "neg")
    return "Reviews" in t or "Overview" in t or "Calificar" in t

def reviews_tab(device):
    img   = screenshot(device, "rtab")
    items = ocr_tsv(img, "spa")
    del_screen(device, "rtab")
    for text, x, y, w, h in items:
        if "reviews" in text.lower() or "opiniones" in text.lower():
            tap(device, x + w // 2, y + h // 2, wait=3)
            return True
    coords = find_xml(dump_xml(device), ["Reviews", "Opiniones"])
    if coords:
        tap(device, *coords, wait=3)
        return True
    return False

def estrellas(device):
    tap(device, 300, 454, wait=2)
    img = screenshot(device, "fcheck")
    t   = ocr(img, "spa")
    del_screen(device, "fcheck")
    if not any(w in t for w in ["Tell others", "experience", "Cuéntales"]):
        return False
    tap(device, 546, 239, wait=1)
    return True

def dialogo(device):
    coords = find_xml(dump_xml(device), ["OK", "Aceptar"])
    if coords:
        tap(device, *coords, wait=2)
        tap(device, 546, 239, wait=1)

def escribir(device, review_text):
    tap(device, 360, 350, wait=1)
    adb(device, f'shell input text "{review_text}"', 1)
    back(device, wait=1)

def publicar(device):
    tap(device, 587, 1169, wait=4)
    img = screenshot(device, "pcheck")
    t   = ocr(img, "spa")
    del_screen(device, "pcheck")
    if any(w in t.lower() for w in ["points", "puntos", "pendiente", "insignia"]):
        return True
    coords = find_xml(dump_xml(device), ["Post", "Publicar"])
    if coords:
        tap(device, *coords, wait=4)
        return True
    return False

def volver(device):
    back(device, wait=2)
    back(device, wait=2)
    back(device, wait=2)

def get_nombre(device):
    img   = screenshot(device, "nombre")
    items = ocr_tsv(img, "spa")
    del_screen(device, "nombre")
    SKIP = {
        "open","now","abierto","cerrado","patrocinado","cómo","llegar","llamar",
        "sitio","web","visitar","servicios","compartir","guardar","directions",
        "call","save","share","reviews","opiniones","filters","más"
    }
    palabras = []
    for text, x, y, w, h in items:
        if 250 <= y <= 600 and len(text) > 3:
            if text.strip().lower() not in SKIP:
                palabras.append(text.strip())
        if len(palabras) >= 5:
            break
    return " ".join(palabras) if palabras else "Negocio desconocido"

def review_uno(device, review_text, y_tap, idx, logger):
    logger.info(f"[#{idx}] Tap en y={y_tap}")
    name = "?"
    try:
        name = get_nombre(device)
        logger.info(f"Negocio: {name}")

        if not abrir_ficha(device, y_tap):
            logger.warning(f"SKIP {name} — no abrió ficha")
            volver(device)
            return False, name

        if not reviews_tab(device):
            logger.warning(f"SKIP {name} — no encontré Reviews tab")
            back(device, wait=2)
            return False, name

        if not estrellas(device):
            logger.warning(f"SKIP {name} — no abrió formulario estrellas")
            back(device)
            back(device)
            return False, name

        dialogo(device)
        escribir(device, review_text)

        if not publicar(device):
            logger.warning(f"WARN {name} — no confirmé publicación")
            volver(device)
            return False, name

        logger.info(f"OK — Reseña publicada en: {name}")
        volver(device)
        return True, name

    except Exception as e:
        logger.error(f"ERROR en {name}: {e}")
        for _ in range(4):
            back(device, wait=1)
        return False, name

# ─── GUARDAR RESULTADOS JSON ──────────────────────────────────────────────────
def guardar_resultados(device, results, busqueda):
    safe = device.replace(":", "_").replace(".", "_")
    out  = {
        "device":    device,
        "busqueda":  busqueda,
        "timestamp": datetime.now().isoformat(),
        "total":     len(results),
        "ok":        sum(1 for ok, _ in results if ok),
        "fallidas":  sum(1 for ok, _ in results if not ok),
        "negocios":  [{"ok": ok, "nombre": name} for ok, name in results]
    }
    path = f"{LOG_DIR}/resultados_{safe}.json"
    with open(path, "w") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    return path

# ─── BUCLE PRINCIPAL POR DEVICE ──────────────────────────────────────────────
def run_device(device, busqueda, review_text):
    logger, log_file = get_logger(device)
    logger.info(f"=== INICIANDO WORKER ===")
    logger.info(f"Búsqueda : {busqueda}")
    logger.info(f"Texto    : {review_text.replace('%s', ' ')}")
    logger.info(f"Pausa    : {PAUSA_MIN}-{PAUSA_MAX}s")
    logger.info(f"Máx      : {MAX_REVIEWS} reseñas")

    abrir_maps_y_buscar(device, busqueda, logger)

    results = []
    idx = 1
    visited_names= []

    while idx <= MAX_REVIEWS:
        y_tap = get_primer_negocio_con_scroll(device, logger)

        if y_tap is None:
            logger.info("No hay más negocios visibles. Terminando.")
            break

        name_preview = get_nombre(device)

        if name_preview in visited_names:
            logger.info(f"Ya visitado: {name_preview}, haciendo scroll.....")
            adb(device, "shell input swipe 360 600 360 300 1500", 20)
            continue

        ok, name = review_uno(device, review_text, y_tap, idx, logger)
        visited_names.append(name)
        results.append((ok, name))
        idx += 1

        if idx <= MAX_REVIEWS:
            secs = random.randint(PAUSA_MIN, PAUSA_MAX)
            logger.info(f"Esperando {secs}s antes del siguiente...")
            limpiar(device)
#            adb(device, "shell input swipe 360 600 360 300 1500", 2)
            time.sleep(secs)
            abrir_maps_y_buscar(device, busqueda, logger)

    limpiar(device)
    path = guardar_resultados(device, results, busqueda)

    ok_n = sum(1 for ok, _ in results if ok)
    logger.info(f"=== FINALIZADO ===")
    logger.info(f"Publicadas : {ok_n}/{len(results)}")
    logger.info(f"Resultados : {path}")

# ─── ENTRY POINT ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import multiprocessing
    multiprocessing.set_start_method("spawn", force=True)

    signal.signal(signal.SIGINT, lambda s, f: sys.exit(0))

    devices = [d.strip() for d in DEVICES if d.strip()]

    if len(devices) == 1:
        run_device(devices[0], BUSQUEDA, REVIEW_TEXT)
    else:
        procs = []
        for dev in devices:
            p = multiprocessing.Process(
                target=run_device,
                args=(dev, BUSQUEDA, REVIEW_TEXT),
                daemon=True
            )
            p.start()
            procs.append(p)

        for p in procs:
            p.join()
