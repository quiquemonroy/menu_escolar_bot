# 🥦 Bot de Comedores Escolares Vegetarianos

Bot de Telegram desarrollado en Python para automatizar la consulta de los menús escolares vegetarianos de **CEIP El Raso** y **Los Caños**, diseñado para ejecutarse de forma desatendida en una Raspberry Pi mediante `systemd`.

---

## ✨ Funcionalidades principales

* **Arquitectura híbrida de extracción:**
  * **CEIP El Raso (Automático):** Revisa diariamente a las `08:30` la web de EducaMadrid, detecta cambios mediante hash SHA-256 del PDF y extrae exclusivamente el menú ovolactovegetariano usando modelos Gemini Flash con esquema estructurado (`Pydantic`), forzado a IPv4 y sin reintentos bloqueantes.
  * **Los Caños (Local y instantáneo):** Procesa los PDFs enviados directamente al chat mediante análisis geométrico espacial de 5 columnas (`pypdf` + clustering 1D) compensando rotación de página y detectando días festivos.
* **Propuestas de cena equilibradas:** Asigna automáticamente una cena vegetariana complementaria en función del grupo nutricional del mediodía (legumbres, pasta/arroz o verdura/patata) junto con un enlace directo a la receta.
* **Panel interactivo en Telegram:**
  * Consulta rápida de **Hoy**, **Mañana**, **Semana** y **Mes completo** por centro.
  * Descarga directa de los **PDFs originales** almacenados.
  * **Notificaciones personalizadas:** Cada persona usuaria puede configurar su propia hora de aviso diario (de lunes a viernes) o desactivarlo.
* **Control de acceso y gestión de sesión:**
  * Protección mediante contraseña configurable (`BOT_PASSWORD`), borrado automático del mensaje con la clave en el chat y registro de usuarios en `usuarios.json`.
  * Cierre de sesión mediante el botón **🚪 Cerrar sesión** o el comando `/logout`, eliminando el registro y cancelando las tareas programadas asociadas.

---

## 📂 Estructura del proyecto

```text
menu_escolar_bot/
├── bot.py               # Lógica del bot de Telegram, teclados, autenticación y tareas programadas
├── scraper_parser.py    # Web scraping, parser geométrico local (PDF) y cliente IA (Gemini)
├── requirements.txt     # Dependencias del proyecto
├── .env                 # Variables de entorno (no versionado)
├── usuarios.json        # Registro de personas autorizadas y horarios de aviso (no versionado)
└── menus/               # PDFs y JSONs procesados por centro (no versionado)
    ├── elraso.pdf
    ├── elraso.json
    ├── loscanos.pdf
    └── loscanos.json

```

---

## 🚀 Instalación y despliegue

### 1. Clonar el repositorio y crear el entorno virtual

```bash
git clone [https://github.com/quiquemonroy/menu_escolar_bot.git](https://github.com/quiquemonroy/menu_escolar_bot.git) ~/bot_comedor
cd ~/bot_comedor
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

```

### 2. Configurar variables de entorno

Crea un archivo `.env` en la raíz del proyecto con tus credenciales:

```env
TELEGRAM_TOKEN=tu_token_de_botfather
CHAT_ID=tu_chat_id_administrador
BOT_PASSWORD=COMIDACOLES
GEMINI_API_KEY=tu_api_key_de_google_ai_studio

```

### 3. Ejecución manual de prueba

```bash
python scraper_parser.py
python bot.py

```

### 4. Servicio permanente en Raspberry Pi (`systemd`)

```bash
sudo tee /etc/systemd/system/bot-comedor.service > /dev/null << EOF
[Unit]
Description=Bot de Telegram Comedores Escolares
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$HOME/bot_comedor
ExecStart=$HOME/bot_comedor/venv/bin/python$HOME/bot_comedor/bot.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now bot-comedor.service

```

---

## 🛠️ Comandos disponibles en Telegram

| Comando | Descripción |
| --- | --- |
| `/start` | Abre el panel principal interactivo |
| `/ayuda` | Muestra la guía de uso y carga de PDFs |
| `/logout` | Cierra la sesión, elimina el usuario de `usuarios.json` y desactiva sus avisos |
| EOF |  |

git add README.md
git commit -m "Añadir documentación completa en README.md"
git push origin main as

```

```