#!/usr/bin/env python3
"""Actualiza sitio/datos.json con precios de hoteles all inclusive (Google Hotels vía SerpApi).

Cada búsqueda cubre un destino, una fecha y una cantidad de noches. En cada corrida se renuevan solo las más
viejas, repartiendo el cupo mensual de SerpApi hasta el día en que se renueva.
Con COMPLETO=true se renuevan todas de una vez.
No necesita instalar ninguna librería.
"""
import csv
import json
import math
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
CORRIDAS_POR_DIA = 4      # tiene que coincidir con el cron del workflow
DIAS_VIGENCIA = 10        # un precio que no reaparece en este plazo se descarta
MAX_HISTORIA = 60
MAX_POR_CORRIDA = 48      # el plan gratis de SerpApi permite 50 búsquedas por hora
ALL_INCLUSIVE = "52"      # filtro "All-inclusive available" de Google Hotels
PATRON_AI = re.compile(r"all[\s-]*inclusive|todo\s+incluido|decameron", re.I)
PATRON_OPCIONAL = re.compile(r"\boption(s|al)?\b|\bopcional\b|\bavailable\b", re.I)


def ahora():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def leer_config():
    try:
        c = json.loads((RAIZ / "config.json").read_text(encoding="utf-8"))
        fechas = sorted({date.fromisoformat(f).isoformat() for f in c["fechas"]})
        cfg = {"noches": sorted({int(n) for n in c["noches"]}), "adultos": int(c["adultos"]),
               "edades": [int(e) for e in c["edades_menores"]], "destinos": dict(c["destinos"])}
    except (ValueError, KeyError, TypeError) as e:
        sys.exit(f"config.json tiene un error: {e}")
    if not cfg["noches"] or cfg["noches"][0] < 1 or cfg["adultos"] < 1 or any(not 1 <= e <= 17 for e in cfg["edades"]):
        sys.exit("config.json: noches y adultos van de 1 en adelante; las edades, de 1 a 17.")
    cfg["fechas"] = [f for f in fechas if f >= date.today().isoformat()]
    if not cfg["fechas"]:
        sys.exit("Todas las fechas de config.json ya pasaron.")
    return cfg


def pedir(ruta, params):
    url = f"https://serpapi.com/{ruta}?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=90) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            detalle = json.load(e).get("error", "")
        except (ValueError, AttributeError):
            detalle = ""
        if e.code == 401:
            sys.exit("SerpApi rechazó la clave. Revisá el secreto SERPAPI_KEY.")
        return {"error": f"HTTP {e.code} {detalle}".strip()}
    except (OSError, ValueError) as e:
        # No se muestra la URL porque contiene la clave.
        return {"error": f"Falló la conexión ({type(e).__name__})"}


def cupo(clave, completo, total):
    """Cuántas búsquedas hacer en esta corrida sin quedarse sin cupo antes de tiempo."""
    cuenta = pedir("account.json", {"api_key": clave})
    quedan = cuenta.get("total_searches_left")
    if not isinstance(quedan, int):
        print("No pude leer el cupo de SerpApi; hago 2 búsquedas.")
        return min(total, MAX_POR_CORRIDA) if completo else 2
    try:
        dias = (date.fromisoformat(str(cuenta.get("plan_renewal_date"))[:10]) - date.today()).days
    except ValueError:
        dias = 30
    corridas = max(1, dias * CORRIDAS_POR_DIA)
    print(f"Quedan {quedan} búsquedas y faltan {dias} días para la renovación.")
    return min(quedan, MAX_POR_CORRIDA, total if completo else math.ceil(quedan / corridas))


def buscar(consulta, entrada, noches, cfg, clave):
    """Devuelve (hoteles, error)."""
    salida = date.fromisoformat(entrada) + timedelta(days=noches)
    params = {
        "engine": "google_hotels", "api_key": clave, "q": consulta,
        "check_in_date": entrada, "check_out_date": salida.isoformat(),
        "adults": cfg["adultos"], "currency": "USD", "gl": "us", "hl": "en",
        "amenities": ALL_INCLUSIVE, "rating": "8",  # 8 = puntaje 4.0 o más
    }
    if cfg["edades"]:
        params["children"] = len(cfg["edades"])
        params["children_ages"] = ",".join(map(str, cfg["edades"]))
    datos = pedir("search.json", params)
    error = datos.get("error")
    if error and "any results" not in error:  # sin resultados no es una falla
        return [], error
    return datos.get("properties") or [], None


def guardar_precio(datos, destino, estadia, h, momento):
    total = (h.get("total_rate") or {}).get("extracted_lowest")
    nombre = h.get("name")
    if not total or not nombre:
        return False
    total = round(total)
    fotos = h.get("images") or [{}]
    texto = f"{nombre} {h.get('description') or ''}"
    clave = f"{destino}|{nombre}"
    previo = datos["hoteles"].get(clave, {})
    precios = previo.get("precios", {})
    historia = precios.get(estadia, {}).get("historia", [])
    if not historia or historia[-1][1] != total:
        historia = (historia + [[momento[:10], total]])[-MAX_HISTORIA:]
    precios[estadia] = {"total": total, "visto": momento, "historia": historia}
    datos["hoteles"][clave] = {
        "destino": destino, "nombre": nombre,
        "puntaje": h.get("overall_rating"), "opiniones": h.get("reviews"),
        "estrellas": h.get("extracted_hotel_class"),
        "ai": bool(PATRON_AI.search(texto)) and not PATRON_OPCIONAL.search(texto),
        "link": h.get("link"), "token": h.get("property_token") or previo.get("token"),
        "foto": fotos[0].get("thumbnail"), "precios": precios,
    }
    return True


def depurar(datos, cfg, estadias):
    """Saca destinos y estadías que ya no se buscan, y precios que dejaron de aparecer."""
    limite = (datetime.now(timezone.utc) - timedelta(days=DIAS_VIGENCIA)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for clave, h in list(datos["hoteles"].items()):
        for f, p in list(h["precios"].items()):
            ultima = datos["busquedas"].get(f"{h['destino']}|{f}", {}).get("ok") or ""
            if f not in estadias or (p["visto"] < limite and p["visto"] < ultima):
                del h["precios"][f]
        if not h["precios"] or h["destino"] not in cfg["destinos"]:
            del datos["hoteles"][clave]


def escribir_csv(datos, ruta):
    with open(ruta, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["destino", "hotel", "entrada", "noches", "total_usd", "puntaje", "opiniones",
                    "estrellas", "dice_all_inclusive", "visto"])
        for h in datos["hoteles"].values():
            for estadia, p in sorted(h["precios"].items()):
                entrada, noches = estadia.split("|")
                w.writerow([h["destino"], h["nombre"], entrada, noches, p["total"], h["puntaje"],
                            h["opiniones"], h["estrellas"], "sí" if h["ai"] else "verificar", p["visto"]])


def main():
    clave = (os.environ.get("SERPAPI_KEY") or "").strip()
    if not clave:
        sys.exit("Falta la clave: cargá el secreto SERPAPI_KEY en Settings → Secrets and variables → Actions.")
    completo = os.environ.get("COMPLETO") == "true"
    cfg = leer_config()
    archivo = RAIZ / "sitio" / "datos.json"
    viaje = {k: cfg[k] for k in ("adultos", "edades")}
    datos = json.loads(archivo.read_text(encoding="utf-8")) if archivo.exists() else {}
    if datos.get("viaje") != viaje:  # con otros pasajeros los precios viejos no sirven
        datos = {"hoteles": {}, "busquedas": {}}
    datos.update(viaje=viaje, noches=cfg["noches"], fechas=cfg["fechas"], destinos=list(cfg["destinos"]))

    # Una estadía es "fecha de entrada|noches"
    estadias = [f"{f}|{n}" for n in cfg["noches"] for f in cfg["fechas"]]
    pares = [(d, e) for e in estadias for d in cfg["destinos"]]
    validas = {"|".join(p) for p in pares}
    datos["busquedas"] = {k: v for k, v in datos["busquedas"].items() if k in validas}
    primera_vez = not datos["busquedas"]
    pares.sort(key=lambda p: datos["busquedas"].get("|".join(p), {}).get("intento", ""))
    n = cupo(clave, completo or primera_vez, len(pares))
    print(f"Renuevo {n} de {len(pares)} búsquedas.")

    fallas = 0
    for destino, estadia in pares[:n]:
        entrada, noches = estadia.split("|")
        etiqueta = f"{destino} {entrada} ({noches} noches)"
        momento = ahora()
        estado = datos["busquedas"].setdefault(f"{destino}|{estadia}", {})
        estado["intento"] = momento
        hoteles, error = buscar(cfg["destinos"][destino], entrada, int(noches), cfg, clave)
        estado["error"] = error
        if error:
            fallas += 1
            print(f"{etiqueta}: {error}")
            continue
        estado["ok"] = momento
        guardados = sum(guardar_precio(datos, destino, estadia, h, momento) for h in hoteles)
        print(f"{etiqueta}: {guardados} hoteles")

    depurar(datos, cfg, estadias)
    if n and fallas < n:
        datos["actualizado"] = ahora()
    archivo.write_text(json.dumps(datos, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    escribir_csv(datos, RAIZ / "sitio" / "hoteles.csv")
    if n and fallas == n:
        sys.exit("Fallaron todas las búsquedas de esta corrida.")


if __name__ == "__main__":
    main()
