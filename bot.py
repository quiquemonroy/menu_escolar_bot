import os
import re
import html
import json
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
from scraper_parser import actualizar_menu_si_procede, ARCHIVO_JSON, ARCHIVO_PDF

load_dotenv()
TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID_DEFAULT = os.getenv("CHAT_ID")
ZONA_HORARIA = pytz.timezone("Europe/Madrid")

BASE_DIR = Path(__file__).resolve().parent
ARCHIVO_USUARIOS = BASE_DIR / "usuarios.json"

DIAS_SEMANA = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
MESES_NOMBRE = [
    "", "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"
]

def fecha_bonita(fecha_iso: str) -> str:
    dt = datetime.date.fromisoformat(fecha_iso)
    dia_sem = DIAS_SEMANA[dt.weekday()]
    return f"{dia_sem}, {dt.day} de {MESES_NOMBRE[dt.month]}"

def esc(texto: str) -> str:
    return html.escape(str(texto or ""))

def cargar_datos() -> dict:
    if not ARCHIVO_JSON.exists():
        return {}
    with open(ARCHIVO_JSON, "r", encoding="utf-8") as f:
        return json.load(f)

def cargar_usuarios() -> dict:
    if not ARCHIVO_USUARIOS.exists():
        inicial = {}
        if CHAT_ID_DEFAULT:
            inicial[str(CHAT_ID_DEFAULT)] = {"hora": "15:30", "activo": True}
            guardar_usuarios(inicial)
        return inicial
    with open(ARCHIVO_USUARIOS, "r", encoding="utf-8") as f:
        return json.load(f)

def guardar_usuarios(usuarios: dict) -> None:
    with open(ARCHIVO_USUARIOS, "w", encoding="utf-8") as f:
        json.dump(usuarios, f, ensure_ascii=False, indent=2)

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

def formatear_dia(dia: dict, etiqueta: str = "") -> str:
    cabecera = f"🌿 <b>MENÚ VEGETARIANO{f' · {etiqueta}' if etiqueta else ''}</b>\n"
    fecha_txt = f"🗓️ <i>{fecha_bonita(dia['fecha'])}</i>\n"
    sep = "━━━━━━━━━━━━━━━━━━━━\n"

    if "primero" in dia:
        bloque_cole = (
            "🏫 <b>COMIDA EN EL COLE</b>\n"
            f"<blockquote>"
            f"🥣 <b>1º:</b> {esc(dia['primero'])}\n"
            f"🥗 <b>2º:</b> {esc(dia['segundo'])}\n"
            f"🍎 <b>Postre:</b> {esc(dia['postre'])}"
            f"</blockquote>\n"
        )
    else:
        bloque_cole = (
            "🏫 <b>COMIDA EN EL COLE</b>\n"
            f"<blockquote>🌱 {esc(dia.get('comida', ''))}</blockquote>\n"
        )

    if "cena_titulo" in dia:
        bloque_cena = (
            "🌙 <b>PROPUESTA PARA LA CENA</b>\n"
            f"<blockquote>"
            f"🍳 <b>{esc(dia['cena_titulo'])}</b>\n"
            f"✨ <i>{esc(dia['cena_detalle'])}</i>\n\n"
            f"👩‍🍳 <a href=\"{esc(dia['receta_url'])}\">Ver receta paso a paso</a>"
            f"</blockquote>"
        )
    else:
        bloque_cena = (
            "🌙 <b>PROPUESTA PARA LA CENA</b>\n"
            f"<blockquote>"
            f"🍳 {esc(dia.get('cena_propuesta', ''))}\n"
            f"👩‍🍳 <a href=\"{esc(dia.get('receta_url', ''))}\">Ver receta</a>"
            f"</blockquote>"
        )

    return f"{cabecera}{fecha_txt}{sep}{bloque_cole}{bloque_cena}"

def texto_ayuda() -> str:
    return (
        "❓ <b>CÓMO FUNCIONA ESTE BOT</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Este bot consulta automáticamente el menú ovolactovegetariano del <b>CEIP El Raso</b> "
        "y prepara ideas de cenas equilibradas para complementar lo que han comido al mediodía.\n\n"
        "⚙️ <b>Automatización diaria:</b>\n"
        "<blockquote>"
        "🔎 <b>08:30 (todos los días):</b> Revisa la web de EducaMadrid. Si el cole ha subido un PDF nuevo, descarga solo la variante vegetariana y genera las cenas del mes.\n"
        "⏰ <b>Tu hora elegida (Lunes a Viernes):</b> Te envía el resumen del día con la comida del cole, una cena rápida y el enlace a la receta. En fines de semana y festivos no molesta."
        "</blockquote>\n"
        "🧭 <b>Guía rápida de botones:</b>\n"
        "<blockquote>"
        "• <b>☀️ Hoy / ⏭️ Mañana:</b> Muestra el menú detallado y la propuesta de cena de ese día.\n"
        "• <b>📅 Esta semana:</b> Resumen de comidas de lunes a viernes.\n"
        "• <b>🗓️ Mes completo:</b> Listado completo de todos los días lectivos del mes.\n"
        "• <b>🌙 Solo cenas semana:</b> Lista rápida de cenas recomendadas con sus recetas para planificar la compra.\n"
        "• <b>📄 PDF original:</b> Envía el documento oficial descargado de la web del colegio.\n"
        "• <b>⏰ Configurar mi aviso:</b> Permite cambiar tu hora de notificación diaria o silenciarla (cada persona tiene su propio horario independiente).\n"
        "• <b>🔄 Actualizar web:</b> Fuerza una comprobación inmediata en la página del cole."
        "</blockquote>\n"
        "💡 <i>Comandos disponibles:</i> /start (panel principal) y /ayuda (esta guía)."
    )

def teclado_principal() -> InlineKeyboardMarkup:
    botones = [
        [
            InlineKeyboardButton("☀️ Hoy", callback_data="hoy"),
            InlineKeyboardButton("⏭️ Mañana", callback_data="manana"),
        ],
        [
            InlineKeyboardButton("📅 Esta semana", callback_data="semana"),
            InlineKeyboardButton("🗓️ Mes completo", callback_data="mes"),
        ],
        [
            InlineKeyboardButton("🌙 Solo cenas semana", callback_data="cenas_semana"),
            InlineKeyboardButton("📄 PDF original", callback_data="pdf"),
        ],
        [
            InlineKeyboardButton("⏰ Configurar mi aviso", callback_data="config_aviso"),
            InlineKeyboardButton("🔄 Actualizar web", callback_data="actualizar"),
        ],
        [
            InlineKeyboardButton("❓ Cómo funciona", callback_data="ayuda"),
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
    datos = cargar_datos()
    mes_actual = esc(datos.get("mes", "Sin cargar"))

    return (
        "🥦 <b>COMEDOR ESCOLAR · CEIP EL RASO</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📂 <b>Menú cargado:</b> <i>{mes_actual}</i>\n"
        f"⏰ <b>Tu aviso diario:</b> <i>{estado_aviso}</i>\n\n"
        "ℹ️ <i>Consulta qué han comido en el cole, recibe ideas de cenas vegetarianas equilibradas "
        "o personaliza a qué hora quieres recibir el resumen diario.</i>\n\n"
        "👇 <i>Elige una opción:</i>"
    )

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = str(update.effective_chat.id)
    usuarios = cargar_usuarios()

    if chat_id not in usuarios:
        usuarios[chat_id] = {"hora": "15:30", "activo": True}
        guardar_usuarios(usuarios)
        programar_aviso_usuario(context.job_queue, int(chat_id), "15:30")

    await update.message.reply_text(
        texto_inicio(chat_id),
        parse_mode="HTML",
        reply_markup=teclado_principal(),
    )

async def comando_ayuda(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        texto_ayuda(),
        parse_mode="HTML",
        reply_markup=teclado_principal(),
        disable_web_page_preview=True,
    )

async def manejar_botones(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except BadRequest:
        return

    chat_id = str(query.message.chat_id)
    datos = cargar_datos()
    dias = datos.get("dias", [])
    hoy = datetime.datetime.now(ZONA_HORARIA).date()

    if query.data != "hora_manual":
        context.user_data["esperando_hora"] = False

    if query.data == "volver":
        await query.edit_message_text(texto_inicio(chat_id), parse_mode="HTML", reply_markup=teclado_principal())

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
            "ℹ️ <i>Esta configuración es individual para tu cuenta y no afecta al resto de personas que usen el bot. "
            "Los días no lectivos o fines de semana no se envían mensajes.</i>\n\n"
            "👇 Elige una hora rápida o pulsa <i>Otra hora</i> para escribir la que prefieras:"
        )
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_horas())

    elif query.data.startswith("set_hora:"):
        nueva_hora = query.data.split(":", 1)[1]
        usuarios = cargar_usuarios()
        usuarios[chat_id] = {"hora": nueva_hora, "activo": True}
        guardar_usuarios(usuarios)
        programar_aviso_usuario(context.job_queue, int(chat_id), nueva_hora)

        texto = (
            "✅ <b>HORA DE AVISO ACTUALIZADA</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"Te enviaré el menú vegetariano y la propuesta de cena de <b>lunes a viernes a las {nueva_hora}</b>."
        )
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_principal())

    elif query.data == "hora_manual":
        context.user_data["esperando_hora"] = True
        texto = (
            "⌨️ <b>INTRODUCE TU HORA PERSONALIZADA</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Escribe ahora en el chat la hora en formato <b>HH:MM</b> (24 horas).\n\n"
            "<i>Ejemplos válidos:</i> <code>14:15</code>, <code>16:00</code> o <code>20:45</code>"
        )
        await query.edit_message_text(
            texto,
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancelar", callback_data="config_aviso")]]),
        )

    elif query.data == "desactivar_aviso":
        usuarios = cargar_usuarios()
        hora_previa = usuarios.get(chat_id, {}).get("hora", "15:30")
        usuarios[chat_id] = {"hora": hora_previa, "activo": False}
        guardar_usuarios(usuarios)
        programar_aviso_usuario(context.job_queue, int(chat_id), None)

        texto = (
            "🔕 <b>AVISOS DIARIOS DESACTIVADOS</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Ya no recibirás notificaciones automáticas. Puedes seguir consultando el menú cuando quieras o reactivarlo desde <i>Configurar mi aviso</i>."
        )
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_principal())

    elif query.data == "hoy":
        fecha_str = hoy.strftime("%Y-%m-%d")
        encontrado = next((d for d in dias if d["fecha"] == fecha_str), None)
        if encontrado:
            texto = formatear_dia(encontrado, "HOY")
        else:
            texto = (
                f"☀️ <b>{fecha_bonita(fecha_str)}</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "🎈 <i>Hoy no hay menú escolar registrado (fin de semana, festivo o mes aún sin publicar).</i>\n\n"
                "💡 <i>Puedes revisar todo el calendario en <b>🗓️ Mes completo</b>.</i>"
            )
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_principal(), disable_web_page_preview=True)

    elif query.data == "manana":
        manana = hoy + datetime.timedelta(days=1)
        fecha_str = manana.strftime("%Y-%m-%d")
        encontrado = next((d for d in dias if d["fecha"] == fecha_str), None)
        if encontrado:
            texto = formatear_dia(encontrado, "MAÑANA")
        else:
            texto = (
                f"⏭️ <b>{fecha_bonita(fecha_str)}</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "🎈 <i>Mañana no hay menú escolar registrado (fin de semana, festivo o mes aún sin publicar).</i>"
            )
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_principal(), disable_web_page_preview=True)

    elif query.data == "semana":
        inicio_semana = hoy - datetime.timedelta(days=hoy.weekday())
        fin_semana = inicio_semana + datetime.timedelta(days=4)
        dias_semana = [
            d for d in dias
            if inicio_semana.strftime("%Y-%m-%d") <= d["fecha"] <= fin_semana.strftime("%Y-%m-%d")
        ]
        if not dias_semana:
            texto = "📅 <b>ESTA SEMANA</b>\n━━━━━━━━━━━━━━━━━━━━\n<i>No hay datos registrados para esta semana.</i>"
        else:
            bloques = []
            for d in dias_semana:
                dt = datetime.date.fromisoformat(d["fecha"])
                dia_nombre = DIAS_SEMANA[dt.weekday()].upper()
                if "primero" in d:
                    platos = f"🥣 {esc(d['primero'])}\n🥗 {esc(d['segundo'])}\n🍎 {esc(d['postre'])}"
                else:
                    platos = f"🌱 {esc(d.get('comida', ''))}"
                bloques.append(f"📌 <b>{dia_nombre} {dt.day}</b>\n<blockquote>{platos}</blockquote>")
            texto = "📅 <b>MENÚ VEGETARIANO · ESTA SEMANA</b>\n━━━━━━━━━━━━━━━━━━━━\n" + "\n".join(bloques)
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_principal())

    elif query.data == "cenas_semana":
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
                titulo = esc(d.get("cena_titulo", d.get("cena_propuesta", "")))
                url = esc(d.get("receta_url", ""))
                bloques.append(f"🌙 <b>{dia_nombre} {dt.day}:</b> {titulo} · <a href=\"{url}\">Receta</a>")
            texto = (
                "🌙 <b>PLAN DE CENAS · ESTA SEMANA</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "<i>Sugerencias rápidas diseñadas para equilibrar lo que han comido cada mediodía:</i>\n\n"
                + "\n\n".join(bloques)
            )
        await query.edit_message_text(texto, parse_mode="HTML", reply_markup=teclado_principal(), disable_web_page_preview=True)

    elif query.data == "mes":
        if not dias:
            texto = "🗓️ <b>MES COMPLETO</b>\n━━━━━━━━━━━━━━━━━━━━\n<i>Aún no hay ningún menú cargado.</i>"
        else:
            lineas = []
            for d in dias:
                dt = datetime.date.fromisoformat(d["fecha"])
                dia_corto = DIAS_SEMANA[dt.weekday()][:3]
                if "primero" in d:
                    resumen = f"{esc(d['primero'])} + {esc(d['segundo'])}"
                else:
                    resumen = esc(d.get("comida", ""))
                lineas.append(f"• <b>{dia_corto} {dt.day:02d}:</b> {resumen}")
            texto = (
                f"🗓️ <b>MENÚ COMPLETO · {esc(datos.get('mes', '').upper())}</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                + "\n".join(lineas)
            )
        await query.edit_message_text(texto[:4000], parse_mode="HTML", reply_markup=teclado_principal())

    elif query.data == "pdf":
        if ARCHIVO_PDF.exists():
            mes_txt = datos.get("mes", "Menú escolar")
            await context.bot.send_document(
                chat_id=query.message.chat_id,
                document=open(ARCHIVO_PDF, "rb"),
                caption=f"📄 PDF oficial descargado del colegio ({mes_txt})",
            )
        else:
            await query.message.reply_text("No hay ningún PDF descargado todavía.")

    elif query.data == "actualizar":
        await query.edit_message_text(
            "🔎 <i>Comprobando si hay menú nuevo en la web de EducaMadrid...</i>",
            parse_mode="HTML",
        )
        actualizado = actualizar_menu_si_procede()
        if actualizado:
            nuevos_datos = cargar_datos()
            msg = (
                f"💚 <b>¡Menú actualizado!</b>\n"
                f"Ya está cargado <b>{esc(nuevos_datos.get('mes', ''))}</b> con todas las comidas y propuestas de cena."
            )
        else:
            msg = (
                "ℹ️ <b>Sin novedades</b>\n"
                "El archivo publicado en la web del colegio sigue siendo el mismo que ya está cargado."
            )
        await query.edit_message_text(msg, parse_mode="HTML", reply_markup=teclado_principal())

async def manejar_texto_hora(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("esperando_hora"):
        return

    texto_usuario = update.message.text.strip()
    match = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", texto_usuario)

    if not match:
        await update.message.reply_text(
            "⚠️ Formato no válido. Escribe la hora en formato <b>HH:MM</b> (por ejemplo <code>15:45</code> o <code>20:00</code>):",
            parse_mode="HTML",
        )
        return

    hora_formateada = f"{int(match.group(1)):02d}:{int(match.group(2)):02d}"
    chat_id = str(update.effective_chat.id)

    usuarios = cargar_usuarios()
    usuarios[chat_id] = {"hora": hora_formateada, "activo": True}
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
    actualizado = actualizar_menu_si_procede()
    if actualizado:
        datos = cargar_datos()
        usuarios = cargar_usuarios()
        mensaje = (
            "🆕 <b>¡NUEVO MENÚ PUBLICADO EN EL COLE!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"Ya se ha descargado y procesado el menú vegetariano de <b>{esc(datos.get('mes', 'este mes'))}</b>."
        )
        for cid, pref in usuarios.items():
            if pref.get("activo", True):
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
    datos = cargar_datos()
    hoy_str = datetime.datetime.now(ZONA_HORARIA).strftime("%Y-%m-%d")
    encontrado = next((d for d in datos.get("dias", []) if d["fecha"] == hoy_str), None)

    if encontrado and context.job and context.job.chat_id:
        await context.bot.send_message(
            chat_id=context.job.chat_id,
            text=formatear_dia(encontrado, "RESUMEN DIARIO"),
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=teclado_principal(),
        )

async def post_init(application: Application) -> None:
    await application.bot.set_my_commands([
        ("start", "Abrir el panel principal del menú"),
        ("ayuda", "Ver cómo funciona el bot y sus opciones"),
    ])

def main():
    app = Application.builder().token(TOKEN).post_init(post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("ayuda", comando_ayuda))
    app.add_handler(CommandHandler("help", comando_ayuda))
    app.add_handler(CallbackQueryHandler(manejar_botones))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, manejar_texto_hora))

    job_queue = app.job_queue

    job_queue.run_daily(
        tarea_revisar_web,
        time=datetime.time(hour=8, minute=30, tzinfo=ZONA_HORARIA),
        name="revisar_web_diaria",
    )

    usuarios = cargar_usuarios()
    for cid, pref in usuarios.items():
        if pref.get("activo", True) and pref.get("hora"):
            programar_aviso_usuario(job_queue, int(cid), pref["hora"])
            print(f"Aviso programado para usuario {cid} a las {pref['hora']}")

    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
