import os
import re
import time
import json
import socket
import hashlib
import calendar
import datetime
from pathlib import Path
import httpx
import pytz
import requests
import urllib3.util.connection as urllib3_cn
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from pypdf import PdfReader, mult
from google import genai
from google.genai import types
from pydantic import BaseModel

# Forzar IPv4 en requests y urllib3
def _allowed_gai_family():
    return socket.AF_INET

urllib3_cn.allowed_gai_family = _allowed_gai_family

ZONA_HORARIA = pytz.timezone("Europe/Madrid")
BASE_DIR = Path(__file__).resolve().parent
MENUS_DIR = BASE_DIR / "menus"
MENUS_DIR.mkdir(exist_ok=True)

URL_COLEGIO = "https://www.educa2.madrid.org/web/centro.cp.elraso.moralzarzal/menu-comedor-mensual"
ARCHIVO_JSON_ELRASO = MENUS_DIR / "elraso.json"
ARCHIVO_PDF_ELRASO = MENUS_DIR / "elraso.pdf"

ARCHIVO_JSON_LOSCANOS = MENUS_DIR / "loscanos.json"
ARCHIVO_PDF_LOSCANOS = MENUS_DIR / "loscanos.pdf"

MESES_REGEX = re.compile(r"^(ENE|FEB|MAR|ABR|MAY|JUN|JUL|AGO|SEP|OCT|NOV|DIC)\s+20\d{2}$", re.IGNORECASE)
MODELOS_ACTIVOS = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3.6-flash"]

MESES_MAP = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4,
    "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}
MESES_INV = {v: k.capitalize() for k, v in MESES_MAP.items()}

BANCO_CENAS = {
    "legumbres": [
        ("Crema de calabacín y tostadas con queso fresco", "Ligera y digestiva tras comer legumbres al mediodía.", "https://www.directoalpaladar.com/recetas-de-sopas-y-cremas/crema-calabacin-receta-facil"),
        ("Revuelto de champiñones y espárragos verdes", "Proteína suave con verdura de rápida digestión.", "https://www.directoalpaladar.com/recetas-de-huevos-y-tortillas/revuelto-esparragos-trigueros-champinones"),
        ("Ensalada templada de tomate, aguacate y mozzarella", "Cena fresca en 10 minutos sin sobrecargar el estómago.", "https://www.directoalpaladar.com/recetas-de-ensaladas/ensalada-caprese-aguacate-receta"),
    ],
    "pasta_arroz": [
        ("Tortilla francesa con espinacas y tomatitos cherry", "Aporta proteína tras los hidratos del mediodía.", "https://www.directoalpaladar.com/recetas-de-huevos-y-tortillas/tortilla-espinacas-receta-saludable"),
        ("Salteado de brócoli, zanahoria y dados de tofu", "Verdura crujiente y proteína vegetal en 15 minutos.", "https://www.directoalpaladar.com/recetas-vegetarianas/salteado-tofu-verduras-salsa-soja"),
        ("Pisto rápido de verduras con huevo poché", "Compensa con hortalizas el arroz o pasta de la comida.", "https://www.directoalpaladar.com/recetas-de-legumbres-y-verduras/pisto-manchego-tradicional-receta"),
    ],
    "verdura_patata": [
        ("Tostas de hummus con pepino y semillas de sésamo", "Completa la proteína vegetal del día en 5 minutos.", "https://www.directoalpaladar.com/recetas-de-aperitivos/hummus-garbanzos-receta-facil"),
        ("Quesadillas integrales de alubias negras y maíz", "Cena completa, saciante y lista en 12 minutos.", "https://www.directoalpaladar.com/recetas-vegetarianas/quesadillas-frijoles-negros-queso-receta"),
        ("Sopa de fideos finos con huevo cocido y zanahoria", "Reconfortante y completa tras un mediodía ligero.", "https://www.directoalpaladar.com/recetas-de-sopas-y-cremas/sopa-fideos-verduras-receta"),
    ],
}

class DiaMenuBasico(BaseModel):
    fecha: str
    primero: str
    segundo: str
    postre: str

class MenuMensualBasico(BaseModel):
    mes: str
    dias: list[DiaMenuBasico]

def elegir_cena_equilibrada(primero: str, segundo: str, indice: int) -> tuple[str, str, str]:
    texto = f"{primero} {segundo}".lower()
    if any(k in texto for k in ["lenteja", "garbanzo", "alubia", "judía", "judia", "guisante"]):
        grupo = BANCO_CENAS["legumbres"]
    elif any(k in texto for k in ["macarron", "espagueti", "pasta", "arroz", "paella", "fideo", "espiral"]):
        grupo = BANCO_CENAS["pasta_arroz"]
    else:
        grupo = BANCO_CENAS["verdura_patata"]
    return grupo[indice % len(grupo)]

def buscar_url_pdf() -> str | None:
    headers = {"User-Agent": "Mozilla/5.0"}
    resp = requests.get(URL_COLEGIO, headers=headers, timeout=12)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    enlaces_mes = []
    for a in soup.find_all("a", href=True):
        texto = a.get_text(" ", strip=True)
        if MESES_REGEX.match(texto):
            enlaces_mes.append((texto, urljoin(URL_COLEGIO, a["href"])))

    if not enlaces_mes:
        return None

    for texto, url in reversed(enlaces_mes):
        if "desayuno" not in url.lower():
            return url

    return enlaces_mes[-1][1]

def calcular_hash(contenido: bytes) -> str:
    return hashlib.sha256(contenido).hexdigest()

def detectar_mes_y_anio(texto_completo: str) -> tuple[int, int]:
    match = re.search(
        r"\b(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)\b[\s/\-de]*?(20\d{2})",
        texto_completo,
        re.IGNORECASE,
    )
    if match:
        mes = MESES_MAP[match.group(1).lower()]
        anio = int(match.group(2))
        return mes, anio
    hoy = datetime.date.today()
    return hoy.month, hoy.year

def formatear_error_gemini(errores_por_modelo: list[tuple[str, str, float]]) -> str:
    """Construye un informe detallado de errores y calcula la hora exacta de reinicio si hay 429."""
    ahora = datetime.datetime.now(ZONA_HORARIA)
    segundos_espera_min: float | None = None
    lineas_detalle = []

    for modelo, err_txt, duracion in errores_por_modelo:
        # Extraer segundos de espera desde retryDelay ('39790s') o 'Please retry in 11h3m10s'
        m_sec = re.search(r"retryDelay['\"]?:\s*['\"]?(\d+(?:\.\d+)?)s", err_txt)
        if m_sec:
            segs = float(m_sec.group(1))
            if segundos_espera_min is None or segs < segundos_espera_min:
                segundos_espera_min = segs
        else:
            m_hms = re.search(r"Please retry in\s*(?:(\d+)h)?(?:(\d+)m)?(\d+(?:\.\d+)?)s", err_txt)
            if m_hms:
                h = int(m_hms.group(1) or 0)
                m = int(m_hms.group(2) or 0)
                s = float(m_hms.group(3) or 0)
                segs = h * 3600 + m * 60 + s
                if segundos_espera_min is None or segs < segundos_espera_min:
                    segundos_espera_min = segs

        # Extraer motivo limpio de la API
        m_msg = re.search(r"['\"]message['\"]:\s*['\"]([^'\"]+)['\"]", err_txt)
        if m_msg:
            motivo = m_msg.group(1).split("\\n")[0]
        else:
            motivo = err_txt.splitlines()[0][:180]

        lineas_detalle.append(f"• {modelo} ({duracion:.1f}s): {motivo}")

    bloque_reintento = ""
    if segundos_espera_min is not None:
        hora_disponible = ahora + datetime.timedelta(seconds=segundos_espera_min)
        horas_rest = int(segundos_espera_min // 3600)
        mins_rest = int((segundos_espera_min % 3600) // 60)
        segs_rest = int(segundos_espera_min % 60)

        partes_tiempo = []
        if horas_rest:
            partes_tiempo.append(f"{horas_rest}h")
        if mins_rest:
            partes_tiempo.append(f"{mins_rest}m")
        if not horas_rest:
            partes_tiempo.append(f"{segs_rest}s")

        dia_txt = "hoy" if hora_disponible.date() == ahora.date() else f"mañana ({hora_disponible.strftime('%d/%m')})"
        bloque_reintento = (
            f"\n⏳ Cuota/tiempo excedido. Podrás volver a intentarlo {dia_txt} a las "
            f"{hora_disponible.strftime('%H:%M:%S')} (dentro de {' '.join(partes_tiempo)}).\n"
        )

    return (
        "No se pudo completar el análisis con la IA.\n"
        f"{bloque_reintento}\n"
        "Detalle por modelo:\n" + "\n".join(lineas_detalle)
    )

# ==========================================
# 1. PARSER GEOMÉTRICO LOCAL (LOS CAÑOS)
# ==========================================

def extraer_fragmentos_visuales(page) -> tuple[list[tuple[float, float, str]], float, float]:
    w_raw = float(page.mediabox.width)
    h_raw = float(page.mediabox.height)
    rot = (page.rotation or 0) % 360

    fragmentos = []
    def visitor(text, cm, tm, font_dict, font_size):
        t = re.sub(r"\s+", " ", text).strip()
        if not t:
            return
        m = mult(tm, cm)
        rx, ry = float(m[4]), float(m[5])

        if rot == 90:
            vx, vy = ry, w_raw - rx
        elif rot == 180:
            vx, vy = w_raw - rx, h_raw - ry
        elif rot == 270:
            vx, vy = h_raw - ry, rx
        else:
            vx, vy = rx, ry

        fragmentos.append((vx, vy, t))

    page.extract_text(visitor_text=visitor)
    if rot in (90, 270):
        return fragmentos, h_raw, w_raw
    return fragmentos, w_raw, h_raw

def kmeans_1d(valores: list[float], k: int = 5) -> list[float]:
    vals = sorted(valores)
    if len(vals) <= k:
        return vals
    min_v, max_v = vals[0], vals[-1]
    centros = [min_v + (i + 0.5) * (max_v - min_v) / k for i in range(k)]
    for _ in range(25):
        grupos = [[] for _ in range(k)]
        for v in vals:
            idx = min(range(k), key=lambda i: abs(v - centros[i]))
            grupos[idx].append(v)
        nuevos = [sum(grupos[i]) / len(grupos[i]) if grupos[i] else centros[i] for i in range(k)]
        if max(abs(a - b) for a, b in zip(centros, nuevos)) < 0.1:
            break
        centros = nuevos
    return sorted(centros)

def parsear_calendario_local(page, mes: int, anio: int) -> list[dict]:
    fragmentos, ancho, alto = extraer_fragmentos_visuales(page)

    semanas_mes = [sem[:5] for sem in calendar.monthcalendar(anio, mes) if any(d != 0 for d in sem[:5])]
    num_semanas = len(semanas_mes)

    dia_a_celda: dict[int, tuple[int, int]] = {}
    for fila_idx, sem in enumerate(semanas_mes):
        for col_idx, dia_num in enumerate(sem):
            if dia_num != 0:
                dia_a_celda[dia_num] = (fila_idx, col_idx)

    dias_cabecera = {"lunes": 0, "martes": 1, "miércoles": 2, "miercoles": 2, "jueves": 3, "viernes": 4}
    y_cabeceras = [y for _, y, t in fragmentos if t.lower().strip() in dias_cabecera]
    y_techo_tabla = (min(y_cabeceras) - 4.0) if y_cabeceras else (alto * 0.85)

    ys_pie = [
        y for _, y, t in fragmentos
        if any(k in t.lower() for k in ["este menú ha sido", "utilizamos para", "918729230", "enasui, s.l.", "reglamento (ue)"])
    ]
    y_limite_pie = (max(ys_pie) + 3.0) if ys_pie else (alto * 0.14)

    textos_tabla = [(x, y, t) for x, y, t in fragmentos if y_limite_pie < y < y_techo_tabla]
    if not textos_tabla:
        return []

    xs_platos = [
        x for x, y, t in textos_tabla
        if not re.fullmatch(r"[-\s]*(D[íi]a)?\s*\d{0,2}[-\s]*", t, re.IGNORECASE)
        and not re.match(r"^(Kcal|Prot|Lip|HC):", t, re.IGNORECASE)
    ]
    centros_col = kmeans_1d(xs_platos, 5)
    if len(centros_col) < 5 or min(centros_col[i+1] - centros_col[i] for i in range(4)) < 45.0:
        min_x, max_x = min(xs_platos), max(xs_platos)
        centros_col = [min_x + i * (max_x - min_x) / 4.0 for i in range(5)]

    ys_platos = [
        y for x, y, t in textos_tabla
        if not re.fullmatch(r"[-\s]*(D[íi]a)?\s*\d{0,2}[-\s]*", t, re.IGNORECASE)
    ]
    centros_fila = sorted(kmeans_1d(ys_platos, num_semanas), reverse=True)

    celdas: dict[int, list[tuple[float, float, str]]] = {d: [] for d in dia_a_celda}

    for x, y, t in textos_tabla:
        if re.fullmatch(r"[-\s]*(D[íi]a)?\s*\d{0,2}[-\s]*", t, re.IGNORECASE):
            continue
        if t.lower() in dias_cabecera:
            continue

        c_elegida = min(range(5), key=lambda c: abs(centros_col[c] - x))
        f_elegida = min(range(num_semanas), key=lambda f: abs(centros_fila[f] - y))

        dia_num = semanas_mes[f_elegida][c_elegida]
        if dia_num != 0:
            celdas[dia_num].append((x, y, t))

    dias_extraidos = []
    for dia_num, items in sorted(celdas.items()):
        if not items:
            continue

        fecha_dt = datetime.date(anio, mes, dia_num)
        items.sort(key=lambda it: (-round(it[1], 1), it[0]))

        lineas = []
        for x, y, t in items:
            if lineas and abs(lineas[-1][0] - y) < 1.5:
                lineas[-1] = (lineas[-1][0], f"{lineas[-1][1]} {t}")
            else:
                lineas.append((y, t))

        limpias = []
        es_festivo = False
        for _, linea in lineas:
            upper = linea.upper()
            if any(k in upper for k in ["CERRADO", "FESTIVIDAD", "ALMUDENA", "NO LECTIVO", "VACACIONES"]):
                es_festivo = True
                break
            if re.search(r"(Kcal|Prot|Lip|HC|Departamento|Enasui|Reglamento|alérgenos|Agricultura|Neurosaludables|Certificaciones|Concienciados|Estándar|Utilizamos|teléfono|918729230|página WEB|elaboración|2610104|COAPRA|IVAC|GLUTEN|Alimentos de|Responsable)", linea, re.IGNORECASE):
                continue
            linea_clean = re.sub(r"^[\.\*\-\•\s]+", "", linea).strip()
            if len(linea_clean) > 2:
                limpias.append(linea_clean)

        if es_festivo or not limpias:
            continue

        postre = "Fruta de temporada"
        platos = []
        for l in limpias:
            if any(p in l.lower() for p in ["fruta", "yogur", "natillas", "flan", "lácteo", "lacteo"]):
                postre = l
            else:
                platos.append(l)

        platos_unidos = []
        for p in platos:
            if platos_unidos and (platos_unidos[-1].endswith(("y", "con", "de", "al", "a la", "y pimenton", "y pimentón")) or p[0].islower()):
                platos_unidos[-1] = f"{platos_unidos[-1]} {p}"
            else:
                platos_unidos.append(p)

        primero = platos_unidos[0] if len(platos_unidos) >= 1 else "Primer plato vegetariano"
        segundo = " · ".join(platos_unidos[1:]) if len(platos_unidos) >= 2 else "Guarnición vegetal"

        dias_extraidos.append({
            "fecha": fecha_dt.strftime("%Y-%m-%d"),
            "primero": primero,
            "segundo": segundo,
            "postre": postre,
        })

    return dias_extraidos

# ==========================================
# 2. PARSER CON IA LIGERA Y SIN REINTENTOS LENTOS (CEIP EL RASO)
# ==========================================

def extraer_texto_elraso(ruta_pdf: Path) -> str:
    reader = PdfReader(str(ruta_pdf))
    paginas = []
    for i, page in enumerate(reader.pages, start=1):
        texto = page.extract_text() or ""
        if texto.strip():
            paginas.append(f"--- PÁGINA {i} ---\n{texto}")
    veg = [p for p in paginas if "vegetarian" in p.lower()]
    return "\n\n".join(veg if veg else paginas)

def procesar_elraso_con_ia(ruta_pdf: Path, nuevo_hash: str, nombre_centro: str, url_origen: str) -> dict:
    texto_pdf = extraer_texto_elraso(ruta_pdf)

    # Forzar IPv4 en httpx (local_address="0.0.0.0") y 1 solo intento por modelo para evitar esperas de minutos en RPi
    http_client_ipv4 = httpx.Client(
        transport=httpx.HTTPTransport(local_address="0.0.0.0"),
        timeout=httpx.Timeout(12.0, connect=5.0),
    )
    client = genai.Client(
        http_options=types.HttpOptions(
            timeout=12_000,
            httpx_client=http_client_ipv4,
            retry_options=types.HttpRetryOptions(attempts=1),
        )
    )

    prompt = (
        f"Extrae el menú escolar mensual de '{nombre_centro}'. "
        "Si hay varias dietas/alergias, extrae ÚNICAMENTE el menú OVOLACTOVEGETARIANO o VEGETARIANO. "
        "Devuelve mes y cada día lectivo con fecha (YYYY-MM-DD), primero, segundo y postre limpios."
    )

    if len(texto_pdf.strip()) > 100:
        print(f"[{nombre_centro}] Enviando texto compacto a IA ({len(texto_pdf)} chars)...")
        contenido = [prompt, texto_pdf]
    else:
        print(f"[{nombre_centro}] PDF sin texto extraíble, enviando bytes...")
        parte_pdf = types.Part.from_bytes(data=ruta_pdf.read_bytes(), mime_type="application/pdf")
        contenido = [parte_pdf, prompt]

    config_rapida = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=MenuMensualBasico,
        temperature=0.1,
        thinking_config=types.ThinkingConfig(thinking_budget=0),
    )

    texto_json = None
    errores_registrados: list[tuple[str, str, float]] = []

    try:
        for modelo in MODELOS_ACTIVOS:
            inicio = time.time()
            try:
                print(f"Analizando {nombre_centro} con {modelo}...")
                response = client.models.generate_content(
                    model=modelo,
                    contents=contenido,
                    config=config_rapida,
                )
                print(f"✓ Completado con {modelo} en {time.time() - inicio:.1f}s")
                texto_json = response.text
                break
            except Exception as e:
                duracion = time.time() - inicio
                err_str = f"{type(e).__name__}: {e}"
                print(f"↳ {modelo} falló tras {duracion:.1f}s ({err_str[:140]}), saltando...")
                errores_registrados.append((modelo, err_str, duracion))
    finally:
        http_client_ipv4.close()

    if not texto_json:
        raise RuntimeError(formatear_error_gemini(errores_registrados))

    datos_base = json.loads(texto_json)
    dias_completos = []
    for idx, d in enumerate(datos_base.get("dias", [])):
        titulo, detalle, url = elegir_cena_equilibrada(d["primero"], d["segundo"], idx)
        dias_completos.append({
            "fecha": d["fecha"],
            "primero": d["primero"],
            "segundo": d["segundo"],
            "postre": d["postre"],
            "cena_titulo": titulo,
            "cena_detalle": detalle,
            "receta_url": url,
        })

    return {
        "mes": datos_base.get("mes", ""),
        "centro": nombre_centro,
        "hash_pdf": nuevo_hash,
        "url_origen": url_origen,
        "dias": dias_completos,
    }

# ==========================================
# 3. PUNTO DE ENTRADA UNIFICADO
# ==========================================

def procesar_pdf_a_json(ruta_pdf: Path, ruta_json: Path, nombre_centro: str, url_origen: str = "Subido manualmente por Telegram") -> dict:
    contenido_bytes = ruta_pdf.read_bytes()
    nuevo_hash = calcular_hash(contenido_bytes)

    if "raso" in nombre_centro.lower():
        resultado = procesar_elraso_con_ia(ruta_pdf, nuevo_hash, nombre_centro, url_origen)
        with open(ruta_json, "w", encoding="utf-8") as f:
            json.dump(resultado, f, ensure_ascii=False, indent=2)
        print(f"[{nombre_centro}] Menú actualizado con IA: {resultado.get('mes')} ({len(resultado.get('dias', []))} días).")
        return resultado

    reader = PdfReader(str(ruta_pdf))
    textos_paginas = [(i, p, p.extract_text() or "") for i, p in enumerate(reader.pages)]
    todo_texto = "\n".join(t for _, _, t in textos_paginas)
    mes, anio = detectar_mes_y_anio(todo_texto)

    pagina_objetivo = reader.pages[0]
    for _, page, txt in textos_paginas:
        if "ovolactovegetariano" in txt.lower() or "vegetariano" in txt.lower():
            pagina_objetivo = page
            break

    dias_base = parsear_calendario_local(pagina_objetivo, mes, anio)
    if not dias_base:
        raise ValueError("No se pudieron detectar celdas de días en el PDF.")

    dias_completos = []
    for idx, d in enumerate(dias_base):
        titulo, detalle, url = elegir_cena_equilibrada(d["primero"], d["segundo"], idx)
        dias_completos.append({
            "fecha": d["fecha"],
            "primero": d["primero"],
            "segundo": d["segundo"],
            "postre": d["postre"],
            "cena_titulo": titulo,
            "cena_detalle": detalle,
            "receta_url": url,
        })

    mes_nombre = f"{MESES_INV[mes]} {anio}"
    resultado = {
        "mes": mes_nombre,
        "centro": nombre_centro,
        "hash_pdf": nuevo_hash,
        "url_origen": url_origen,
        "dias": dias_completos,
    }

    with open(ruta_json, "w", encoding="utf-8") as f:
        json.dump(resultado, f, ensure_ascii=False, indent=2)

    print(f"[{nombre_centro}] Menú procesado localmente: {mes_nombre} ({len(dias_completos)} días).")
    return resultado

def actualizar_menu_si_procede() -> bool:
    t0 = time.time()
    url_pdf = buscar_url_pdf()
    if not url_pdf:
        print("No se encontró ningún enlace de mes en la web.")
        return False

    resp_pdf = requests.get(url_pdf, timeout=12)
    resp_pdf.raise_for_status()
    nuevo_hash = calcular_hash(resp_pdf.content)

    if ARCHIVO_JSON_ELRASO.exists():
        with open(ARCHIVO_JSON_ELRASO, "r", encoding="utf-8") as f:
            datos_actuales = json.load(f)
            if datos_actuales.get("hash_pdf") == nuevo_hash:
                print(f"El menú de El Raso no ha cambiado ({time.time() - t0:.1f}s).")
                return False

    with open(ARCHIVO_PDF_ELRASO, "wb") as f:
        f.write(resp_pdf.content)

    procesar_pdf_a_json(ARCHIVO_PDF_ELRASO, ARCHIVO_JSON_ELRASO, "CEIP El Raso", url_pdf)
    print(f"Proceso total completado en {time.time() - t0:.1f}s.")
    return True

if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    if ARCHIVO_JSON_ELRASO.exists():
        ARCHIVO_JSON_ELRASO.unlink()
    actualizar_menu_si_procede()
