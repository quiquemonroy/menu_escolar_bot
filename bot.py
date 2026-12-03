import os
import re
import html
import json
import asyncio
import datetime
from pathlib import Path
import pytz
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,
    ContextTypes,
)
from scraper_parser import (
    actualizar_menu_si_procede,
    procesar_pdf_a_json,
    ARCHIVO_JSON_ELRASO,
    ARCHIVO_PDF_ELRASO,
    ARCHIVO_JSON_LOSCANOS,
    ARCHIVO_PDF_LOSCANOS,
)

load_dotenv()
TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID_DEFAULT = os.getenv("CHAT_ID")
BOT_PASSWORD = os.getenv("BOT_PASSWORD", "COMIDACOLES").strip()
ZONA_HORARIA = pytz.timezone("Europe/Madrid")

BASE_DIR = Path(__file__).resolve().parent
ARCHIVO_USUARIOS = BASE_DIR / "usuarios.json"

DIAS_SEMANA = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
MESES_NOMBRE = [
    "", "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"
]

COLEGIOS = {
    "elraso": {
        "nombre": "CEIP El Raso",
        "corto": "El Raso",
        "icono": "🏫",
        "json": ARCHIVO_JSON_ELRASO,
        "pdf": ARCHIVO_PDF_ELRASO,
    },
    "loscanos": {
        "nombre": "Los Caños",
        "corto": "Los Caños",
        "icono": "🎒",
        "json": ARCHIVO_JSON_LOSCANOS,
        "pdf": ARCHIVO_PDF_LOSCANOS,
    },
}

def fecha_bonita(fecha_iso: str) -> str:
    dt = datetime.date.fromisoformat(fecha_iso)
    dia_sem = DIAS_SEMANA[dt.weekday()]
    return f"{dia_sem}, {dt.day} de {MESES_NOMBRE[dt.month]}"

def esc(texto: str) -> str:
    return html.escape(str(texto or ""))

def obtener_nombre_usuario(update: Update) -> str:
    user = update.effective_user
    if not user:
        return "Usuario/a"
    nombre = user.full_name or user.first_name or "Usuario/a"
    if user.username:
        return f"{nombre} (@{user.username})"
    return nombre

def cargar_datos(cole_id: str) -> dict:
    ruta = COLEGIOS[cole_id]["json"]
    if not ruta.exists():
        return {}
    with open(ruta, "r", encoding="utf-8") as f:
        return json.load(f)

def cargar_usuarios() -> dict:
    if not ARCHIVO_USUARIOS.exists():
        inicial = {}
        if CHAT_ID_DEFAULT:
            inicial[str(CHAT_ID_DEFAULT)] = {
                "nombre": "Administrador/a",
                "hora": "15:30",
                "activo": True,
                "autorizado": True,
            }
            guardar_usuarios(inicial)
        return inicial
    with open(ARCHIVO_USUARIOS, "r", encoding="utf-8") as f:
        return json.load(f)

def guardar_usuarios(usuarios: dict) -> None:
    with open(ARCHIVO_USUARIOS, "w", encoding="utf-8") as f:
        json.dump(usuarios, f, ensure_ascii=False, indent=2)

def esta_autorizado(chat_id: str) -> bool:
    usuarios = cargar_usuarios()
    return chat_id in usuarios and usuarios[chat_id].get("autorizado", True)

def programar_aviso_usuario(job_queue, chat_id: int, hora_str: str | None) -> None:
    nombre_job = f"aviso_{chat_id}"
    for job in job_queue.get_jobs_by_name(nombre_job):
        job.schedule_removal()

    if not hora_str:
        return

    hora, minuto = map(int, hora_str.split(":"))
    job_queue.run_daily(
        tarea_envio_diario,
        time=datetime.time(hour=hora, minute=minuto, tzinfo=ZONA_HORARIA),
        days=(0, 1, 2, 3, 4),
        chat_id=chat_id,
        name=nombre_job,
    )

def construir_mensaje_dia(fecha_str: str, etiqueta: str = "") -> str | None:
    d_elraso = cargar_datos("elraso")
    d_loscanos = cargar_datos("loscanos")

    dia_1 = next((d for d in d_elraso.get("dias", []) if d["fecha"] == fecha_str), None)
    dia_2 = next((d for d in d_loscanos.get("dias", []) if d["fecha"] == fecha_str), None)

    if not dia_1 and not dia_2:
        return None

    cabecera = f"🌿 <b>MENÚS VEGETARIANOS{f' · {etiqueta}' if etiqueta else ''}</b>\n"
    fecha_txt = f"🗓️ <i>{fecha_bonita(fecha_str)}</i>\n"
    sep = "━━━━━━━━━━━━━━━━━━━━\n"

    bloques = []
    for cole_id, dia_obj in [("elraso", dia_1), ("loscanos", dia_2)]:
        if dia_obj:
            info = COLEGIOS[cole_id]
            bloques.append(
                f"{info['icono']} <b>{esc(info['nombre']).upper()}</b>\n"
                f"<blockquote>"
                f"🥣 <b>1º:</b> {esc(dia_obj['primero'])}\n"
                f"🥗 <b>2º:</b> {esc(dia_obj['segundo'])}\n"
                f"🍎 <b>Postre:</b> {esc(dia_obj['postre'])}"
                f"</blockquote>\n"
            )

    base_cena = dia_1 or dia_2
    bloque_cena = (
        "🌙 <b>PROPUESTA PARA LA CENA</b>\n"
        f"<blockquote>"
        f"🍳 <b>{esc(base_cena['cena_titulo'])}</b>\n"
        f"✨ <i>{esc(base_cena['cena_detalle'])}</i>\n\n"
        f"👩‍🍳 <a href=\"{esc(base_cena['receta_url'])}\">Ver receta paso a paso</a>"
        f"</blockquote>"
    )

    return f"{cabecera}{fecha_txt}{sep}{''.join(bloques)}{bloque_cena}"

def texto_ayuda() -> str:
    return (
        "❓ <b>CÓMO FUNCIONA ESTE BOT</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Gestiona los menús vegetarianos de <b>CEIP El Raso</b> y <b>Los Caños</b>:\n\n"
        "🏫 <b>1. CEIP El Raso (Automático):</b>\n"
        "<blockquote>"
        "Cada día a las <b>08:30</b> revisa la web de EducaMadrid y descarga automáticamente el PDF cuando cambia el mes."
        "</blockquote>\n"
        "🎒 <b>2. Los Caños (Subiendo PDF):</b>\n"
        "<blockquote>"
        "Envía o reenvía el archivo <b>.pdf</b> del menú directamente a este chat. El bot lo leerá solo, extraerá la variante vegetariana (o general) y lo guardará."
        "</blockquote>\n"
        "⏰ <b>Avisos y sesión:</b>\n"
        "<blockquote>"
        "• <b>☀️ Hoy / ⏭️ Mañana:</b> Muestra lo que han comido en ambos colegios ese día y una cena equilibrada.\n"
        "• <b>⏰ Configurar aviso:</b> Elige tu propia hora de notificación diaria (Lunes a Viernes).\n"
        "• <b>🚪 Cerrar sesión (/logout):</b> Borra tu registro y desactiva tus avisos."
        "</blockquote>"
    )

def teclado_principal() -> InlineKeyboardMarkup:
    botones = [
        [
            InlineKeyboardButton("☀️ Hoy", callback_data="hoy"),
            InlineKeyboardButton("⏭️ Mañana", callback_data="manana"),
        ],
        [
            InlineKeyboardButton("📅 Semana El Raso", callback_data="semana:elraso"),
            InlineKeyboardButton("📅 Semana Los Caños", callback_data="semana:loscanos"),
        ],
        [
            InlineKeyboardButton("🗓️ Mes El Raso", callback_data="mes:elraso"),
            InlineKeyboardButton("🗓️ Mes Los Caños", callback_data="mes:loscanos"),
        ],
        [
            InlineKeyboardButton("📄 PDF El Raso", callback_data="pdf:elraso"),
            InlineKeyboardButton("📄 PDF Los Caños", callback_data="pdf:loscanos"),
        ],
        [
            InlineKeyboardButton("🌙 Cenas semana", callback_data="cenas_semana"),
            InlineKeyboardButton("⏰ Configurar aviso", callback_data="config_aviso"),
        ],
        [
            InlineKeyboardButton("🔄 Web El Raso", callback_data="actualizar"),
            InlineKeyboardButton("❓ Ayuda", callback_data="ayuda"),
        ],
        [
            InlineKeyboardButton("🚪 Cerrar sesión", callback_data="cerrar_sesion"),
        ],
    ]
    return InlineKeyboardMarkup(botones)

def teclado_horas() -> InlineKeyboardMarkup:
    botones = [
        [
            InlineKeyboardButton("🕒 14:00", callback_data="set_hora:14:00"),
            InlineKeyboardButton("🕒 15:00", callback_data="set_hora:15:00"),
            InlineKeyboardButton("🕒 15:30", callback_data="set_hora:15:30"),
        ],
        [
            InlineKeyboardButton("🕓 16:30", callback_data="set_hora:16:30"),
            InlineKeyboardButton("🕢 19:30", callback_data="set_hora:19:30"),
            InlineKeyboardButton("🕣 20:30", callback_data="set_hora:20:30"),
        ],
        [
            InlineKeyboardButton("⌨️ Otra hora (escribir HH:MM)", callback_data="hora_manual"),
        ],
        [
            InlineKeyboardButton("🔕 Desactivar mi aviso", callback_data="desactivar_aviso"),
        ],
        [
            InlineKeyboardButton("⬅️ Volver al menú", callback_data="volver"),
        ],
    ]
    return InlineKeyboardMarkup(botones)

def texto_inicio(chat_id: str) -> str:
    usuarios = cargar_usuarios()
    pref = usuarios.get(chat_id, {"hora": "15:30", "activo": True})
    estado_aviso = f"Lunes a viernes · {pref['hora']}" if pref.get("activo") else "Desactivado"

    mes_1 = esc(cargar_datos("elraso").get("mes", "Sin cargar"))
    mes_2 = esc(cargar_datos("loscanos").get("mes", "Sin cargar (envía un PDF aquí)"))

    return (
        "🥦 <b>COMEDORES ESCOLARES · PANEL FAMILIAR</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🏫 <b>CEIP El Raso:</b> <i>{mes_1}</i>\n"
        f"🎒 <b>Los Caños:</b> <i>{mes_2}</i>\n"
        f"⏰ <b>Tu aviso diario:</b> <i>{estado_aviso}</i>\n\n"
        "📎 <i>Para actualizar el menú de Los Caños, simplemente adjunta su PDF en este chat.</i>"
    )

async def pedir_acceso(update: Update) -> None:
    texto = (
        "🔒 <b>ACCESO PROTEGIDO</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Este bot es privado. Escribe la <b>contraseña de acceso</b> para desbloquearlo:"
    )
    if update.message:
        await update.message.reply_text(texto, parse_mode="HTML")
    elif update.callback_query:
        await update.callback_query.message.reply_text(texto, parse_mode="HTML")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = str(update.effective_chat.id)
    if not esta_autorizado(chat_id):
        await pedir_acceso(update)
        return

    usuarios = cargar_usuarios()
    nombre = obtener_nombre_usuario(update)
    if chat_id in usuarios:
        usuarios[chat_id]["nombre"] = nombre
        guardar_usuarios(usuarios)

    await update.message.reply_text(
        texto_inicio(chat_id),
        parse_mode="HTML",
        reply_markup=teclado_principal(),
    )

async def comando_logout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = str(update.effective_chat.id)
    usuarios = cargar_usuarios()

    if chat_id in usuarios:
        del usuarios[chat_id]
        guardar_usuarios(usuarios)

    programar_aviso_usuario(context.job_queue, int(chat_id), None)
    context.user_data.clear()

    await update.message.reply_text(
        "🚪 <b>SESIÓN CERRADA</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Tu registro se ha eliminado y tus avisos diarios han quedado desactivados.\n\n"
        "Si quieres volver a entrar más adelante, escribe la contraseña de acceso.",
        parse_mode="HTML",
    )

async def comando_ayuda(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = str(update.effective_chat.id)
    if not esta_autorizado(chat_id):
        await pedir_acceso(update)
        return

    await update.message.reply_text(
        texto_ayuda(),
        parse_mode="HTML",
        reply_markup=teclado_principal(),
        disable_web_page_preview=True,
    )

async def recibir_pdf(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = str(update.effective_chat.id)
    if not esta_autorizado(chat_id):
        await pedir_acceso(update)
        return

    doc = update.message.document
    if not doc or not doc.file_name.lower().endswith(".pdf"):
        await update.message.reply_text("⚠️ Por favor, envía un archivo en formato <b>.pdf</b>.", parse_mode="HTML")
        return

    aviso = await update.message.reply_text(
        f"📥 <i>Descargando y analizando <b>{esc(doc.file_name)}</b> para Los Caños...</i>",
        parse_mode="HTML",
    )

    try:
        archivo_tg = await context.bot.get_file(doc.file_id)
        await archivo_tg.download_to_drive(custom_path=str(ARCHIVO_PDF_LOSCANOS))

        resultado = await asyncio.to_thread(
            procesar_pdf_a_json,
            ARCHIVO_PDF_LOSCANOS,
            ARCHIVO_JSON_LOSCANOS,
            "Los Caños",
            f"PDF subido: {doc.file_name}",
        )

        mes_detectado = esc(resultado.get("mes", "Mes detectado"))
        num_dias = len(resultado.get("dias", []))

        await aviso.edit_text(
            "💚 <b>¡MENÚ DE LOS CAÑOS ACTUALIZADO!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"📂 <b>Periodo:</b> {mes_detectado}\n"
            f"📅 <b>Días lectivos cargados:</b> {num_dias}\n\n"
            "Ya aparecerá integrado junto a CEIP El Raso en los resúmenes diarios y en los botones de Los Caños.",
            parse_mode="HTML",
            reply_markup=teclado_principal(),
        )
    except Exception as e:
        await aviso.edit_text(
            f"❌ <b>ERROR AL PROCESAR EL PDF DE LOS CAÑOS</b>\n━━━━━━━━━━━━━━━━━━━━\n<blockquote>{esc(str(e)[:3500])}</blockquote>",
            parse_mode="HTML",
            reply_markup=teclado_principal(),
        )

async def manejar_botones(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except BadRequest:
        return

    chat_id = str(query.message.chat_id)
    if not esta_autorizado(chat_id):
        await pedir_acceso(update)
        return

    hoy = datetime.datetime.now(ZONA_HORARIA).date()
    nombre = obtener_nombre_usuario(update)

    if query.data != "hora_manual":
        context.user_data["esperando_hora"] = False

    if query.data == "volver":
        await query.edit_message_text(texto_inicio(chat_id), parse_mode="HTML", reply_markup=teclado_principal())

    elif query.data == "cerrar_sesion":
        usuarios = cargar_usuarios()
        if chat_id in usuarios:
            del usuarios[chat_id]
            guardar_usuarios(usuarios)
        programar_aviso_usuario(context.job_queue, int(chat_id), None)
        context.user_data.clear()

        await query.edit_message_text(
            "🚪 <b>SESIÓN CERRADA</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Tu registro se ha eliminado y tus avisos diarios han quedado desactivados.\n\n"
            "Escribe la contraseña si quieres volver a entrar.",
            parse_mode="HTML",
        )

    elif query.data == "ayuda":
        await query.edit_message_text(
            texto_ayuda(),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Volver al menú", callback_data="volver")]]),
            disable_web_page_preview=True,
        )

    elif query.data == "config_aviso":
        usuarios = cargar_usuarios()
        pref = usuarios.get(chat_id, {"hora": "15:30", "activo": True})
        estado = f"<b>Activo a las {pref['hora']}</b> (Lunes a Viernes)" if pref.get("activo") else "<b>Desactivado</b>"
        texto = (
            "⏰ <b>CONFIGURAR AVISO DIARIO</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 <b>Tu estado actual:</b> {estado}\n\n"
            "👇 Elige una hora rápida o pulsa <i>Otra hora</i>:"
        )
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_horas())

    elif query.data.startswith("set_hora:"):
        nueva_hora = query.data.split(":", 1)[1]
        usuarios = cargar_usuarios()
        usuarios[chat_id] = {
            "nombre": nombre,
            "hora": nueva_hora,
            "activo": True,
            "autorizado": True,
        }
        guardar_usuarios(usuarios)
        programar_aviso_usuario(context.job_queue, int(chat_id), nueva_hora)

        texto = (
            "✅ <b>HORA DE AVISO ACTUALIZADA</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"Recibirás el resumen de ambos colegios de <b>lunes a viernes a las {nueva_hora}</b>."
        )
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_principal())

    elif query.data == "hora_manual":
        context.user_data["esperando_hora"] = True
        texto = (
            "⌨️ <b>INTRODUCE TU HORA PERSONALIZADA</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Escribe ahora en el chat la hora en formato <b>HH:MM</b> (24 horas).\n"
            "<i>Ejemplos:</i> <code>14:15</code>, <code>16:00</code> o <code>20:45</code>"
        )
        await query.edit_message_text(
            texto,
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancelar", callback_data="config_aviso")]]),
        )

    elif query.data == "desactivar_aviso":
        usuarios = cargar_usuarios()
        hora_previa = usuarios.get(chat_id, {}).get("hora", "15:30")
        usuarios[chat_id] = {
            "nombre": nombre,
            "hora": hora_previa,
            "activo": False,
            "autorizado": True,
        }
        guardar_usuarios(usuarios)
        programar_aviso_usuario(context.job_queue, int(chat_id), None)

        texto = "🔕 <b>AVISOS DIARIOS DESACTIVADOS</b>\n━━━━━━━━━━━━━━━━━━━━\nPuedes reactivarlos cuando quieras."
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_principal())

    elif query.data == "hoy":
        fecha_str = hoy.strftime("%Y-%m-%d")
        texto = construir_mensaje_dia(fecha_str, "HOY")
        if not texto:
            texto = (
                f"☀️ <b>{fecha_bonita(fecha_str)}</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "🎈 <i>Hoy no hay menú escolar registrado en ninguno de los dos colegios.</i>"
            )
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_principal(), disable_web_page_preview=True)

    elif query.data == "manana":
        fecha_str = (hoy + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        texto = construir_mensaje_dia(fecha_str, "MAÑANA")
        if not texto:
            texto = (
                f"⏭️ <b>{fecha_bonita(fecha_str)}</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "🎈 <i>Mañana no hay menú escolar registrado en ninguno de los dos colegios.</i>"
            )
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_principal(), disable_web_page_preview=True)

    elif query.data.startswith("semana:"):
        cole_id = query.data.split(":", 1)[1]
        info = COLEGIOS[cole_id]
        dias = cargar_datos(cole_id).get("dias", [])

        inicio_semana = hoy - datetime.timedelta(days=hoy.weekday())
        fin_semana = inicio_semana + datetime.timedelta(days=4)
        dias_semana = [
            d for d in dias
            if inicio_semana.strftime("%Y-%m-%d") <= d["fecha"] <= fin_semana.strftime("%Y-%m-%d")
        ]
        if not dias_semana:
            texto = f"{info['icono']} <b>SEMANA · {esc(info['nombre']).upper()}</b>\n━━━━━━━━━━━━━━━━━━━━\n<i>No hay datos cargados para esta semana.</i>"
        else:
            bloques = []
            for d in dias_semana:
                dt = datetime.date.fromisoformat(d["fecha"])
                dia_nombre = DIAS_SEMANA[dt.weekday()].upper()
                platos = f"🥣 {esc(d['primero'])}\n🥗 {esc(d['segundo'])}\n🍎 {esc(d['postre'])}"
                bloques.append(f"📌 <b>{dia_nombre} {dt.day}</b>\n<blockquote>{platos}</blockquote>")
            texto = f"{info['icono']} <b>SEMANA · {esc(info['nombre']).upper()}</b>\n━━━━━━━━━━━━━━━━━━━━\n" + "\n".join(bloques)
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_principal())

    elif query.data == "cenas_semana":
        dias = cargar_datos("elraso").get("dias", []) or cargar_datos("loscanos").get("dias", [])
        inicio_semana = hoy - datetime.timedelta(days=hoy.weekday())
        fin_semana = inicio_semana + datetime.timedelta(days=4)
        dias_semana = [
            d for d in dias
            if inicio_semana.strftime("%Y-%m-%d") <= d["fecha"] <= fin_semana.strftime("%Y-%m-%d")
        ]
        if not dias_semana:
            texto = "🌙 <b>CENAS DE LA SEMANA</b>\n━━━━━━━━━━━━━━━━━━━━\n<i>No hay propuestas para esta semana.</i>"
        else:
            bloques = []
            for d in dias_semana:
                dt = datetime.date.fromisoformat(d["fecha"])
                dia_nombre = DIAS_SEMANA[dt.weekday()].upper()
                titulo = esc(d.get("cena_titulo", ""))
                url = esc(d.get("receta_url", ""))
                bloques.append(f"🌙 <b>{dia_nombre} {dt.day}:</b> {titulo} · <a href=\"{url}\">Receta</a>")
            texto = "🌙 <b>PLAN DE CENAS · ESTA SEMANA</b>\n━━━━━━━━━━━━━━━━━━━━\n" + "\n\n".join(bloques)
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_principal(), disable_web_page_preview=True)

    elif query.data.startswith("mes:"):
        cole_id = query.data.split(":", 1)[1]
        info = COLEGIOS[cole_id]
        datos = cargar_datos(cole_id)
        dias = datos.get("dias", [])
        if not dias:
            texto = f"{info['icono']} <b>MES COMPLETO · {esc(info['nombre']).upper()}</b>\n━━━━━━━━━━━━━━━━━━━━\n<i>Aún no hay ningún menú cargado para {esc(info['nombre'])}.</i>"
        else:
            lineas = []
            for d in dias:
                dt = datetime.date.fromisoformat(d["fecha"])
                dia_corto = DIAS_SEMANA[dt.weekday()][:3]
                lineas.append(f"• <b>{dia_corto} {dt.day:02d}:</b> {esc(d['primero'])} + {esc(d['segundo'])}")
            texto = (
                f"{info['icono']} <b>{esc(info['nombre']).upper()} · {esc(datos.get('mes', '').upper())}</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                + "\n".join(lineas)
            )
        await query.edit_message_text(texto[:4000], parse_mode="HTML", reply_markup=teclado_principal())

    elif query.data.startswith("pdf:"):
        cole_id = query.data.split(":", 1)[1]
        info = COLEGIOS[cole_id]
        ruta_pdf = info["pdf"]
        if ruta_pdf.exists():
            mes_txt = cargar_datos(cole_id).get("mes", "")
            await context.bot.send_document(
                chat_id=query.message.chat_id,
                document=open(ruta_pdf, "rb"),
                caption=f"📄 PDF de {info['nombre']} ({mes_txt})",
            )
        else:
            await query.message.reply_text(f"No hay ningún PDF guardado todavía para {info['nombre']}.")

    elif query.data == "actualizar":
        await query.edit_message_text("🔎 <i>Comprobando la web de CEIP El Raso...</i>", parse_mode="HTML")
        try:
            actualizado = await asyncio.to_thread(actualizar_menu_si_procede)
            if actualizado:
                nuevos_datos = cargar_datos("elraso")
                msg = f"💚 <b>¡Menú de El Raso actualizado!</b>\nYa está cargado <b>{esc(nuevos_datos.get('mes', ''))}</b>."
            else:
                msg = "ℹ️ <b>Sin novedades en El Raso</b>\nEl PDF de la web sigue siendo el mismo."
        except Exception as e:
            msg = f"⚠️ <b>ERROR AL ACTUALIZAR CEIP EL RASO</b>\n━━━━━━━━━━━━━━━━━━━━\n<blockquote>{esc(str(e)[:3500])}</blockquote>"
        await query.edit_message_text(msg, parse_mode="HTML", reply_markup=teclado_principal())

async def manejar_texto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = str(update.effective_chat.id)
    texto_usuario = update.message.text.strip()
    nombre = obtener_nombre_usuario(update)

    if not esta_autorizado(chat_id):
        if texto_usuario == BOT_PASSWORD:
            usuarios = cargar_usuarios()
            usuarios[chat_id] = {
                "nombre": nombre,
                "hora": "15:30",
                "activo": True,
                "autorizado": True,
            }
            guardar_usuarios(usuarios)
            programar_aviso_usuario(context.job_queue, int(chat_id), "15:30")

            try:
                await update.message.delete()
            except Exception:
                pass

            await update.message.reply_text(
                "🔓 <b>¡ACCESO CONCEDIDO!</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"Hola, <b>{esc(nombre)}</b>. Ya tienes activado el resumen diario de lunes a viernes a las <b>15:30</b> (puedes cambiarlo cuando quieras).\n\n"
                + texto_inicio(chat_id),
                parse_mode="HTML",
                reply_markup=teclado_principal(),
            )
        else:
            await update.message.reply_text(
                "❌ <b>Contraseña incorrecta.</b>\nInténtalo de nuevo:",
                parse_mode="HTML",
            )
        return

    if not context.user_data.get("esperando_hora"):
        return

    match = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", texto_usuario)
    if not match:
        await update.message.reply_text(
            "⚠️ Formato no válido. Escribe la hora en formato <b>HH:MM</b> (por ejemplo <code>15:45</code> o <code>20:00</code>):",
            parse_mode="HTML",
        )
        return

    hora_formateada = f"{int(match.group(1)):02d}:{int(match.group(2)):02d}"
    usuarios = cargar_usuarios()
    usuarios[chat_id] = {
        "nombre": nombre,
        "hora": hora_formateada,
        "activo": True,
        "autorizado": True,
    }
    guardar_usuarios(usuarios)
    programar_aviso_usuario(context.job_queue, int(chat_id), hora_formateada)

    context.user_data["esperando_hora"] = False
    await update.message.reply_text(
        "✅ <b>HORA GUARDADA</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"Recibirás tu aviso diario de <b>lunes a viernes a las {hora_formateada}</b>.",
        parse_mode="HTML",
        reply_markup=teclado_principal(),
    )

async def tarea_revisar_web(context: ContextTypes.DEFAULT_TYPE):
    actualizado = await asyncio.to_thread(actualizar_menu_si_procede)
    if actualizado:
        datos = cargar_datos("elraso")
        usuarios = cargar_usuarios()
        mensaje = (
            "🆕 <b>¡NUEVO MENÚ EN CEIP EL RASO!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"Ya se ha descargado y procesado <b>{esc(datos.get('mes', 'este mes'))}</b>."
        )
        for cid, pref in usuarios.items():
            if pref.get("autorizado", True) and pref.get("activo", True):
                try:
                    await context.bot.send_message(
                        chat_id=int(cid),
                        text=mensaje,
                        parse_mode="HTML",
                        reply_markup=teclado_principal(),
                    )
                except Exception as e:
                    print(f"No se pudo avisar de nuevo menú a {cid}: {e}")

async def tarea_envio_diario(context: ContextTypes.DEFAULT_TYPE):
    hoy_str = datetime.datetime.now(ZONA_HORARIA).strftime("%Y-%m-%d")
    texto = construir_mensaje_dia(hoy_str, "RESUMEN DIARIO")

    if texto and context.job and context.job.chat_id:
        await context.bot.send_message(
            chat_id=context.job.chat_id,
            text=texto,
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=teclado_principal(),
        )

async def post_init(application: Application) -> None:
    await application.bot.set_my_commands([
        ("start", "Abrir el panel principal de comedores"),
        ("ayuda", "Ver cómo funciona y cómo subir PDFs"),
        ("logout", "Cerrar sesión y borrar tus avisos"),
    ])
    if not ARCHIVO_JSON_ELRASO.exists():
        print("menus/elraso.json no existe al arrancar; cargando CEIP El Raso automáticamente...")
        try:
            await asyncio.to_thread(actualizar_menu_si_procede)
        except Exception as e:
            print(f"No se pudo cargar El Raso al arrancar: {e}")

def main():
    app = Application.builder().token(TOKEN).post_init(post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("ayuda", comando_ayuda))
    app.add_handler(CommandHandler("help", comando_ayuda))
    app.add_handler(CommandHandler("logout", comando_logout))
    app.add_handler(CallbackQueryHandler(manejar_botones))
    app.add_handler(MessageHandler(filters.Document.PDF, recibir_pdf))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, manejar_texto))

    job_queue = app.job_queue

    job_queue.run_daily(
        tarea_revisar_web,
        time=datetime.time(hour=8, minute=30, tzinfo=ZONA_HORARIA),
        name="revisar_web_diaria",
    )

    usuarios = cargar_usuarios()
    for cid, pref in usuarios.items():
        if pref.get("autorizado", True) and pref.get("activo", True) and pref.get("hora"):
            programar_aviso_usuario(job_queue, int(cid), pref["hora"])
            print(f"Aviso programado para {pref.get('nombre', cid)} ({cid}) a las {pref['hora']}")

    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
