import os
import re
import time
import json
import socket
import hashlib
import calendar
import datetime
from pathlib import Path
import pytz
import requests
import urllib3.util.connection as urllib3_cn
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from pypdf import PdfReader, mult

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

def normalizar_capitalizacion(texto: str) -> str:
    if not texto:
        return texto
    partes = []
    for sub in texto.split("·"):
        s = sub.strip()
        if not s:
            continue
        s = s[0].upper() + s[1:].lower()
        s = re.sub(r"\beco\b", "ECO", s)
        partes.append(s)
    return " · ".join(partes)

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

def limpiar_celda_bilingue(lineas_raw: list[str]) -> list[str]:
    """Une el bloque de texto de una celda, elimina la traducción tras '/' y limpia alérgenos y PAN."""
    texto_celda = " ".join(lineas_raw)
    # Eliminar códigos de alérgenos entre paréntesis: (1T), (12), (1,6T,10T,11T)
    texto_celda = re.sub(r"\([0-9T,\s]+\)", "", texto_celda)
    trozos = texto_celda.split("/")
    limpias = []
    for idx, trozo in enumerate(trozos):
        t = trozo.strip()
        if idx > 0:
            # Ignorar el trozo final de "- PAN/Bread" o "- PAN INTEGRAL/Whole wheat bread"
            if re.match(r"^(Bread|Whole\s+wheat\s+bread)\b", t, re.IGNORECASE):
                continue
            m_mayus = re.search(r"([A-ZÁÉÍÓÚÑ]{3,}(?:\s+[A-ZÁÉÍÓÚÑ0-9\(\),\-\.]+)*)", t)
            if m_mayus:
                t = t[m_mayus.start():].strip()
            else:
                continue
        # Quitar sufijos "- PAN" o "- PAN INTEGRAL"
        t = re.sub(r"\s*-\s*PAN(\s+INTEGRAL)?\s*$", "", t, flags=re.IGNORECASE)
        t = re.sub(r"^[\.\*\-\•\s]+", "", t).strip()
        if not t or re.fullmatch(r"PAN(\s+INTEGRAL)?", t, re.IGNORECASE):
            continue
        # Si tras un paréntesis descriptivo empieza otro plato en MAYÚSCULAS (ej: "...y pimiento) TORTILLA FRANCESA"), dividirlo
        subpartes = re.split(r"(?<=\))\s+(?=[A-ZÁÉÍÓÚÑ]{3,})", t)
        for sp_item in subpartes:
            sp_clean = sp_item.strip()
            if len(sp_clean) > 2:
                limpias.append(sp_clean)
    return limpias

def parsear_calendario_local(page, mes: int, anio: int) -> list[dict]:
    fragmentos, ancho, alto = extraer_fragmentos_visuales(page)

    semanas_mes = [sem[:5] for sem in calendar.monthcalendar(anio, mes) if any(d != 0 for d in sem[:5])]
    num_semanas = len(semanas_mes)

    dia_a_celda: dict[int, tuple[int, int]] = {}
    for fila_idx, sem in enumerate(semanas_mes):
        for col_idx, dia_num in enumerate(sem):
            if dia_num != 0:
                dia_a_celda[dia_num] = (fila_idx, col_idx)

    # 1. Techo de la tabla (cabecera LUNES..VIERNES)
    dias_cabecera_palabras = {"lunes", "martes", "miércoles", "miercoles", "jueves", "viernes"}
    y_cabeceras = [
        y for _, y, t in fragmentos
        if t.split("/")[0].lower().strip() in dias_cabecera_palabras
    ]
    y_techo_tabla = (min(y_cabeceras) - 4.0) if y_cabeceras else (alto * 0.88)

    # 2. Pie legal
    ys_pie = [
        y for _, y, t in fragmentos
        if any(k in t.lower() for k in [
            "este menú ha sido", "utilizamos para", "918729230",
            "enasui, s.l.", "reglamento (ue)", "la fruta podrá variar"
        ])
    ]
    y_limite_pie = (max(ys_pie) + 2.0) if ys_pie else (alto * 0.05)

    # 3. Columnas X usando las 5 cabeceras (o K-means sobre textos)
    anclas_col: dict[int, list[float]] = {c: [] for c in range(5)}
    mapa_dias = {"lunes": 0, "martes": 1, "miércoles": 2, "miercoles": 2, "jueves": 3, "viernes": 4}
    for x, y, t in fragmentos:
        base_dia = t.split("/")[0].lower().strip()
        if base_dia in mapa_dias:
            anclas_col[mapa_dias[base_dia]].append(x)

    if all(anclas_col[c] for c in range(5)):
        centros_col = [sum(anclas_col[c]) / len(anclas_col[c]) for c in range(5)]
    else:
        xs_platos = [
            x for x, y, t in fragmentos
            if y_limite_pie < y < y_techo_tabla
            and not re.fullmatch(r"[-\s]*(D[íi]a)?\s*\d{0,2}[-\s]*", t, re.IGNORECASE)
        ]
        centros_col = kmeans_1d(xs_platos, 5)
        if len(centros_col) < 5 or min(centros_col[i+1] - centros_col[i] for i in range(4)) < 45.0:
            min_x, max_x = min(xs_platos), max(xs_platos)
            centros_col = [min_x + i * (max_x - min_x) / 4.0 for i in range(5)]

    limites_x = [(centros_col[i] + centros_col[i + 1]) / 2.0 for i in range(4)]

    # 4. Filas Y exactas usando las barras de "Kcal" (borde inferior de cada semana en El Raso)
    ys_kcal = sorted(
        {round(y, 1) for _, y, t in fragmentos if re.search(r"\bKcal\b", t, re.IGNORECASE) and y_limite_pie < y < y_techo_tabla},
        reverse=True,
    )
    # Agrupar ys_kcal cercanas (< 5pt)
    barras_kcal = []
    for yk in ys_kcal:
        if not barras_kcal or abs(barras_kcal[-1] - yk) > 8.0:
            barras_kcal.append(yk)

    if len(barras_kcal) >= num_semanas:
        # Cada barra_kcal[f] marca el suelo de la semana f; subimos 3pt para cortar justo encima de esa barra
        limites_y = [barras_kcal[f] + 3.0 for f in range(num_semanas - 1)]
    else:
        # Fallback para Los Caños (que usa "- Día X -" en la parte superior de cada celda)
        anclas_fila: dict[int, list[float]] = {f: [] for f in range(num_semanas)}
        for x, y, t in fragmentos:
            if not (y_limite_pie < y < y_techo_tabla):
                continue
            m = re.search(r"D[íi]a\s*(\d{1,2})", t, re.IGNORECASE)
            if not m and re.fullmatch(r"[-\s]*(\d{1,2})[-\s]*", t):
                m = re.search(r"(\d{1,2})", t)
            if m:
                d = int(m.group(1))
                if d in dia_a_celda:
                    f_idx, _ = dia_a_celda[d]
                    anclas_fila[f_idx].append(y)

        ys_platos = [
            y for x, y, t in fragmentos
            if y_limite_pie < y < y_techo_tabla
            and not re.fullmatch(r"[-\s]*(D[íi]a)?\s*\d{0,2}[-\s]*", t, re.IGNORECASE)
        ]
        centros_fila = sorted(kmeans_1d(ys_platos, num_semanas), reverse=True)
        limites_y = [(centros_fila[f] + centros_fila[f + 1]) / 2.0 for f in range(num_semanas - 1)]

    # 5. Asignar fragmentos a su celda (fila, col)
    celdas: dict[int, list[tuple[float, float, str]]] = {d: [] for d in dia_a_celda}

    for x, y, t in fragmentos:
        if y >= y_techo_tabla or y <= y_limite_pie:
            continue
        if re.fullmatch(r"[-\s]*(D[íi]a)?(?:\s*\d{1,2})+[-\s]*", t, re.IGNORECASE):
            continue
        if t.split("/")[0].lower().strip() in dias_cabecera_palabras:
            continue
        if len(t) == 1:
            continue

        c_elegida = 0
        while c_elegida < 4 and x > limites_x[c_elegida]:
            c_elegida += 1

        f_elegida = 0
        while f_elegida < num_semanas - 1 and y < limites_y[f_elegida]:
            f_elegida += 1

        dia_num = semanas_mes[f_elegida][c_elegida]
        if dia_num != 0:
            celdas[dia_num].append((x, y, t))

    # 6. Limpiar y estructurar cada día
    dias_extraidos = []
    for dia_num, items in sorted(celdas.items()):
        if not items:
            continue

        fecha_dt = datetime.date(anio, mes, dia_num)
        items.sort(key=lambda it: (-round(it[1], 1), it[0]))

        lineas = []
        for x, y, t in items:
            if lineas and abs(lineas[-1][0] - y) < 1.8:
                lineas[-1] = (lineas[-1][0], f"{lineas[-1][1]} {t}")
            else:
                lineas.append((y, t))

        filtradas = []
        es_festivo = False
        tiene_slash = False
        for _, linea in lineas:
            upper = linea.upper()
            if any(k in upper for k in ["CERRADO", "FESTIVIDAD", "FESTIVO", "ALMUDENA", "NO LECTIVO", "VACACIONES", "FELICES FIESTAS"]):
                es_festivo = True
                break
            if re.search(r"(\bKcal\b|\bProt\b|\bLip\b|\bHC\b|\bAGS\b|Departamento|Enasui|Reglamento|alérgenos|Agricultura|Neurosaludables|Certificaciones|Concienciados|Estándar|Utilizamos|teléfono|918729230|página WEB|elaboración|2610104|COAPRA|IVAC|GLUTEN|Alimentos de|Responsable)", linea, re.IGNORECASE):
                continue
            if "/" in linea:
                tiene_slash = True
            filtradas.append(linea)

        if es_festivo or not filtradas:
            continue

        if tiene_slash:
            limpias = limpiar_celda_bilingue(filtradas)
        else:
            limpias = []
            for l in filtradas:
                lc = re.sub(r"^[\.\*\-\•\s]+", "", l).strip()
                if len(lc) > 2:
                    limpias.append(lc)

        if not limpias:
            continue

        postre = "Fruta de temporada"
        platos = []
        for l in limpias:
            if any(p in l.lower() for p in [
                "fruta", "yogur", "natillas", "flan", "lácteo", "lacteo",
                "mandarina", "plátano", "platano", "pera", "manzana", "naranja", "melón", "melon", "sandía", "sandia"
            ]):
                postre = l
            else:
                platos.append(l)

        platos_unidos = []
        for p in platos:
            if platos_unidos and (
                platos_unidos[-1].endswith(("y", "con", "de", "al", "a la", "sin", "y pimenton", "y pimentón"))
                or p[0].islower()
            ):
                platos_unidos[-1] = f"{platos_unidos[-1]} {p}"
            else:
                platos_unidos.append(p)

        primero = platos_unidos[0] if len(platos_unidos) >= 1 else "Primer plato vegetariano"
        segundo = " · ".join(platos_unidos[1:]) if len(platos_unidos) >= 2 else "Guarnición vegetal"

        dias_extraidos.append({
            "fecha": fecha_dt.strftime("%Y-%m-%d"),
            "primero": normalizar_capitalizacion(primero),
            "segundo": normalizar_capitalizacion(segundo),
            "postre": normalizar_capitalizacion(postre),
        })

    return dias_extraidos

def procesar_pdf_a_json(ruta_pdf: Path, ruta_json: Path, nombre_centro: str, url_origen: str = "Subido manualmente por Telegram") -> dict:
    contenido_bytes = ruta_pdf.read_bytes()
    nuevo_hash = calcular_hash(contenido_bytes)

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
    if ARCHIVO_PDF_ELRASO.exists() and not ARCHIVO_JSON_ELRASO.exists():
        procesar_pdf_a_json(ARCHIVO_PDF_ELRASO, ARCHIVO_JSON_ELRASO, "CEIP El Raso")
    actualizar_menu_si_procede()
    if ARCHIVO_JSON_ELRASO.exists():
        with open(ARCHIVO_JSON_ELRASO, "r", encoding="utf-8") as f:
            res = json.load(f)
        for d in res["dias"]:
            print(f"{d['fecha']}: {d['primero']} | {d['segundo']} | {d['postre']}")
