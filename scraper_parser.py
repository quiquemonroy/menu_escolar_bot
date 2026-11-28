import os
import re
import time
import json
import hashlib
from pathlib import Path
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from pypdf import PdfReader
from google import genai
from google.genai import types
from google.genai.errors import ServerError, ClientError
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
URL_COLEGIO = "https://www.educa2.madrid.org/web/centro.cp.elraso.moralzarzal/menu-comedor-mensual"
ARCHIVO_JSON = BASE_DIR / "menu_actual.json"
ARCHIVO_PDF = BASE_DIR / "ultimo_menu.pdf"

MESES_REGEX = re.compile(r"^(ENE|FEB|MAR|ABR|MAY|JUN|JUL|AGO|SEP|OCT|NOV|DIC)\s+20\d{2}$", re.IGNORECASE)
# Empezamos por los modelos más rápidos y menos saturados
MODELOS_CANDIDATOS = ["gemini-3.8-flash-lite", "gemini-3.8-flash", "gemini-3.0-flash"]

class DiaMenu(BaseModel):
    fecha: str
    primero: str
    segundo: str
    postre: str
    cena_titulo: str
    cena_detalle: str
    receta_url: str

class MenuMensual(BaseModel):
    mes: str
    dias: list[DiaMenu]

def buscar_url_pdf() -> str | None:
    headers = {"User-Agent": "Mozilla/5.0"}
    resp = requests.get(URL_COLEGIO, headers=headers, timeout=15)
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

def extraer_texto_pdf(ruta_pdf: Path) -> str:
    reader = PdfReader(str(ruta_pdf))
    paginas = []
    for i, page in enumerate(reader.pages, start=1):
        texto = page.extract_text() or ""
        paginas.append(f"--- PÁGINA {i} ---\n{texto}")
    return "\n\n".join(paginas)

def generar_con_rotacion(client: genai.Client, contenido_prompt: list) -> str:
    rondas_espera = [0, 15, 45]  # Primera pasada inmediata entre todos los modelos

    for ronda, pausa_ronda in enumerate(rondas_espera, start=1):
        if pausa_ronda > 0:
            print(f"Todos los modelos saturados. Esperando {pausa_ronda}s antes de la ronda {ronda}...")
            time.sleep(pausa_ronda)

        for modelo in MODELOS_CANDIDATOS:
            try:
                print(f"Probando con {modelo} (ronda {ronda}/{len(rondas_espera)})...")
                response = client.models.generate_content(
                    model=modelo,
                    contents=contenido_prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=MenuMensual,
                        temperature=0.2,
                    ),
                )
                return response.text
            except (ServerError, ClientError) as e:
                codigo = getattr(e, "code", None)
                if codigo in (503, 500, 429, 404):
                    print(f"↳ {modelo} no disponible ({codigo}), saltando al siguiente modelo...")
                    time.sleep(2)
                    continue
                raise

    raise RuntimeError("No se pudo procesar el menú tras probar todos los modelos disponibles.")

def actualizar_menu_si_procede() -> bool:
    url_pdf = buscar_url_pdf()
    if not url_pdf:
        print("No se encontró ningún enlace de mes en la web.")
        return False

    resp_pdf = requests.get(url_pdf, timeout=20)
    resp_pdf.raise_for_status()
    nuevo_hash = calcular_hash(resp_pdf.content)

    if ARCHIVO_JSON.exists():
        with open(ARCHIVO_JSON, "r", encoding="utf-8") as f:
            datos_actuales = json.load(f)
            if datos_actuales.get("hash_pdf") == nuevo_hash:
                print("El menú no ha cambiado.")
                return False

    with open(ARCHIVO_PDF, "wb") as f:
        f.write(resp_pdf.content)

    texto_pdf = extraer_texto_pdf(ARCHIVO_PDF)
    client = genai.Client()

    prompt = (
        "Analiza el texto extraído de este menú escolar mensual (incluye varias hojas de alergias y dietas especiales). "
        "Localiza específicamente la sección correspondiente al menú OVOLACTOVEGETARIANO o VEGETARIANO. "
        "Extrae únicamente los días lectivos de ese menú vegetariano. Para cada día:\n"
        "1. fecha: fecha exacta en formato YYYY-MM-DD.\n"
        "2. primero: primer plato del menú vegetariano.\n"
        "3. segundo: segundo plato con guarnición.\n"
        "4. postre: postre del día.\n"
        "5. cena_titulo: nombre corto de una cena vegetariana sencilla.\n"
        "6. cena_detalle: breve explicación de 1-2 líneas sobre cómo prepararla en menos de 20 min y por qué equilibra la comida.\n"
        "7. receta_url: enlace directo a una receta vegetariana sencilla en español."
    )

    # Si el PDF es un escaneo sin capa de texto, enviamos el archivo; si tiene texto, enviamos solo el texto
    if len(texto_pdf.strip()) > 200:
        contenido = [prompt, f"CONTENIDO DEL PDF:\n{texto_pdf}"]
    else:
        archivo_subido = client.files.upload(file=str(ARCHIVO_PDF))
        contenido = [archivo_subido, prompt]

    texto_json = generar_con_rotacion(client, contenido)
    resultado = json.loads(texto_json)
    resultado["hash_pdf"] = nuevo_hash
    resultado["url_origen"] = url_pdf

    with open(ARCHIVO_JSON, "w", encoding="utf-8") as f:
        json.dump(resultado, f, ensure_ascii=False, indent=2)

    print(f"Menú actualizado correctamente ({resultado.get('mes')}).")
    return True

if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    actualizar_menu_si_procede()
