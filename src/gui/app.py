"""
Interfaz Gráfica de Usuario (GUI) Institucional para el ITSX.
Instituto Tecnológico Superior de Xalapa - Taller de Investigación II.

DISEÑO EJECUTIVO Y PROFESIONAL:
1. Logotipo oficial del ITSX integrado en alta resolución.
2. Identidad institucional con paleta de colores corporativa (Azul pizarra, Oro ITSX, Esmeralda y Rubí).
3. Reloj digital en vivo con fecha institucional.
4. Módulo de Vigilancia en Tiempo Real con tarjeta de decisión gigante para guardias.
5. Flujo de Enrolamiento "Biometría Primero" (escanea y valida duplicados antes de solicitar datos).
6. Combobox pre-cargado con la oferta académica oficial de ingenierías del ITSX.
7. Bitácora institucional con filtros por estado y exportación directa a formato CSV/Excel.
8. Cumplimiento con la LFPDPPP: Cero imágenes en disco, almacenamiento exclusivo de 1024 bytes.
"""

from pathlib import Path
import shutil
import subprocess
try:
    import winsound
except ImportError:  # Linux y macOS no incluyen winsound
    winsound = None

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import cv2
from PIL import Image, ImageTk
import numpy as np
import time
import math
import queue
import threading
from datetime import datetime
import os
import gc
from typing import Optional, Dict, List, Tuple

import config
from src.db.database import Database
from src.db.models import Estudiante, Usuario, CamaraConfig, RegistroAuditoria
from src.db.school_db_sim import buscar_en_base_escolar
from src.biometrics.encoder import FaceEncoder
from src.biometrics.matcher import FaceMatcher, MatchResult
from src.biometrics.liveness import BlinkLivenessDetector
from src.modules.registro import verificar_rostro_previo
from src.utils.visualizer import Visualizer
from src.utils.video_stream import ThreadedCamera
from src.utils.security import mask_camera_secret, build_rtsp_url, build_safe_display_url
from src.utils.camera_tester import test_camera_connection_async
from src.gui.dialogs import (
    LoginDialog,
    ConfirmAdminDialog,
    EditEstudianteDialog,
    CrearUsuarioDialog,
    EditarUsuarioDialog,
    CambiarPasswordDialog,
    AvisoPrivacidadDialog,
    PrimerInicioAdminDialog,
    ReconectarCamaraDialog,
    RegistroIncidenteDialog
)
from src.utils.text_filters import (
    normalizar_texto,
    coincide_nombre,
    validar_fecha,
    validar_hora,
    validar_rango_fechas,
    validar_rango_horas
)
from src.utils.validators import validar_matricula_itsx
from src.modules.admin import exportar_accesos_excel, generar_reporte_diario_excel

try:
    import mediapipe as mp
    if hasattr(mp, "solutions"):
        mp_face_mesh = mp.solutions.face_mesh
        MEDIAPIPE_AVAILABLE = True
    else:
        MEDIAPIPE_AVAILABLE = False
except Exception:
    MEDIAPIPE_AVAILABLE = False
import face_recognition

# Catálogo de carreras oficiales del Instituto Tecnológico Superior de Xalapa (ITSX)
CARRERAS_ITSX = [
    "Ingeniería en Sistemas Computacionales",
    "Ingeniería Industrial",
    "Ingeniería Mecatrónica",
    "Ingeniería Electrónica",
    "Ingeniería en Gestión Empresarial",
    "Ingeniería Bioquímica",
    "Ingeniería Civil",
    "Ingeniería Electromecánica",
    "Licenciatura en Gastronomía",
    "Posgrado / Maestría",
    "Personal Docente / Administrativo"
]

# Catálogo oficial de motivos de visita para invitados / proveedores
MOTIVOS_VISITA = [
    "Invitado",
    "Ventas",
    "Proveedor / Entregas",
    "Servicio / Mantenimiento",
    "Trámites Administrativos",
    "Reunión / Asesoría",
    "Conferencia / Evento",
    "Visita Escolar / Recorrido",
    "Otro (Especifique)"
]


class GuardApp:
    def __init__(self, root: tk.Tk, current_user: Optional[Usuario] = None):
        self.root = root
        self.root.title("ITSX - Sistema Biométrico de Control de Acceso Institucional")
        self.root.geometry("1260x820")
        self.root.minsize(1050, 720)

        # Paleta Institucional ITSX / Executive Dark Theme
        self.COLOR_BG = "#0B1120"          # Azul marino muy oscuro / Midnight
        self.COLOR_PANEL = "#151F32"       # Slate navy institucional
        self.COLOR_CARD = "#1E293B"        # Card background (Slate 800)
        self.COLOR_CARD_BORDER = "#334155" # Borde sutil (Slate 700)
        self.COLOR_TEXT = "#F8FAFC"        # Texto blanco puro
        self.COLOR_TEXT_MUTED = "#94A3B8"  # Texto secundario (Slate 400)
        self.COLOR_GOLD_ITSX = "#E5A823"   # Oro institucional ITSX
        self.COLOR_GREEN = "#10B981"       # Verde esmeralda vivo
        self.COLOR_RED = "#EF4444"         # Rojo rubí
        self.COLOR_ACCENT = "#38BDF8"      # Cyan tecnológico
        self.tema = "oscuro"
        self._paletas_tema = {
            "oscuro": {
                "#0B1120":"#F1F5F9", "#151F32":"#FFFFFF", "#1E293B":"#F8FAFC",
                "#334155":"#CBD5E1", "#2D3F5C":"#CBD5E1", "#475569":"#E2E8F0",
                "#F8FAFC":"#0F172A", "#F1F5F9":"#0F172A", "#FFFFFF":"#0F172A",
                "#94A3B8":"#475569", "#E5A823":"#A16207", "#F59E0B":"#A16207",
                "#38BDF8":"#0369A1", "#10B981":"#047857", "#EF4444":"#B91C1C",
                "#0284C7":"#0284C7", "#059669":"#047857", "#D97706":"#A16207"
            },
            "claro": {
                "#F1F5F9":"#0B1120", "#FFFFFF":"#151F32", "#F8FAFC":"#1E293B",
                "#CBD5E1":"#334155", "#E2E8F0":"#475569", "#0F172A":"#F8FAFC",
                "#475569":"#94A3B8", "#A16207":"#E5A823", "#0369A1":"#38BDF8",
                "#047857":"#10B981", "#B91C1C":"#EF4444", "#D97706":"#E5A823"
            }
        }

        self.root.configure(bg=self.COLOR_BG)

        # Base de datos y autenticación
        self.db = Database()
        self.db.init_db()
        try:
            self.db.purgar_invitados_expirados()
        except Exception as exc:
            print(f"[!] No se pudieron purgar invitados expirados al iniciar: {exc}")
        self.current_user: Optional[Usuario] = current_user

        # Motor biométrico
        self.encoder = FaceEncoder(model=config.DETECTION_MODEL)
        self.matcher = FaceMatcher(threshold=config.FACE_DISTANCE_THRESHOLD)
        self.estudiantes: List[Estudiante] = self.db.get_all_active_estudiantes()
        self.matcher.set_known_students(self.estudiantes)

        # Dispositivo / Flujo de video inicial (resuelto dinámicamente desde la BD)
        cam_activa = self.db.obtener_camara_activa()
        if cam_activa:
            ip_str = str(cam_activa.ip).strip()
            if ip_str.isdigit() or ip_str in ("", "localhost_cam"):
                try:
                    self.video_source = int(ip_str) if ip_str.isdigit() else 0
                except ValueError:
                    self.video_source = 0
            else:
                self.video_source = cam_activa.get_rtsp_url()
            self.nombre_camara_activa = cam_activa.nombre
        else:
            self.video_source = config.VIDEO_SOURCE
            self.nombre_camara_activa = "Cámara Predeterminada"

        self.cap: Optional[ThreadedCamera] = None
        self.is_camera_running = False
        self._app_running = True
        self._camera_started = False
        self._alarma_process = None
        self._alarma_after_id = None

        # Estado de alerta manual: se activa con la tecla A durante 3 segundos.
        self._alerta_manual_hasta = 0.0
        self._alerta_mensaje = "ALERTA MANUAL ACTIVADA"

        # Cola para trasladar el procesamiento biométrico fuera del hilo de Tk
        self._vision_queue: queue.Queue = queue.Queue(maxsize=2)
        self._vision_result_queue: queue.Queue = queue.Queue(maxsize=4)
        self._vision_thread: Optional[threading.Thread] = None

        # Caché de resultados para procesar solo 1 de cada N cuadros (baja latencia)
        self._frame_counter = 0
        self._cam_connecting_start_time: Optional[float] = time.time()  # Tiempo de inicio de intento de conexión
        self.CONNECT_TIMEOUT_SECONDS = 12.0  # Límite máximo para mostrar 'Conectando...' antes de error
        self._cache_acceso = []          # lista de dicts con caja + datos de coincidencia
        self._liveness_by_person = {}
        self._liveness_face_key = None
        self._liveness_started_at = None
        self._liveness_pending = False
        self._liveness_variation = {}
        self._cache_landmarks = []       # landmarks del rostro en la pestaña de registro
        self._cache_n_rostros_reg = 0
        self._cache_calidad_reg = (False, "Buscando rostro")

        # Auditoría y contadores del día
        self.db_cooldown: Dict[str, float] = {}
        self._persona_desconocida_detectada = False
        self._desconocido_detectado_desde = None
        self.UNKNOWN_ALERT_CONFIRMATION_SECONDS = 1.0
        self.conteo_autorizados = 0
        self.conteo_denegados = 0

        # Estado visual persistente de la tarjeta de guardia
        self.access_card_state = {
            "status": "STANDBY",
            "name": "",
            "matricula": "",
            "carrera": "",
            "distancia": 0.0,
            "confianza": 0.0,
            "timer": 0.0
        }

        # Estado del flujo de Registro (Escolar e Invitados)
        self.var_tipo_registro = tk.StringVar(value="escolar")
        self.datos_escolares_confirmados = False
        self.nuevo_vector_candidato: Optional[np.ndarray] = None
        self._capturas_vector_registro: List[np.ndarray] = []
        self._registro_liveness_detector = BlinkLivenessDetector()
        self._registro_liveness_active = False
        self._registro_liveness_ok = False
        self._registro_liveness_encoding = None
        self._registro_liveness_started_at = None

        # Cargar recursos gráficos (Logo ITSX)
        self._cargar_recursos()

        # Construir Interfaz de Usuario
        self._setup_styles()
        self._build_header()
        self._build_notebook()
        self._build_statusbar()

        # Iniciar reloj institucional
        self._actualizar_reloj()

        # Programar mantenimiento preventivo y reporte diario automático en segundo plano (Guadalupe Velázquez)
        self.root.after(1000, self._ejecutar_mantenimiento_asincrono)

        # Si ya se autenticó previamente (flujo de login exclusivo inicial)
        if self.current_user:
            self._aplicar_permisos_usuario()
            self.root.after(150, self._iniciar_camara_segura)
        else:
            # Programar pantalla de Login modal si se llamó directamente
            self.root.after(100, self._mostrar_login)

        # Evento de cierre
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Capturar la tecla A desde cualquier widget de la GUI.
        # La alerta solo se activa en la pestaña de Control de Acceso.
        self.root.bind_all("<KeyPress>", self._tecla_alerta_manual, add="+")

        self.root.after(60 * 60 * 1000, self._purgar_invitados_periodicamente)

    def _purgar_invitados_periodicamente(self):
        """Aplica la vigencia de 24 horas aun si la aplicación permanece abierta."""
        try:
            eliminados = self.db.purgar_invitados_expirados()
            if eliminados:
                self._recargar_alumnos()
        except Exception as exc:
            print(f"[!] No se pudieron purgar invitados expirados: {exc}")
        try:
            if self.root.winfo_exists():
                self.root.after(60 * 60 * 1000, self._purgar_invitados_periodicamente)
        except tk.TclError:
            pass

    def _iniciar_camara_segura(self):
        if not self._camera_started:
            self._iniciar_camara()
            self._camera_started = True

    def _ejecutar_mantenimiento_asincrono(self):
        """Ejecuta reporte diario y rotación preventiva en hilo secundario para no congelar la GUI."""
        def _tarea():
            try:
                from datetime import date, timedelta
                today = date.today()
                candidates = [day for day in self.db.obtener_fechas_accesos() if day <= (today - timedelta(days=config.LOG_KEEP_DAYS)).isoformat()]
                for day in candidates:
                    self._exportar_y_limpiar_dia(day, show_errors=False)
                self.db.rotar_registros_antiguos()
            except Exception as err:
                print(f"[!] Mantenimiento preventivo al iniciar: {err}")
        threading.Thread(target=_tarea, daemon=True).start()

    def _cargar_recursos(self):
        """Carga y procesa el escudo y logotipo oficial del ITSX en alta calidad."""
        self.escudo_header_img = None
        self.logo_header_img = None
        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))

        # 1. Cargar Escudo Institucional HD (prioritario)
        candidatos_escudo = [
            os.path.join(base_dir, "assets", "itsx_escudo_hd.png"),
            os.path.join(base_dir, "assets", "itsx_escudo_oficial.png"),
            os.path.join(base_dir, "assets", "itsx_escudo_clean.png"),
            os.path.join(base_dir, "assets", "itsx_logo_header.png"),
            os.path.join(base_dir, "assets", "itsx_logo_cropped.png")
        ]

        for ruta in candidatos_escudo:
            if os.path.exists(ruta):
                try:
                    pil_img = Image.open(ruta)
                    # Altura adecuada para la barra de navegación institucional
                    h_target = 60
                    w_target = int(pil_img.width * (h_target / pil_img.height))
                    pil_resized = pil_img.resize((w_target, h_target), Image.Resampling.LANCZOS)
                    self.escudo_header_img = ImageTk.PhotoImage(pil_resized)
                    break
                except Exception as e:
                    print(f"[-] Aviso: No se pudo cargar el escudo: {e}")

    def _setup_styles(self):
        style = ttk.Style()
        style.theme_use("clam")

        # Pestañas principales con acento Oro ITSX
        style.configure("TNotebook", background=self.COLOR_BG, borderwidth=0)
        style.configure("TNotebook.Tab",
                        background=self.COLOR_PANEL,
                        foreground=self.COLOR_TEXT_MUTED,
                        padding=[22, 10],
                        font=("Helvetica", 11, "bold"))
        style.map("TNotebook.Tab",
                  background=[("selected", self.COLOR_CARD)],
                  foreground=[("selected", self.COLOR_GOLD_ITSX)])

        # Tablas modernas
        style.configure("Treeview",
                        background=self.COLOR_PANEL,
                        foreground=self.COLOR_TEXT,
                        fieldbackground=self.COLOR_PANEL,
                        rowheight=30,
                        font=("Helvetica", 10))
        style.configure("Treeview.Heading",
                        background=self.COLOR_CARD,
                        foreground=self.COLOR_ACCENT,
                        padding=[10, 6],
                        font=("Helvetica", 10, "bold"))
        style.map("Treeview", background=[("selected", "#0284C7")])

        # Combobox con alto contraste legible en modo oscuro
        style.configure("TCombobox",
                        fieldbackground=self.COLOR_CARD,
                        background=self.COLOR_CARD,
                        foreground=self.COLOR_TEXT,
                        selectbackground="#0284C7",
                        selectforeground=self.COLOR_TEXT,
                        arrowcolor=self.COLOR_TEXT)
        style.map("TCombobox",
                  fieldbackground=[("readonly", self.COLOR_CARD)],
                  foreground=[("readonly", self.COLOR_TEXT)])

    def _alternar_tema(self):
        """Cambia la paleta de toda la ventana principal y sus widgets existentes."""
        old_theme = self.tema
        self.tema = "claro" if old_theme == "oscuro" else "oscuro"
        colors = self._paletas_tema[old_theme]
        for name in ("COLOR_BG", "COLOR_PANEL", "COLOR_CARD", "COLOR_CARD_BORDER", "COLOR_TEXT",
                     "COLOR_TEXT_MUTED", "COLOR_GOLD_ITSX", "COLOR_GREEN", "COLOR_RED", "COLOR_ACCENT"):
            setattr(self, name, colors.get(getattr(self, name).upper(), getattr(self, name)))

        def recolorear(widget):
            try:
                options = widget.configure()
                for option in ("bg", "background", "fg", "foreground", "activebackground", "activeforeground",
                               "insertbackground", "selectbackground", "selectforeground", "highlightbackground"):
                    if option not in options:
                        continue
                    current = str(widget.cget(option)).upper()
                    replacement = colors.get(current)
                    if replacement:
                        widget.configure(**{option: replacement})
            except (tk.TclError, TypeError):
                pass
            for child in widget.winfo_children():
                recolorear(child)

        recolorear(self.root)
        self._setup_styles()

    def _build_header(self):
        header = tk.Frame(self.root, bg=self.COLOR_PANEL, height=82, padx=20, pady=10)
        header.pack(side=tk.TOP, fill=tk.X)

        # Lado izquierdo: Contenedor con Escudo ITSX y Títulos Oficiales
        left_box = tk.Frame(header, bg=self.COLOR_PANEL)
        left_box.pack(side=tk.LEFT, fill=tk.Y)

        # Escudo oficial de la escuela integrado directamente con fondo transparente
        if self.escudo_header_img:
            lbl_escudo = tk.Label(left_box, image=self.escudo_header_img, bg=self.COLOR_PANEL)
            lbl_escudo.pack(side=tk.LEFT, padx=(0, 16))
        else:
            lbl_icon = tk.Label(left_box, text="🏛️", font=("Helvetica", 30), bg=self.COLOR_PANEL)
            lbl_icon.pack(side=tk.LEFT, padx=(0, 14))

        # Textos Institucionales
        text_frame = tk.Frame(left_box, bg=self.COLOR_PANEL)
        text_frame.pack(side=tk.LEFT, fill=tk.Y)

        lbl_inst = tk.Label(
            text_frame,
            text="INSTITUTO TECNOLÓGICO SUPERIOR DE XALAPA",
            font=("Helvetica", 13, "bold"),
            fg=self.COLOR_GOLD_ITSX,
            bg=self.COLOR_PANEL
        )
        lbl_inst.pack(anchor=tk.W)

        lbl_sys = tk.Label(
            text_frame,
            text="SISTEMA BIOMÉTRICO INSTITUCIONAL | CONTROL DE ACCESO",
            font=("Helvetica", 12, "bold"),
            fg="#FFFFFF",
            bg=self.COLOR_PANEL
        )
        lbl_sys.pack(anchor=tk.W)

        lbl_sub = tk.Label(
            text_frame,
            text="Taller de Investigación II • Privacidad por Diseño (LFPDPPP) • Red ResNet-34",
            font=("Helvetica", 9),
            fg=self.COLOR_TEXT_MUTED,
            bg=self.COLOR_PANEL
        )
        lbl_sub.pack(anchor=tk.W)

        # Lado derecho: Sesión de usuario, Reloj en vivo y Status Badge
        right_box = tk.Frame(header, bg=self.COLOR_PANEL)
        right_box.pack(side=tk.RIGHT, fill=tk.Y)

        top_right_row = tk.Frame(right_box, bg=self.COLOR_PANEL)
        top_right_row.pack(anchor=tk.E, pady=(0, 4))

        self.lbl_clock = tk.Label(
            top_right_row,
            text="--:--:--  |  --/--/----",
            font=("Helvetica", 11, "bold"),
            fg=self.COLOR_ACCENT,
            bg=self.COLOR_PANEL
        )
        self.lbl_clock.pack(side=tk.LEFT, padx=(0, 12))

        self.btn_logout = tk.Button(
            top_right_row,
            text="🚪 Cerrar Sesión",
            font=("Helvetica", 9, "bold"),
            bg="#334155",
            fg="#ffffff",
            activebackground="#475569",
            relief=tk.FLAT,
            padx=10,
            pady=3,
            cursor="hand2",
            command=self._cerrar_sesion
        )
        self.btn_logout.pack(side=tk.LEFT, padx=(0, 0))

        # Badge de usuario y estado de base de datos
        badge = tk.Frame(right_box, bg=self.COLOR_CARD, padx=12, pady=4, bd=1, relief=tk.GROOVE)
        badge.pack(anchor=tk.E)

        self.lbl_user_badge = tk.Label(
            badge,
            text="👤 Sesión: Requerida",
            font=("Helvetica", 9, "bold"),
            fg=self.COLOR_GOLD_ITSX,
            bg=self.COLOR_CARD
        )
        self.lbl_user_badge.pack(side=tk.LEFT, padx=(0, 12))

        self.lbl_db_badge = tk.Label(
            badge,
            text=f"🟢 EN LÍNEA | MOTOR: {config.DB_ENGINE.upper()} | PADRÓN: {len(self.estudiantes)} ALUMNOS",
            font=("Helvetica", 9, "bold"),
            fg=self.COLOR_GREEN,
            bg=self.COLOR_CARD
        )
        self.lbl_db_badge.pack(side=tk.RIGHT)

    def _actualizar_reloj(self):
        """Actualiza el reloj institucional cada segundo."""
        ahora = datetime.now().strftime("%H:%M:%S  |  %d/%m/%Y")
        self.lbl_clock.config(text=ahora)
        self.root.after(1000, self._actualizar_reloj)

    def _mostrar_login(self):
        """Despliega la pantalla modal de inicio de sesión."""
        if not self.db.has_usuarios():
            dlg = PrimerInicioAdminDialog(self.root, self.db)
            self.root.wait_window(dlg)

        LoginDialog(
            parent=self.root,
            db=self.db,
            on_success=self._on_login_exitoso,
            on_cancel=self._on_login_cancelado
        )

    def _on_login_exitoso(self, usuario: Usuario):
        """Callback invocado cuando el usuario se autentica correctamente."""
        self.current_user = usuario
        self._aplicar_permisos_usuario()

        # Mostrar la ventana principal del sistema ahora que el usuario se autenticó
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

        # Iniciar cámara solo una vez después del login
        if not self._camera_started:
            self._iniciar_camara()
            self._camera_started = True

    def _on_login_cancelado(self):
        """Si el usuario cancela o cierra la ventana de login sin autenticarse, salir."""
        if not self.current_user:
            self._on_close()

    def _cerrar_sesion(self):
        """Cierra la sesión actual y solicita re-autenticación."""
        if messagebox.askyesno("Cerrar Sesión", "¿Está seguro de que desea cerrar la sesión actual?"):
            if self.current_user:
                self.db.log_auditoria(
                    self.current_user.username,
                    "CIERRE_SESION",
                    "SISTEMA",
                    f"Sesión cerrada por el usuario '{self.current_user.username}'",
                    "EXITO"
                )
            self.current_user = None
            self.lbl_user_badge.config(text="👤 Sesión: Requerida", fg=self.COLOR_RED)
            try:
                self.notebook.select(self.tab_acceso)
            except Exception:
                pass
            # Ocultar la ventana del sistema mientras se vuelve a iniciar sesión
            self.root.withdraw()
            self._mostrar_login()

    def _aplicar_permisos_usuario(self):
        """Aplica el Control de Acceso Basado en Roles (RBAC) en la interfaz gráfica."""
        if not self.current_user:
            return

        tabs_existentes = [self.notebook.tab(i, "text").strip() for i in range(self.notebook.index("end"))]

        if self.current_user.es_admin():
            self.lbl_user_badge.config(
                text=f"👑 Administrador: {self.current_user.username}",
                fg=self.COLOR_GOLD_ITSX
            )
            # Asegurar pestañas de administrador
            if not any("Configuración" in t for t in tabs_existentes):
                self.notebook.add(self.tab_configuracion, text="   ⚙️  Configuración   ")
            if not any("Seguridad" in t for t in tabs_existentes):
                self.notebook.add(self.tab_seguridad, text="   🔒  Seguridad y Auditoría   ")
        else:
            self.lbl_user_badge.config(
                text=f"👤 Operador: {self.current_user.username}",
                fg=self.COLOR_ACCENT
            )
            # Ocultar pestañas restringidas para el operador
            try:
                self.notebook.forget(self.tab_configuracion)
            except Exception:
                pass
            try:
                self.notebook.forget(self.tab_seguridad)
            except Exception:
                pass

    def _build_notebook(self):
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=15, pady=10)

        # Pestaña 1: Control de Acceso para Guardias
        self.tab_acceso = tk.Frame(self.notebook, bg=self.COLOR_BG)
        self.notebook.add(self.tab_acceso, text="   🛡️  Control de Acceso (En Vivo)   ")
        self._build_tab_acceso()

        # Pestaña 2: Registro Guiado (Biometría Primero)
        self.tab_registro = tk.Frame(self.notebook, bg=self.COLOR_BG)
        self.notebook.add(self.tab_registro, text="   👤  Registro de Estudiante (Biometría Primero)   ")
        self._build_tab_registro()

        # Pestaña 3: Bitácora y Padrón Institucional
        self.tab_bitacora = tk.Frame(self.notebook, bg=self.COLOR_BG)
        self.notebook.add(self.tab_bitacora, text="   📋  Bitácora y Padrón ITSX   ")
        self._build_tab_bitacora()

        # Pestaña 4: Configuración de Cámaras (Administración)
        self.tab_configuracion = tk.Frame(self.notebook, bg=self.COLOR_BG)
        self.notebook.add(self.tab_configuracion, text="   ⚙️  Configuración   ")
        self._build_tab_configuracion()

        # Pestaña 5: Seguridad y Auditoría (Admin)
        self.tab_seguridad = tk.Frame(self.notebook, bg=self.COLOR_BG)
        self.notebook.add(self.tab_seguridad, text="   🔒  Seguridad y Auditoría   ")
        self._build_tab_seguridad()

        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        self.root.bind("<F8>", self._abrir_registro_incidente)

    # -------------------------------------------------------------------------
    # PESTAÑA 1: CONTROL DE ACCESO EN VIVO (VIGILANCIA)
    # -------------------------------------------------------------------------
    def _build_tab_acceso(self):
        main_box = tk.Frame(self.tab_acceso, bg=self.COLOR_BG)
        main_box.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        # Panel derecho: Tarjeta de Acceso y KPIs para el Guardia (Empacado primero para reservar su espacio)
        right_panel = tk.Frame(main_box, bg=self.COLOR_BG, width=540, padx=16, pady=10)
        right_panel.pack(side=tk.RIGHT, fill=tk.Y, padx=(14, 0))
        right_panel.pack_propagate(False)

        # Panel izquierdo: Feed de Video (Ocupa el espacio restante sin desplazar al panel derecho)
        video_box = tk.Frame(main_box, bg=self.COLOR_PANEL, bd=1, relief=tk.SOLID)
        video_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 12))
        video_box.pack_propagate(False)

        v_head = tk.Frame(video_box, bg=self.COLOR_CARD, padx=14, pady=9)
        v_head.pack(fill=tk.X)
        tk.Label(v_head, text="📹 CÁMARA DEL PUNTO DE ACCESO (SENSOR BIOMÉTRICO)",
                 font=("Helvetica", 11, "bold"), fg="#ffffff", bg=self.COLOR_CARD).pack(side=tk.LEFT)

        self.lbl_gate_name = tk.Label(v_head, text="CASETA 1 - ACCESO PRINCIPAL ITSX",
                                      font=("Helvetica", 9, "bold"), fg=self.COLOR_GOLD_ITSX, bg=self.COLOR_CARD)
        self.lbl_gate_name.pack(side=tk.RIGHT)

        self.btn_reconectar_cam = tk.Button(
            v_head, text="📡 Reconectar / Red", font=("Helvetica", 9, "bold"),
            bg="#1E293B", fg=self.COLOR_GOLD_ITSX, activebackground="#334155", activeforeground="#ffffff",
            relief=tk.GROOVE, padx=8, pady=2, cursor="hand2",
            command=self._abrir_reconectar_camara
        )
        self.btn_reconectar_cam.pack(side=tk.RIGHT, padx=(0, 10))

        self.video_label_acceso = tk.Label(video_box, bg="#050811")
        self.video_label_acceso.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        # Tarjeta Gigante de Verificación
        self.card_frame = tk.Frame(
            right_panel, bg=self.COLOR_CARD, bd=2, relief=tk.GROOVE, padx=22, pady=24
        )
        self.card_frame.pack(fill=tk.X, pady=(0, 15))

        self.lbl_card_icon = tk.Label(
            self.card_frame, text="🛡️", font=("Helvetica", 46), bg=self.COLOR_CARD, fg=self.COLOR_ACCENT
        )
        self.lbl_card_icon.pack(pady=(0, 4))

        self.lbl_card_title = tk.Label(
            self.card_frame, text="ESPERANDO SUJETO",
            font=("Helvetica", 18, "bold"), fg=self.COLOR_TEXT, bg=self.COLOR_CARD
        )
        self.lbl_card_title.pack()

        self.lbl_card_subtitle = tk.Label(
            self.card_frame, text="Aproxime el rostro hacia el sensor biométrico",
            font=("Helvetica", 11), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD
        )
        self.lbl_card_subtitle.pack(pady=(0, 10))

        self.sep_card = tk.Frame(self.card_frame, bg=self.COLOR_CARD_BORDER, height=2)
        self.sep_card.pack(fill=tk.X, pady=12)

        # Rejilla de información del alumno
        self.info_grid = tk.Frame(self.card_frame, bg=self.COLOR_CARD)
        self.info_grid.pack(fill=tk.X)

        self.lbl_card_name = tk.Label(
            self.info_grid, text="Alumno: ---", font=("Helvetica", 14, "bold"),
            fg="#ffffff", bg=self.COLOR_CARD, anchor=tk.W
        )
        self.lbl_card_name.pack(fill=tk.X, pady=4)

        self.lbl_card_mat = tk.Label(
            self.info_grid, text="Matrícula: ---", font=("Helvetica", 13, "bold"),
            fg="#ffffff", bg=self.COLOR_CARD, anchor=tk.W
        )
        self.lbl_card_mat.pack(fill=tk.X, pady=4)

        self.lbl_card_car = tk.Label(
            self.info_grid, text="Carrera: ---", font=("Helvetica", 12),
            fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD, anchor=tk.W, wraplength=480, justify=tk.LEFT
        )
        self.lbl_card_car.pack(fill=tk.X, pady=4)

        self.lbl_card_metric = tk.Label(
            self.info_grid, text="Distancia L2: ---", font=("Helvetica", 11, "bold"),
            fg=self.COLOR_ACCENT, bg=self.COLOR_CARD, anchor=tk.W
        )
        self.lbl_card_metric.pack(fill=tk.X, pady=4)

        # Panel de Contadores / KPIs del Día
        kpi_frame = tk.Frame(right_panel, bg=self.COLOR_PANEL, padx=14, pady=14, bd=1, relief=tk.SOLID)
        kpi_frame.pack(fill=tk.X, pady=(0, 15))

        tk.Label(kpi_frame, text="REGISTRO DE FLUJO DE ACCESO (HOY)",
                 font=("Helvetica", 10, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL).pack(anchor=tk.W, pady=(0, 10))

        kpi_cols = tk.Frame(kpi_frame, bg=self.COLOR_PANEL)
        kpi_cols.pack(fill=tk.X)

        # Caja Autorizados
        b_auth = tk.Frame(kpi_cols, bg="#064E3B", padx=12, pady=10, bd=1, relief=tk.GROOVE)
        b_auth.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 6))
        tk.Label(b_auth, text="AUTORIZADOS", font=("Helvetica", 9, "bold"), fg=self.COLOR_GREEN, bg="#064E3B").pack()
        self.lbl_count_auth = tk.Label(b_auth, text="0", font=("Helvetica", 22, "bold"), fg="#ffffff", bg="#064E3B")
        self.lbl_count_auth.pack()

        # Caja Denegados
        b_den = tk.Frame(kpi_cols, bg="#4C1D24", padx=12, pady=10, bd=1, relief=tk.GROOVE)
        b_den.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=(6, 0))
        tk.Label(b_den, text="DENEGADOS", font=("Helvetica", 9, "bold"), fg=self.COLOR_RED, bg="#4C1D24").pack()
        self.lbl_count_den = tk.Label(b_den, text="0", font=("Helvetica", 22, "bold"), fg="#ffffff", bg="#4C1D24")
        self.lbl_count_den.pack()

        # Botones de Acción de Guardia
        btn_incidente = tk.Button(
            right_panel, text="🚨  Registrar Incidencia / Acceso Manual (F8)", font=("Helvetica", 11, "bold"),
            bg="#991B1B", fg="#ffffff", activebackground="#B91C1C", activeforeground="#ffffff",
            relief=tk.FLAT, pady=10, cursor="hand2", command=self._abrir_registro_incidente
        )
        btn_incidente.pack(fill=tk.X, pady=(0, 8))

        btn_reload = tk.Button(
            right_panel, text="🔄  Sincronizar Base de Datos", font=("Helvetica", 11, "bold"),
            bg=self.COLOR_CARD, fg="#ffffff", activebackground="#334155", activeforeground="#ffffff",
            relief=tk.FLAT, pady=9, cursor="hand2", command=self._recargar_alumnos
        )
        btn_reload.pack(fill=tk.X, pady=(0, 8))

        btn_go_reg = tk.Button(
            right_panel, text="➕  Registrar Nuevo Alumno", font=("Helvetica", 11, "bold"),
            bg=self.COLOR_GOLD_ITSX, fg="#0F172A", activebackground="#D97706", activeforeground="#0F172A",
            relief=tk.FLAT, pady=10, cursor="hand2",
            command=lambda: self.notebook.select(1)
        )
        btn_go_reg.pack(fill=tk.X)

    # -------------------------------------------------------------------------
    # PESTAÑA 2: REGISTRO "BIOMETRÍA PRIMERO" (INSTITUCIONAL)
    # -------------------------------------------------------------------------
    def _build_tab_registro(self):
        main_box = tk.Frame(self.tab_registro, bg=self.COLOR_BG)
        main_box.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        # Panel derecho: Flujo Guiado Institucional (Empacado primero para reservar su espacio)
        right_panel = tk.Frame(main_box, bg=self.COLOR_PANEL, width=640, padx=22, pady=16)
        right_panel.pack(side=tk.RIGHT, fill=tk.Y, padx=(14, 0))
        right_panel.pack_propagate(False)

        # Panel izquierdo: Video para captura biométrica (Ocupa el espacio restante)
        video_box = tk.Frame(main_box, bg=self.COLOR_PANEL, bd=1, relief=tk.SOLID)
        video_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 12))
        video_box.pack_propagate(False)

        v_head = tk.Frame(video_box, bg=self.COLOR_CARD, padx=14, pady=9)
        v_head.pack(fill=tk.X)
        tk.Label(v_head, text="📸 ENROLAMIENTO BIOMÉTRICO (MODO ESPEJO CON MALLA FACIAL)",
                 font=("Helvetica", 11, "bold"), fg="#ffffff", bg=self.COLOR_CARD).pack(side=tk.LEFT)

        self.video_label_registro = tk.Label(video_box, bg="#050811")
        self.video_label_registro.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        # Barra superior con Título y BOTÓN PERMANENTE DE NUEVO REGISTRO / LIMPIAR
        top_bar = tk.Frame(right_panel, bg=self.COLOR_PANEL)
        top_bar.pack(fill=tk.X, pady=(0, 10))

        title_box = tk.Frame(top_bar, bg=self.COLOR_PANEL)
        title_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        tk.Label(title_box, text="ENROLAMIENTO INSTITUCIONAL", font=("Helvetica", 14, "bold"),
                 fg=self.COLOR_GOLD_ITSX, bg=self.COLOR_PANEL).pack(anchor=tk.W)
        tk.Label(title_box, text="Validación con Base Escolar y Registro de Invitados",
                 font=("Helvetica", 9), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL).pack(anchor=tk.W)

        # Botón permanente para volver a registrar / limpiar formulario
        self.btn_reset_registro = tk.Button(
            top_bar, text="🔄 Nuevo Registro", font=("Helvetica", 10, "bold"),
            bg="#D97706", fg="#0F172A", activebackground="#F59E0B", activeforeground="#0F172A",
            relief=tk.FLAT, padx=14, pady=6, cursor="hand2",
            command=self._limpiar_formulario_registro
        )
        self.btn_reset_registro.pack(side=tk.RIGHT, pady=2)

        # =====================================================================
        # SELECTOR DE MODALIDAD (Comunidad ITSX vs Invitado/Proveedor)
        # =====================================================================
        sel_box = tk.Frame(right_panel, bg=self.COLOR_CARD, padx=14, pady=10, bd=1, relief=tk.SOLID)
        sel_box.pack(fill=tk.X, pady=(0, 10))

        tk.Label(sel_box, text="Tipo de Persona a Registrar:*", font=("Helvetica", 10, "bold"),
                 fg=self.COLOR_GOLD_ITSX, bg=self.COLOR_CARD).pack(anchor=tk.W, pady=(0, 6))

        f_radios = tk.Frame(sel_box, bg=self.COLOR_CARD)
        f_radios.pack(fill=tk.X)

        self.rb_escolar = tk.Radiobutton(
            f_radios, text="🎓  Comunidad ITSX  (Alumno / Docente / Personal)",
            variable=self.var_tipo_registro, value="escolar",
            font=("Helvetica", 10, "bold"), bg=self.COLOR_CARD, fg=self.COLOR_TEXT,
            selectcolor="#0B1120", activebackground=self.COLOR_CARD, activeforeground=self.COLOR_TEXT,
            command=self._on_cambio_tipo_registro
        )
        self.rb_escolar.pack(anchor=tk.W, pady=(2, 4))

        self.rb_invitado = tk.Radiobutton(
            f_radios, text="👤  Invitado / Proveedor / Visita Externa",
            variable=self.var_tipo_registro, value="invitado",
            font=("Helvetica", 10, "bold"), bg=self.COLOR_CARD, fg=self.COLOR_TEXT,
            selectcolor="#0B1120", activebackground=self.COLOR_CARD, activeforeground=self.COLOR_TEXT,
            command=self._on_cambio_tipo_registro
        )
        self.rb_invitado.pack(anchor=tk.W, pady=(0, 2))

        # =====================================================================
        # PASO 1: Identificación y Validación
        # =====================================================================
        self.step1_box = tk.LabelFrame(
            right_panel, text="  PASO 1: Identificación y Validación del Sujeto  ",
            font=("Helvetica", 10, "bold"), fg=self.COLOR_ACCENT, bg=self.COLOR_PANEL, padx=14, pady=10
        )
        self.step1_box.pack(fill=tk.X, pady=(0, 10))

        # --- A) SUBFRAME PARA COMUNIDAD ITSX (Búsqueda en Base Escolar) ---
        self.frame_modo_escolar = tk.Frame(self.step1_box, bg=self.COLOR_PANEL)
        self.frame_modo_escolar.pack(fill=tk.X)

        tk.Label(self.frame_modo_escolar, text="Número de Control o Clave Institucional:*",
                 font=("Helvetica", 10, "bold"), fg=self.COLOR_TEXT, bg=self.COLOR_PANEL).pack(anchor=tk.W, pady=(0, 3))

        f_search_row = tk.Frame(self.frame_modo_escolar, bg=self.COLOR_PANEL)
        f_search_row.pack(fill=tk.X, pady=(0, 6))

        self.ent_matricula = tk.Entry(
            f_search_row, font=("Helvetica", 12, "bold"), bg=self.COLOR_CARD,
            fg="#ffffff", insertbackground=self.COLOR_ACCENT, bd=6, relief=tk.FLAT
        )
        self.ent_matricula.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        self.ent_matricula.bind("<Return>", lambda event: self._accion_buscar_escolar())

        self.btn_buscar_escolar = tk.Button(
            f_search_row, text="🔍 Buscar en Base Escolar", font=("Helvetica", 10, "bold"),
            bg="#0284C7", fg="#ffffff", activebackground="#0369A1", activeforeground="#ffffff",
            relief=tk.FLAT, padx=14, pady=6, cursor="hand2", command=self._accion_buscar_escolar
        )
        self.btn_buscar_escolar.pack(side=tk.RIGHT)

        # Estado informativo de la búsqueda escolar
        self.lbl_escolar_status = tk.Label(
            self.frame_modo_escolar,
            text="ℹ️ Ingrese el número de control (ej. 208O0123 / DOC-1025) y presione 'Buscar'.",
            font=("Helvetica", 10, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD,
            padx=12, pady=8, bd=1, relief=tk.SOLID, wraplength=570, justify=tk.LEFT
        )
        self.lbl_escolar_status.pack(fill=tk.X, pady=(0, 8))

        # Campos autocompletados desde la base escolar
        f_auto = tk.Frame(self.frame_modo_escolar, bg=self.COLOR_CARD, padx=12, pady=10, bd=1, relief=tk.GROOVE)
        f_auto.pack(fill=tk.X)

        tk.Label(f_auto, text="Nombre Completo:", font=("Helvetica", 10, "bold"),
                 fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).grid(row=0, column=0, sticky=tk.W, pady=4)
        self.ent_nombre = tk.Entry(f_auto, font=("Helvetica", 11, "bold"), bg=self.COLOR_PANEL, fg="#ffffff",
                                   readonlybackground=self.COLOR_PANEL, state="readonly", bd=5, relief=tk.FLAT)
        self.ent_nombre.grid(row=0, column=1, sticky=tk.EW, padx=(8, 0), pady=4)

        tk.Label(f_auto, text="Rol Institucional:", font=("Helvetica", 10, "bold"),
                 fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).grid(row=1, column=0, sticky=tk.W, pady=4)
        self.ent_tipo_persona = tk.Entry(f_auto, font=("Helvetica", 11, "bold"), bg=self.COLOR_PANEL, fg=self.COLOR_ACCENT,
                                         readonlybackground=self.COLOR_PANEL, state="readonly", bd=5, relief=tk.FLAT)
        self.ent_tipo_persona.grid(row=1, column=1, sticky=tk.EW, padx=(8, 0), pady=4)

        tk.Label(f_auto, text="Carrera / Área:", font=("Helvetica", 10, "bold"),
                 fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD).grid(row=2, column=0, sticky=tk.W, pady=4)
        self.ent_carrera = tk.Entry(f_auto, font=("Helvetica", 11, "bold"), bg=self.COLOR_PANEL, fg="#ffffff",
                                    readonlybackground=self.COLOR_PANEL, state="readonly", bd=5, relief=tk.FLAT)
        self.ent_carrera.grid(row=2, column=1, sticky=tk.EW, padx=(8, 0), pady=4)
        f_auto.columnconfigure(1, weight=1)

        # Combobox auxiliar para mantener compatibilidad con métodos existentes
        self.cmb_carrera = ttk.Combobox(self.frame_modo_escolar, values=CARRERAS_ITSX)
        self.cmb_carrera.configure(state="readonly")
        self.cmb_carrera.set("Ingeniería en Sistemas Computacionales")

        # --- B) SUBFRAME PARA INVITADOS / PROVEEDORES (Sin base escolar) ---
        self.frame_modo_invitado = tk.Frame(self.step1_box, bg=self.COLOR_PANEL)
        # Se empaca cuando el modo es invitado

        f_folio_row = tk.Frame(self.frame_modo_invitado, bg=self.COLOR_PANEL)
        f_folio_row.pack(fill=tk.X, pady=(0, 6))
        tk.Label(f_folio_row, text="Folio de Visitante:", font=("Helvetica", 10, "bold"),
                 fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL).pack(side=tk.LEFT)
        self.ent_matricula_inv = tk.Entry(f_folio_row, font=("Helvetica", 11, "bold"),
                                          bg=self.COLOR_PANEL, fg=self.COLOR_GOLD_ITSX,
                                          readonlybackground=self.COLOR_PANEL, state="readonly", width=18, bd=4, relief=tk.FLAT)
        self.ent_matricula_inv.pack(side=tk.LEFT, padx=8)

        tk.Label(self.frame_modo_invitado, text="Nombre Completo del Invitado / Proveedor:*",
                 font=("Helvetica", 10, "bold"), fg=self.COLOR_TEXT, bg=self.COLOR_PANEL).pack(anchor=tk.W, pady=(4, 2))
        self.ent_nombre_inv = tk.Entry(self.frame_modo_invitado, font=("Helvetica", 11, "bold"),
                                       bg=self.COLOR_CARD, fg="#ffffff", insertbackground=self.COLOR_ACCENT, bd=6, relief=tk.FLAT)
        self.ent_nombre_inv.pack(fill=tk.X, pady=(0, 6))

        tk.Label(self.frame_modo_invitado, text="Asunto / Motivo de Visita:*",
                 font=("Helvetica", 10, "bold"), fg=self.COLOR_TEXT, bg=self.COLOR_PANEL).pack(anchor=tk.W, pady=(4, 2))
        self.ent_asunto_inv = ttk.Combobox(
            self.frame_modo_invitado,
            font=("Helvetica", 11),
            values=MOTIVOS_VISITA,
            state="readonly"
        )
        self.ent_asunto_inv.set("Invitado")
        self.ent_asunto_inv.pack(fill=tk.X, pady=(0, 6))
        self.ent_asunto_inv.bind("<<ComboboxSelected>>", self._actualizar_campo_otro_motivo)

        self.frm_otro_motivo = tk.Frame(self.frame_modo_invitado, bg=self.COLOR_PANEL)
        tk.Label(
            self.frm_otro_motivo, text="Especifique el motivo de visita:*",
            font=("Helvetica", 9, "bold"), fg=self.COLOR_TEXT, bg=self.COLOR_PANEL
        ).pack(anchor=tk.W, pady=(0, 2))
        self.ent_otro_motivo = tk.Entry(
            self.frm_otro_motivo, font=("Helvetica", 10), bg=self.COLOR_CARD,
            fg="#ffffff", insertbackground=self.COLOR_ACCENT, bd=6, relief=tk.FLAT
        )
        self.ent_otro_motivo.pack(fill=tk.X, pady=(0, 6))

        tk.Label(self.frame_modo_invitado, text="Empresa o Procedencia (Opcional):",
                 font=("Helvetica", 9, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL).pack(anchor=tk.W, pady=(3, 2))
        self.ent_empresa_inv = tk.Entry(self.frame_modo_invitado, font=("Helvetica", 10),
                                        bg=self.COLOR_CARD, fg="#ffffff", insertbackground=self.COLOR_ACCENT, bd=6, relief=tk.FLAT)
        self.ent_empresa_inv.pack(fill=tk.X, pady=(0, 6))

        # =====================================================================
        # PASO 2: Enrolamiento Biométrico Facial
        # =====================================================================
        self.step2_box = tk.LabelFrame(
            right_panel, text="  PASO 2: Enrolamiento Biométrico Facial  ",
            font=("Helvetica", 10, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL, padx=14, pady=10
        )
        self.step2_box.pack(fill=tk.X, pady=(0, 10))

        self.btn_escanear = tk.Button(
            self.step2_box, text="📸  Escanear Rostro del Candidato",
            font=("Helvetica", 11, "bold"), bg="#0284C7", fg="#ffffff",
            activebackground="#0369A1", activeforeground="#ffffff",
            relief=tk.FLAT, pady=11, cursor="hand2", command=self._accion_escanear_rostro
        )
        self.btn_escanear.pack(fill=tk.X, pady=2)

        self.lbl_scan_result = tk.Label(
            self.step2_box,
            text="Coloque a la persona de frente al sensor y presione 'Escanear Rostro'.",
            font=("Helvetica", 10, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD,
            padx=12, pady=8, bd=1, relief=tk.SOLID, wraplength=570, justify=tk.LEFT
        )
        self.lbl_scan_result.pack(fill=tk.X, pady=4)

        # =====================================================================
        # PASO 3: Consentimiento Legal y Guardado
        # =====================================================================
        self.step3_box = tk.LabelFrame(
            right_panel, text="  PASO 3: Consentimiento LFPDPPP y Guardado  ",
            font=("Helvetica", 10, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL, padx=14, pady=10
        )
        self.step3_box.pack(fill=tk.X, pady=(0, 8))

        # Consentimiento Informado (LFPDPPP)
        self.var_consentimiento = tk.BooleanVar(value=False)
        f_consent = tk.Frame(self.step3_box, bg=self.COLOR_PANEL)
        f_consent.pack(fill=tk.X, pady=(0, 8))
        self.chk_consentimiento = tk.Checkbutton(
            f_consent, text="Acepto el Aviso de Privacidad Integral (LFPDPPP)",
            variable=self.var_consentimiento, font=("Helvetica", 10, "bold"),
            bg=self.COLOR_PANEL, fg=self.COLOR_TEXT, selectcolor=self.COLOR_CARD,
            activebackground=self.COLOR_PANEL, activeforeground=self.COLOR_TEXT
        )
        self.chk_consentimiento.pack(side=tk.LEFT)
        self.btn_ver_aviso = tk.Button(
            f_consent, text="📄 Ver Aviso Legal", font=("Helvetica", 10, "underline"),
            bg=self.COLOR_PANEL, fg=self.COLOR_ACCENT, bd=0, cursor="hand2",
            command=self._abrir_modal_aviso_privacidad
        )
        self.btn_ver_aviso.pack(side=tk.LEFT, padx=8)

        # Botón Guardar
        self.btn_guardar = tk.Button(
            self.step3_box, text="💾  Guardar en Padrón (1024 bytes cifrados)",
            font=("Helvetica", 12, "bold"), bg=self.COLOR_GREEN, fg="#ffffff",
            activebackground="#059669", activeforeground="#ffffff",
            relief=tk.FLAT, pady=12, cursor="hand2", state=tk.DISABLED,
            command=self._accion_guardar_registro
        )
        self.btn_guardar.pack(fill=tk.X)

        # Botón para registrar a otra persona (aparece tras éxito)
        self.btn_otro_registro = tk.Button(
            self.step3_box, text="➕  Registrar a Otra Persona",
            font=("Helvetica", 11, "bold"), bg=self.COLOR_ACCENT, fg="#0F172A",
            activebackground="#0284C7", activeforeground="#ffffff",
            relief=tk.FLAT, pady=10, cursor="hand2",
            command=self._limpiar_formulario_registro
        )

    # -------------------------------------------------------------------------
    # PESTAÑA 3: BITÁCORA Y PADRÓN INSTITUCIONAL
    # -------------------------------------------------------------------------
    def _build_tab_bitacora(self):
        main_box = tk.Frame(self.tab_bitacora, bg=self.COLOR_BG, padx=15, pady=15)
        main_box.pack(fill=tk.BOTH, expand=True)

        toolbar = tk.Frame(main_box, bg=self.COLOR_BG)
        toolbar.pack(fill=tk.X, pady=(0, 12))

        tk.Label(toolbar, text="AUDITORÍA DE ACCESOS Y PADRÓN DE ESTUDIANTES",
                 font=("Helvetica", 13, "bold"), fg=self.COLOR_GOLD_ITSX, bg=self.COLOR_BG).pack(side=tk.LEFT)

        btn_export_excel = tk.Button(
            toolbar, text="📊  Exportar a Excel (.xlsx)", font=("Helvetica", 10, "bold"),
            bg="#10B981", fg="#ffffff", relief=tk.FLAT, padx=14, pady=6, cursor="hand2",
            command=self._exportar_excel
        )
        btn_export_excel.pack(side=tk.RIGHT, padx=5)

        btn_refresh = tk.Button(
            toolbar, text="🔄  Actualizar", font=("Helvetica", 10, "bold"),
            bg=self.COLOR_PANEL, fg="#ffffff", relief=tk.FLAT, padx=14, pady=6, cursor="hand2",
            command=self._cargar_tablas_bitacora
        )
        btn_refresh.pack(side=tk.RIGHT, padx=5)

        btn_manual = tk.Button(
            toolbar, text="📝  Autorizar manualmente (contingencia)",
            font=("Helvetica", 9, "bold"), bg="#B45309", fg="#ffffff",
            relief=tk.FLAT, padx=12, pady=6, cursor="hand2",
            command=self._autorizar_acceso_manual
        )
        btn_manual.pack(side=tk.RIGHT, padx=5)

        # Tablas con división horizontal
        paned = tk.PanedWindow(main_box, orient=tk.HORIZONTAL, bg=self.COLOR_BG, sashwidth=5)
        paned.pack(fill=tk.BOTH, expand=True)

        # Tabla de Accesos
        f_left = tk.Frame(paned, bg=self.COLOR_PANEL, padx=12, pady=12)
        paned.add(f_left, minsize=520)

        tk.Label(f_left, text="BITÁCORA EN TIEMPO REAL (ÚLTIMOS 100 REGISTROS)", font=("Helvetica", 10, "bold"),
                 fg=self.COLOR_ACCENT, bg=self.COLOR_PANEL).pack(anchor=tk.W, pady=(0, 6))

        # Barra de Filtros de Accesos Avanzada (PB-07)
        filter_box = tk.LabelFrame(
            f_left, text=" 🔍 Filtros de Búsqueda Avanzada (PB-07) ",
            font=("Helvetica", 8, "bold"), fg=self.COLOR_GOLD_ITSX, bg=self.COLOR_PANEL,
            padx=8, pady=6
        )
        filter_box.pack(fill=tk.X, pady=(0, 8))

        row1 = tk.Frame(filter_box, bg=self.COLOR_PANEL)
        row1.pack(fill=tk.X, pady=(0, 4))

        tk.Label(row1, text="Estado:", font=("Helvetica", 8, "bold"), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL).pack(side=tk.LEFT)
        self.cmb_filtro_estado = ttk.Combobox(
            row1, values=["Todos", "✓ AUTORIZADO", "✗ DENEGADO"], width=13, font=("Helvetica", 8), state="readonly"
        )
        self.cmb_filtro_estado.set("Todos")
        self.cmb_filtro_estado.pack(side=tk.LEFT, padx=(4, 8))
        self.cmb_filtro_estado.bind("<<ComboboxSelected>>", lambda e: self._filtrar_accesos())

        tk.Label(row1, text="F. Ini (AAAA-MM-DD):", font=("Helvetica", 8), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL).pack(side=tk.LEFT)
        self.ent_filtro_fecha_ini = tk.Entry(
            row1, font=("Helvetica", 8), width=10, bg=self.COLOR_CARD, fg="#ffffff",
            insertbackground="#fff", bd=2, relief=tk.FLAT
        )
        self.ent_filtro_fecha_ini.pack(side=tk.LEFT, padx=(2, 6))
        self.ent_filtro_fecha_ini.bind("<KeyRelease>", lambda e: self._filtrar_accesos())

        tk.Label(row1, text="F. Fin:", font=("Helvetica", 8), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL).pack(side=tk.LEFT)
        self.ent_filtro_fecha_fin = tk.Entry(
            row1, font=("Helvetica", 8), width=10, bg=self.COLOR_CARD, fg="#ffffff",
            insertbackground="#fff", bd=2, relief=tk.FLAT
        )
        self.ent_filtro_fecha_fin.pack(side=tk.LEFT, padx=(2, 0))
        self.ent_filtro_fecha_fin.bind("<KeyRelease>", lambda e: self._filtrar_accesos())

        row2 = tk.Frame(filter_box, bg=self.COLOR_PANEL)
        row2.pack(fill=tk.X)

        tk.Label(row2, text="H. Ini (HH:MM):", font=("Helvetica", 8), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL).pack(side=tk.LEFT)
        self.ent_filtro_hora_ini = tk.Entry(
            row2, font=("Helvetica", 8), width=6, bg=self.COLOR_CARD, fg="#ffffff",
            insertbackground="#fff", bd=2, relief=tk.FLAT
        )
        self.ent_filtro_hora_ini.pack(side=tk.LEFT, padx=(2, 6))
        self.ent_filtro_hora_ini.bind("<KeyRelease>", lambda e: self._filtrar_accesos())

        tk.Label(row2, text="H. Fin:", font=("Helvetica", 8), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL).pack(side=tk.LEFT)
        self.ent_filtro_hora_fin = tk.Entry(
            row2, font=("Helvetica", 8), width=6, bg=self.COLOR_CARD, fg="#ffffff",
            insertbackground="#fff", bd=2, relief=tk.FLAT
        )
        self.ent_filtro_hora_fin.pack(side=tk.LEFT, padx=(2, 6))
        self.ent_filtro_hora_fin.bind("<KeyRelease>", lambda e: self._filtrar_accesos())

        tk.Label(row2, text="Buscar:", font=("Helvetica", 8), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL).pack(side=tk.LEFT)
        self.ent_buscar_acceso = tk.Entry(
            row2, font=("Helvetica", 8), bg=self.COLOR_CARD, fg="#ffffff",
            insertbackground="#fff", bd=2, relief=tk.FLAT
        )
        self.ent_buscar_acceso.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(2, 6))
        self.ent_buscar_acceso.bind("<KeyRelease>", lambda e: self._filtrar_accesos())

        btn_buscar = tk.Button(
            row2, text="🔍 Buscar", font=("Helvetica", 8, "bold"),
            bg=self.COLOR_ACCENT, fg="#0F172A", activebackground="#38BDF8", activeforeground="#0F172A",
            relief=tk.FLAT, padx=6, pady=2, cursor="hand2", command=self._filtrar_accesos
        )
        btn_buscar.pack(side=tk.LEFT, padx=(0, 4))

        btn_limpiar = tk.Button(
            row2, text="🔄 Limpiar", font=("Helvetica", 8),
            bg="#475569", fg="#ffffff", activebackground="#64748B", activeforeground="#ffffff",
            relief=tk.FLAT, padx=6, pady=2, cursor="hand2", command=self._limpiar_filtros_accesos
        )
        btn_limpiar.pack(side=tk.LEFT, padx=(0, 4))

        self.lbl_aviso_filtro_accesos = tk.Label(
            filter_box, text="", font=("Helvetica", 8, "bold"), fg=self.COLOR_GOLD_ITSX, bg=self.COLOR_PANEL
        )
        self.lbl_aviso_filtro_accesos.pack(anchor=tk.W, pady=(2, 0))

        cols_acc = ("id", "fecha", "matricula", "nombre", "dist", "estado")
        self.tree_accesos = ttk.Treeview(f_left, columns=cols_acc, show="headings", height=16)
        self.tree_accesos.heading("id", text="ID")
        self.tree_accesos.heading("fecha", text="Fecha / Hora")
        self.tree_accesos.heading("matricula", text="Matrícula")
        self.tree_accesos.heading("nombre", text="Nombre")
        self.tree_accesos.heading("dist", text="Distancia L2")
        self.tree_accesos.heading("estado", text="Estado")

        self.tree_accesos.column("id", width=45, anchor=tk.CENTER)
        self.tree_accesos.column("fecha", width=145)
        self.tree_accesos.column("matricula", width=95, anchor=tk.CENTER)
        self.tree_accesos.column("nombre", width=140)
        self.tree_accesos.column("dist", width=85, anchor=tk.CENTER)
        self.tree_accesos.column("estado", width=100, anchor=tk.CENTER)

        scroll_acc = ttk.Scrollbar(f_left, orient=tk.VERTICAL, command=self.tree_accesos.yview)
        self.tree_accesos.configure(yscroll=scroll_acc.set)
        self.tree_accesos.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll_acc.pack(side=tk.RIGHT, fill=tk.Y)

        # Tabla de Padrón de Alumnos
        f_right = tk.Frame(paned, bg=self.COLOR_PANEL, padx=12, pady=12)
        paned.add(f_right, minsize=460)

        r_top = tk.Frame(f_right, bg=self.COLOR_PANEL)
        r_top.pack(fill=tk.X, pady=(0, 6))
        tk.Label(r_top, text="PADRÓN BIOMÉTRICO (COMUNIDAD ITSX E INVITADOS)", font=("Helvetica", 10, "bold"),
                 fg=self.COLOR_GOLD_ITSX, bg=self.COLOR_PANEL).pack(side=tk.LEFT)

        # Buscador de Alumnos
        filter_bar_est = tk.Frame(f_right, bg=self.COLOR_PANEL)
        filter_bar_est.pack(fill=tk.X, pady=(0, 6))
        tk.Label(filter_bar_est, text="Buscar persona:", font=("Helvetica", 9), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL).pack(side=tk.LEFT)
        self.ent_buscar_estudiante = tk.Entry(filter_bar_est, font=("Helvetica", 9), bg=self.COLOR_CARD, fg="#ffffff", insertbackground="#fff", bd=3, relief=tk.FLAT)
        self.ent_buscar_estudiante.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 0))
        self.ent_buscar_estudiante.bind("<KeyRelease>", lambda e: self._filtrar_estudiantes())
        self.lbl_aviso_filtro_estudiantes = tk.Label(
            f_right, text="", font=("Helvetica", 8, "bold"), fg=self.COLOR_GOLD_ITSX, bg=self.COLOR_PANEL
        )
        self.lbl_aviso_filtro_estudiantes.pack(anchor=tk.W, pady=(0, 4))

        cols_est = ("id", "matricula", "nombre", "carrera", "tam", "accion")
        self._padron_action_buttons = {}
        self.tree_estudiantes = ttk.Treeview(f_right, columns=cols_est, show="headings", height=16)
        self.tree_estudiantes.heading("id", text="ID")
        self.tree_estudiantes.heading("matricula", text="Matrícula")
        self.tree_estudiantes.heading("nombre", text="Nombre")
        self.tree_estudiantes.heading("carrera", text="Carrera")
        self.tree_estudiantes.heading("tam", text="Tam. Vector")
        self.tree_estudiantes.heading("accion", text="Acción")

        self.tree_estudiantes.column("id", width=40, anchor=tk.CENTER)
        self.tree_estudiantes.column("matricula", width=95, anchor=tk.CENTER)
        self.tree_estudiantes.column("nombre", width=140)
        self.tree_estudiantes.column("carrera", width=130)
        self.tree_estudiantes.column("tam", width=85, anchor=tk.CENTER)
        self.tree_estudiantes.column("accion", width=150, anchor=tk.CENTER, stretch=False)
        self.scroll_estudiantes = ttk.Scrollbar(f_right, orient=tk.VERTICAL, command=self._scroll_padron)
        self.tree_estudiantes.configure(yscrollcommand=self._actualizar_scroll_padron)
        self.tree_estudiantes.bind("<Configure>", lambda _e: self.root.after_idle(self._reposicionar_acciones_padron), add="+")
        self.tree_estudiantes.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.scroll_estudiantes.pack(side=tk.RIGHT, fill=tk.Y)

    def _build_statusbar(self):
        bar = tk.Frame(self.root, bg=self.COLOR_PANEL, height=28, padx=16)
        bar.pack(side=tk.BOTTOM, fill=tk.X)

        self.lbl_status = tk.Label(
            bar, text="🟢 Sistema Biométrico ITSX Operativo | Red Neuronal ResNet-34 en línea",
            font=("Helvetica", 9), fg=self.COLOR_GREEN, bg=self.COLOR_PANEL
        )
        self.lbl_status.pack(side=tk.LEFT)

        lbl_legal = tk.Label(
            bar, text="Normativa LFPDPPP: CERO imágenes de rostros almacenadas en disco ni BD",
            font=("Helvetica", 9), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL
        )
        lbl_legal.pack(side=tk.RIGHT)

    # -------------------------------------------------------------------------
    # MOTOR DE CÁMARA Y VIDEO
    # -------------------------------------------------------------------------
    def _iniciar_camara(self):
        try:
            self._cam_connecting_start_time = time.time()
            self.lbl_status.config(
                text=f"📡 Conectando con la cámara '{self.nombre_camara_activa}'...",
                fg=self.COLOR_GOLD_ITSX
            )
            # Iniciar inmediatamente el loop de GUI para que las animaciones corran fluidas
            self._loop_camara()

            # Conexión en hilo de fondo para NO congelar la interfaz con el timeout de FFmpeg
            def _tarea_inicio():
                try:
                    nueva_cap = ThreadedCamera(self.video_source)
                    exito = nueva_cap.start()
                    if exito:
                        def _on_exito():
                            self.cap = nueva_cap
                            self.is_camera_running = True
                            if hasattr(self, "lbl_gate_name"):
                                self.lbl_gate_name.config(text=f"SENSOR: {self.nombre_camara_activa.upper()}")
                            self.lbl_status.config(
                                text=f"🟢 Transmitiendo en vivo desde: {self.nombre_camara_activa} | ResNet-34 en línea",
                                fg=self.COLOR_GREEN
                            )
                            self._iniciar_vision_thread()
                        self.root.after(0, _on_exito)
                    else:
                        nueva_cap.release()
                        def _on_fallo():
                            self.cap = None
                            self.lbl_status.config(
                                text=f"⚠️ No se pudo acceder a la fuente de video '{self.nombre_camara_activa}'.",
                                fg=self.COLOR_GOLD_ITSX
                            )
                        self.root.after(0, _on_fallo)
                except Exception as e:
                    print(f"[!] Error iniciando cámara en segundo plano: {e}")

            threading.Thread(target=_tarea_inicio, daemon=True).start()
        except Exception as e:
            self.lbl_status.config(text=f"[-] Error al abrir video: {e}", fg=self.COLOR_RED)

    def _cambiar_fuente_camara(self, nueva_fuente, nombre_camara: str) -> bool:
        """
        Cambia dinámicamente la fuente de video en vivo sin reiniciar el programa.
        Detiene el lector previo y arranca la nueva conexión RTSP o dispositivo.
        """
        self.is_camera_running = False
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None

        # Vaciar colas para procesar únicamente cuadros del nuevo origen
        while not self._vision_queue.empty():
            try:
                self._vision_queue.get_nowait()
            except Exception:
                pass
        while not self._vision_result_queue.empty():
            try:
                self._vision_result_queue.get_nowait()
            except Exception:
                pass

        self.video_source = nueva_fuente
        self.nombre_camara_activa = nombre_camara
        self._cam_connecting_start_time = time.time()

        if hasattr(self, "lbl_gate_name"):
            self.lbl_gate_name.config(text=f"SENSOR: {nombre_camara.upper()}")

        def _tarea_conexion():
            try:
                nueva_cap = ThreadedCamera(self.video_source)
                exito = nueva_cap.start()
                if exito:
                    def _on_exito():
                        self.cap = nueva_cap
                        self.is_camera_running = True
                        self.lbl_status.config(
                            text=f"🟢 Transmitiendo en vivo desde: {nombre_camara} | ResNet-34 en línea",
                            fg=self.COLOR_GREEN
                        )
                        self._iniciar_vision_thread()
                    self.root.after(0, _on_exito)
                else:
                    nueva_cap.release()
                    def _on_fallo():
                        self.lbl_status.config(
                            text=f"⚠️ No se pudo conectar con la cámara '{nombre_camara}'. Verifique la red o credenciales.",
                            fg=self.COLOR_GOLD_ITSX
                        )
                    self.root.after(0, _on_fallo)
            except Exception as e:
                def _on_err():
                    self.lbl_status.config(text=f"[-] Error al cambiar de cámara: {e}", fg=self.COLOR_RED)
                self.root.after(0, _on_err)

        threading.Thread(target=_tarea_conexion, daemon=True).start()
        return True

    def _abrir_reconectar_camara(self):
        """Abre el diálogo modal de gestión de red y reconexión de cámara (Sprint 4)."""
        cam_activa = self.db.obtener_camara_activa()
        def_user = cam_activa.usuario if (cam_activa and cam_activa.usuario) else "ITSX-2026"
        def_pass = cam_activa.get_password_plana() if (cam_activa and cam_activa.get_password_plana()) else "Hola12345"
        def_ip = cam_activa.ip if (cam_activa and cam_activa.ip not in ("0", "")) else "10.184.254.183"

        def _on_reconnect(nueva_ip, usuario, password, ruta):
            from src.utils.security import build_rtsp_url
            url = build_rtsp_url(nueva_ip, usuario, password, 554, ruta)
            nombre = f"Cámara Tapo C310 - Caseta 1 ({nueva_ip})"
            try:
                if cam_activa:
                    self.db.actualizar_camara(
                        camara_id=cam_activa.id,
                        nombre=cam_activa.nombre,
                        ip=nueva_ip,
                        usuario=usuario,
                        password_plana=password,
                        puerto=554,
                        ruta_rtsp=ruta,
                        activa=True
                    )
                else:
                    self.db.registrar_camara(
                        nombre=nombre,
                        ip=nueva_ip,
                        usuario=usuario,
                        password_plana=password,
                        puerto=554,
                        ruta_rtsp=ruta,
                        activa=True
                    )
            except Exception as e:
                print(f"[!] Error actualizando cámara en BD: {e}")

            self._cambiar_fuente_camara(url, nombre)

        ReconectarCamaraDialog(
            self.root,
            str(self.video_source),
            _on_reconnect,
            default_user=def_user,
            default_pass=def_pass,
            default_ip=def_ip
        )

    def _abrir_registro_incidente(self, event=None):
        """Abre el modal de contingencia para registro de incidentes y acceso manual (Sprint 4)."""
        usuario = self.usuario_autenticado.username if getattr(self, "usuario_autenticado", None) else "OPERADOR_GUARDIA"
        RegistroIncidenteDialog(self.root, usuario, self.db, on_success_callback=self._on_incidente_registrado)

    def _on_incidente_registrado(self):
        """Callback al guardar exitosamente una incidencia o acceso manual."""
        self.lbl_status.config(
            text="✓ Acceso manual / Incidencia registrada exitosamente en la base de datos.",
            fg=self.COLOR_GREEN
        )

    def _iniciar_vision_thread(self):
        """Lanza el hilo de procesamiento biométrico en segundo plano (fuera del hilo de Tk)."""
        if self._vision_thread is not None and self._vision_thread.is_alive():
            return

        def _worker():
            while getattr(self, "_app_running", True):
                if not getattr(self, "is_camera_running", False):
                    time.sleep(0.05)
                    continue
                try:
                    item = self._vision_queue.get(timeout=0.5)
                except queue.Empty:
                    continue
                try:
                    if isinstance(item, tuple):
                        t_inicio, frame_rgb = item
                    else:
                        t_inicio = time.perf_counter()
                        frame_rgb = item

                    boxes = self.encoder.detect_face_locations_scaled(frame_rgb, config.DETECTION_WIDTH)
                    encodings = self.encoder.extract_encodings(frame_rgb, boxes)
                    matches = [self.matcher.match_candidate(enc) for enc in encodings]
                    landmarks = face_recognition.face_landmarks(frame_rgb, face_locations=boxes) if config.ENABLE_LIVENESS_CHECK and boxes else []

                    # Medición real y comprobable de latencia punto a punto
                    t_proceso = time.perf_counter() - t_inicio

                    # Evaluación fotométrica objetiva del nivel de iluminación de la escena
                    gray_frame = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2GRAY)
                    brillo_medio = float(np.mean(gray_frame))
                    if brillo_medio < 55.0:
                        condicion_luz = f"Baja iluminación ({brillo_medio:.1f} lx)"
                    elif brillo_medio > 185.0:
                        condicion_luz = f"Sobreexposición ({brillo_medio:.1f} lx)"
                    else:
                        condicion_luz = f"Iluminación óptima ({brillo_medio:.1f} lx)"

                    self._vision_result_queue.put((boxes, encodings, matches, t_proceso, condicion_luz, landmarks, frame_rgb))
                except Exception as e:
                    print(f"[!] Error en hilo de visión: {e}", flush=True)
                    import traceback; traceback.print_exc()

        self._vision_thread = threading.Thread(target=_worker, name="VisionWorker", daemon=True)
        self._vision_thread.start()

    def _tecla_alerta_manual(self, event=None):
        """Activa una alerta visual manual durante 3 segundos al presionar A."""
        if not event or str(getattr(event, "keysym", "")).lower() != "a":
            return

        try:
            if self.notebook.index(self.notebook.select()) != 0:
                return
        except (tk.TclError, AttributeError):
            return

        self._activar_torreta_virtual("ALERTA MANUAL ACTIVADA")
        return "break"

    def _activar_torreta_virtual(self, mensaje="ALERTA: ACCESO DENEGADO"):
        """Activa la señal visual roja de la torreta virtual durante 3 segundos."""
        self._alerta_manual_hasta = time.time() + 3.0
        self._alerta_mensaje = mensaje

    def _reproducir_alarma_intruso(self):
        """Reproduce una alerta breve en Windows o Linux (máximo un segundo)."""
        self._detener_alarma_intruso()
        archivo = Path(__file__).resolve().parents[2] / "alarma_intrusos.wav"
        if winsound is not None:
            try:
                winsound.PlaySound(str(archivo), winsound.SND_FILENAME | winsound.SND_ASYNC)
            except RuntimeError:
                pass
        else:
            for reproductor in ("paplay", "aplay", "ffplay"):
                ejecutable = shutil.which(reproductor)
                if not ejecutable:
                    continue
                argumentos = [ejecutable, str(archivo)]
                if reproductor == "aplay":
                    argumentos.insert(1, "-q")
                elif reproductor == "ffplay":
                    argumentos[1:1] = ["-nodisp", "-autoexit", "-loglevel", "quiet"]
                try:
                    self._alarma_process = subprocess.Popen(
                        argumentos, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                    )
                    break
                except OSError:
                    continue

        if self._alarma_process is None and winsound is None:
            try:
                self.root.bell()
            except tk.TclError:
                pass
        try:
            self._alarma_after_id = self.root.after(1000, self._detener_alarma_intruso)
        except tk.TclError:
            self._detener_alarma_intruso()

    def _detener_alarma_intruso(self):
        """Detiene el sonido activo y limpia el temporizador de la alarma."""
        after_id = self._alarma_after_id
        self._alarma_after_id = None
        if after_id:
            try:
                self.root.after_cancel(after_id)
            except tk.TclError:
                pass

        if winsound is not None:
            winsound.PlaySound(None, winsound.SND_PURGE)

        proceso = self._alarma_process
        self._alarma_process = None
        if proceso is not None and proceso.poll() is None:
            proceso.terminate()
            try:
                proceso.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                proceso.kill()

    def _dibujar_alerta_manual(self, frame):
        """Superpone una franja y un borde rojos mientras la alerta esté activa."""
        if time.time() >= self._alerta_manual_hasta:
            return frame

        alto, ancho = frame.shape[:2]
        overlay = frame.copy()

        # Franja superior roja semitransparente.
        cv2.rectangle(overlay, (0, 0), (ancho, min(92, alto)), (0, 0, 210), -1)
        cv2.addWeighted(overlay, 0.62, frame, 0.38, 0, frame)

        # Borde rojo alrededor del video.
        grosor = max(3, int(min(ancho, alto) * 0.008))
        cv2.rectangle(
            frame,
            (grosor, grosor),
            (max(grosor, ancho - grosor), max(grosor, alto - grosor)),
            (0, 0, 255),
            grosor
        )

        cv2.putText(
            frame,
            self._alerta_mensaje,
            (18, min(58, max(28, alto - 10))),
            cv2.FONT_HERSHEY_DUPLEX,
            0.9,
            (255, 255, 255),
            2,
            cv2.LINE_AA
        )
        return frame

    def _loop_camara(self):
        # ── 1. Evaluar si la cámara no está corriendo o se perdió la señal ───
        cam_inactiva = (not getattr(self, "is_camera_running", False)) or (self.cap is None)
        no_signal = getattr(self.cap, "no_signal", False) if self.cap else False

        if cam_inactiva or no_signal:
            t_esperando = time.time() - (self._cam_connecting_start_time or time.time())
            try:
                targets = [self.video_label_acceso]
                if hasattr(self, "video_label_registro"):
                    targets.append(self.video_label_registro)

                if t_esperando > self.CONNECT_TIMEOUT_SECONDS:
                    # Se superó el tiempo límite: mostrar pantalla roja de error en ambas pestañas
                    for tgt in targets:
                        self._mostrar_error_conexion(tgt, f"No se pudo enlazar '{self.nombre_camara_activa}'")
                    self.lbl_status.config(
                        text=f"❌ Error de Conexión: Cámara inaccesible en la red ({self.nombre_camara_activa}). Use 'Reconectar / Red' o presione F8.",
                        fg=self.COLOR_RED
                    )
                else:
                    # Aún dentro del tiempo de gracia: animar HUD en ambas pestañas fluidamente
                    for tgt in targets:
                        self._mostrar_conectando(tgt, f"Conectando con {self.nombre_camara_activa[:30]}...")
                    self.lbl_status.config(
                        text=f"📡 Conectando con la cámara '{self.nombre_camara_activa}'...",
                        fg=self.COLOR_GOLD_ITSX
                    )
            except Exception as e:
                pass
            self.root.after(30, self._loop_camara)
            return

        # ── 2. Cámara transmitiendo con éxito: resetear cronómetro y estado ──
        self._cam_connecting_start_time = None
        if getattr(self, "_cam_no_signal_shown", False):
            self._cam_no_signal_shown = False
            self.lbl_status.config(
                text=f"🟢 Transmitiendo en vivo desde: {self.nombre_camara_activa} | ResNet-34 en línea",
                fg=self.COLOR_GREEN
            )
            self.lbl_status.config(
                text=f"🟢 Transmitiendo en vivo desde: {self.nombre_camara_activa} | ResNet-34 en línea",
                fg=self.COLOR_GREEN
            )

        # timeout=0 no bloquea la interfaz; si no hay cuadro nuevo, simplemente se reintenta
        ret, frame = self.cap.read(timeout=0)
        if ret:
            self._frame_counter += 1
            try:
                current_tab = self.notebook.index(self.notebook.select())
                if current_tab == 0:
                    self._procesar_cuadro_acceso(frame)
                elif current_tab == 1:
                    self._mostrar_en_label(frame.copy(), self.video_label_registro)
                    self._procesar_cuadro_registro(frame)
            except Exception as e:
                print(f"[!] Error procesando frame en loop: {e}")
        self.root.after(10, self._loop_camara)

    def _procesar_cuadro_acceso(self, frame):
        ahora = time.time()
        if (self._liveness_pending and self._liveness_started_at is not None
                and ahora - self._liveness_started_at >= config.LIVENESS_TIMEOUT_SECONDS):
            self._liveness_pending = False

        # Enviar un cuadro nuevo solo si no hay otro esperando al hilo de visión.
        if (self._frame_counter % config.PROCESS_EVERY_N_FRAMES == 0
                and self._vision_queue.empty()):
            rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            t_inicio = time.perf_counter()
            try:
                self._vision_queue.put_nowait((t_inicio, rgb_frame))
            except queue.Full:
                pass

        # Descartar resultados viejos y usar el más reciente para reducir latencia visual.
        try:
            while self._vision_result_queue.qsize() > 1:
                self._vision_result_queue.get_nowait()
        except queue.Empty:
            pass

        # Recoger resultados del hilo de visión (sin bloquear)
        try:
            res_item = self._vision_result_queue.get_nowait()
            landmarks = []
            liveness_frame = None
            if len(res_item) >= 5:
                boxes, encodings, matches, t_proceso, condicion_luz = res_item[:5]
                if len(res_item) >= 7:
                    landmarks, liveness_frame = res_item[5:7]
            else:
                boxes, encodings, matches = res_item
                t_proceso, condicion_luz = 0.12, "Iluminación óptima"

            self._cache_acceso = []
            alguien_reconocido = False
            for box, encoding, match in zip(boxes, encodings, matches):
                if match.reconocido and match.estudiante:
                    alguien_reconocido = True
                    est = match.estudiante
                    t_acceso = round(float(t_proceso), 4)
                    live_ok = True
                    if config.ENABLE_LIVENESS_CHECK:
                        key = est.matricula
                        if self._liveness_face_key != key:
                            if self._liveness_face_key:
                                old = self._liveness_by_person.get(self._liveness_face_key)
                                if old: old.reset()
                            self._liveness_face_key = key
                            self._liveness_started_at = ahora
                            self._liveness_pending = True
                            self._liveness_by_person.setdefault(key, BlinkLivenessDetector()).reset()
                            self._liveness_variation[key] = []
                        detector = self._liveness_by_person[key]
                        try:
                            face_marks = landmarks[boxes.index(box)]
                        except (ValueError, IndexError):
                            face_marks = None
                        live_ok = detector.update(face_marks)[0]
                        if liveness_frame is not None:
                            top, right, bottom, left = box
                            crop = cv2.cvtColor(liveness_frame[max(0,top):bottom, max(0,left):right], cv2.COLOR_RGB2GRAY)
                            if crop.size:
                                tiny = cv2.resize(crop, (16, 16), interpolation=cv2.INTER_AREA).astype(np.float32)
                                hist = self._liveness_variation[key]
                                variation = float(np.mean(np.abs(tiny - hist[-1]))) if hist else 0.0
                                hist.append(tiny)
                                del hist[:-3]
                                if len(hist) >= 3 and max(float(np.mean(np.abs(hist[i] - hist[i-1]))) for i in (1,2)) < config.LIVENESS_MICROVARIATION_THRESHOLD:
                                    live_ok = False
                        if live_ok:
                            self._liveness_pending = False
                        if not live_ok and ahora - self._liveness_started_at >= config.LIVENESS_TIMEOUT_SECONDS:
                            self._liveness_pending = False
                            self.access_card_state = {"status":"DENEGADO", "name":est.nombre, "matricula":est.matricula, "carrera":"Posible suplantación (foto/pantalla)", "distancia":match.distancia, "confianza":match.confianza_pct, "timer":ahora, "tiempo_acceso":t_acceso, "condicion_luz":condicion_luz}
                            self._activar_torreta_virtual("ALERTA: POSIBLE SUPLANTACIÓN")
                            if ahora - self.db_cooldown.get("LIVENESS:"+key, 0.0) >= config.ACCESS_LOG_COOLDOWN_SECONDS:
                                self.db_cooldown["LIVENESS:"+key] = ahora
                                self.db.log_acceso(estudiante_id=est.id, matricula=est.matricula, nombre=est.nombre+" — Posible suplantación (foto/pantalla)", distancia=match.distancia, estado="DENEGADO", tiempo_acceso_segundos=t_acceso, tipo_usuario="estudiante", condicion_luz=condicion_luz)
                                self.db.log_auditoria(self.current_user.username if self.current_user else "SISTEMA", "LIVENESS_DENEGADA", "ACCESO", f"{est.matricula}: Posible suplantación (foto/pantalla)", "DENEGADO")
                                self.conteo_denegados += 1
                                self.lbl_count_den.config(text=str(self.conteo_denegados))
                            self._cache_acceso.append({"box":box,"nombre":est.nombre,"matricula":est.matricula,"distancia":match.distancia,"confianza":match.confianza_pct,"auth":False,"liveness":False})
                            continue
                    if live_ok:
                        self.access_card_state = {
                        "status": "AUTORIZADO", "name": est.nombre,
                        "matricula": est.matricula, "carrera": est.carrera or "Sin Carrera",
                        "distancia": match.distancia, "confianza": match.confianza_pct, "timer": ahora,
                        "tiempo_acceso": t_acceso, "condicion_luz": condicion_luz
                    }
                    self._cache_acceso.append({
                        "box": box, "nombre": est.nombre, "matricula": est.matricula,
                        "distancia": match.distancia, "confianza": match.confianza_pct, "auth": live_ok, "liveness": not live_ok
                    })
                    if not live_ok:
                        self.access_card_state = {"status":"LIVENESS", "name":est.nombre, "matricula":est.matricula, "carrera":"Verificando vitalidad: parpadee", "distancia":match.distancia, "confianza":match.confianza_pct, "timer":ahora}
                        continue
                    last_log = self.db_cooldown.get(est.matricula, 0.0)
                    if ahora - last_log >= config.ACCESS_LOG_COOLDOWN_SECONDS:
                        self.db_cooldown[est.matricula] = ahora
                        tipo_usu = "invitado" if (est.matricula.startswith("INV-") or "invitado" in (est.carrera or "").lower()) else ("docente" if "docente" in (est.carrera or "").lower() else "estudiante")
                        self.db.log_acceso(
                            estudiante_id=est.id, matricula=est.matricula,
                            nombre=est.nombre, distancia=match.distancia,
                            estado="PERMITIDO",
                            tiempo_acceso_segundos=t_acceso,
                            tipo_usuario=tipo_usu,
                            condicion_luz=condicion_luz
                        )
                        self.conteo_autorizados += 1
                        self.lbl_count_auth.config(text=str(self.conteo_autorizados))
                else:
                    self._cache_acceso.append({
                        "box": box, "nombre": "No Registrado", "matricula": None,
                        "distancia": match.distancia, "confianza": match.confianza_pct, "auth": False
                    })
                    if not alguien_reconocido and (ahora - self.access_card_state["timer"] > config.VISUAL_STATUS_PERSISTENCE_SECONDS):
                        t_acceso_den = round(float(t_proceso), 4)
                        self.access_card_state = {
                            "status": "DENEGADO", "name": "Persona No Registrada",
                            "matricula": "---", "carrera": "Acceso Restringido",
                            "distancia": match.distancia, "confianza": match.confianza_pct, "timer": ahora,
                            "tiempo_acceso": t_acceso_den, "condicion_luz": condicion_luz
                        }
                        self._activar_torreta_virtual("ALERTA: ACCESO DENEGADO")
                        last_log = self.db_cooldown.get("UNKNOWN", 0.0)
                        if ahora - last_log >= config.ACCESS_LOG_COOLDOWN_SECONDS:
                            self.db_cooldown["UNKNOWN"] = ahora
                            self.db.log_acceso(
                                estudiante_id=None, matricula=None,
                                nombre=config.NOMBRE_NO_REGISTRADO, distancia=match.distancia, estado="DENEGADO",
                                tiempo_acceso_segundos=t_acceso_den,
                                tipo_usuario="visitante",
                                condicion_luz=condicion_luz
                            )
                            self.conteo_denegados += 1
                            self.lbl_count_den.config(text=str(self.conteo_denegados))
        except queue.Empty:
            pass  # sin resultados nuevos, reutilizar caché
        hay_desconocido = any(
            d.get("nombre") == "No Registrado"
            for d in self._cache_acceso
        )

        if hay_desconocido and not self._liveness_pending:
            if self._desconocido_detectado_desde is None:
                self._desconocido_detectado_desde = ahora
            if (ahora - self._desconocido_detectado_desde >= self.UNKNOWN_ALERT_CONFIRMATION_SECONDS
                    and not self._persona_desconocida_detectada):
                self._reproducir_alarma_intruso()
                self._persona_desconocida_detectada = True
        else:
            # Un desconocido transitorio durante el parpadeo no activa la alarma.
            self._desconocido_detectado_desde = None
            self._persona_desconocida_detectada = False

        if (not any(d.get("auth") or d.get("liveness") for d in self._cache_acceso)
                and not self._liveness_pending):
            if self._liveness_face_key:
                det = self._liveness_by_person.get(self._liveness_face_key)
                if det: det.reset()
            self._liveness_face_key = None
            self._liveness_started_at = None

        # Dibujar siempre las cajas en caché sobre el cuadro actual (video fluido entre detecciones)
        for det in self._cache_acceso:
            try:
                top, right, bottom, left = det["box"]
                if det.get("liveness"):
                    # Modo verificación de parpadeo/vitalidad: dibujar caja y banner amarillo limpio
                    cv2.rectangle(frame, (left, top), (right, bottom), (0, 220, 255), 2)
                    label_liveness = f"Verificando vitalidad: parpadee ({det['nombre']})"
                    (tw, th), _ = cv2.getTextSize(label_liveness, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)
                    y_box = max(top - 8, th + 8)
                    cv2.rectangle(frame, (left, y_box - th - 6), (left + tw + 12, y_box + 4), (0, 160, 220), -1)
                    cv2.putText(frame, label_liveness, (left + 6, y_box - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 2, cv2.LINE_AA)
                else:
                    Visualizer.draw_recognition_box(
                        frame=frame, box=det["box"], nombre=det["nombre"], matricula=det["matricula"],
                        distancia=det["distancia"], confianza=det["confianza"], es_autorizado=det["auth"]
                    )
            except Exception as e:
                print(f"[!] Error al dibujar recuadro facial: {e}")

        # La alerta se dibuja al final para que quede visible sobre el video
        # sin interferir con la detección ni con los recuadros biométricos.
        self._dibujar_alerta_manual(frame)

        # Indicador de estado del motor biométrico en esquina inferior izquierda
        h_f, w_f = frame.shape[:2]
        worker_vivo = self._vision_thread is not None and self._vision_thread.is_alive()
        bio_txt = "Motor ResNet-34: ACTIVO" if worker_vivo else "Motor ResNet-34: INACTIVO"
        bio_color = (0, 220, 100) if worker_vivo else (0, 60, 200)
        cv2.putText(frame, bio_txt, (10, h_f - 12),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(frame, bio_txt, (10, h_f - 12),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, bio_color, 1, cv2.LINE_AA)

        self._renderizar_tarjeta_acceso(ahora)
        self._mostrar_en_label(frame, self.video_label_acceso)

    def _renderizar_tarjeta_acceso(self, ahora):
        estado = self.access_card_state["status"]
        tiempo_transcurrido = ahora - self.access_card_state["timer"]

        if estado == "LIVENESS":
            bg_card = "#78350F"
            self.card_frame.config(bg=bg_card)
            if hasattr(self, "info_grid"):
                self.info_grid.config(bg=bg_card)
            self.lbl_card_icon.config(text="👁️", fg="#FDE047", bg=bg_card)
            self.lbl_card_title.config(text="VERIFICANDO VITALIDAD", fg="#FDE047", bg=bg_card)
            self.lbl_card_subtitle.config(text="Verificando vitalidad: parpadee", fg="#FEF3C7", bg=bg_card)
            self.lbl_card_name.config(text=f"Persona: {self.access_card_state.get('name','---')}", fg="#ffffff", bg=bg_card)
            self.lbl_card_mat.config(text=f"Matrícula: {self.access_card_state.get('matricula','---')}", fg="#ffffff", bg=bg_card)
            self.lbl_card_car.config(text="", fg="#ffffff", bg=bg_card)
            self.lbl_card_metric.config(text="", fg="#FDE047", bg=bg_card)
        elif estado == "AUTORIZADO" and tiempo_transcurrido <= config.VISUAL_STATUS_PERSISTENCE_SECONDS:
            bg_card = "#064E3B"
            self.card_frame.config(bg=bg_card)
            if hasattr(self, "sep_card"):
                self.sep_card.config(bg="#059669")
            if hasattr(self, "info_grid"):
                self.info_grid.config(bg=bg_card)
            self.lbl_card_icon.config(text="✅", fg="#34D399", bg=bg_card)
            self.lbl_card_title.config(text="ACCESO AUTORIZADO", fg="#34D399", bg=bg_card)
            mat_val = self.access_card_state.get("matricula", "")
            car_val = self.access_card_state.get("carrera", "")
            es_inv = str(mat_val).startswith("INV-") or "invitado" in str(car_val).lower()
            tipo_header = "Invitado / Proveedor" if es_inv else "Comunidad ITSX"
            self.lbl_card_subtitle.config(text=f"✓ {tipo_header} verificado en padrón", fg="#ffffff", bg=bg_card)
            self.lbl_card_name.config(text=f"Nombre: {self.access_card_state['name']}", fg="#ffffff", bg=bg_card)
            self.lbl_card_mat.config(text=f"Folio/Control: {mat_val}", fg="#38BDF8", bg=bg_card)
            self.lbl_card_car.config(text=f"Detalle/Área: {car_val}", fg=self.COLOR_GOLD_ITSX, bg=bg_card)
            t_ms = self.access_card_state.get("tiempo_acceso", 0.0) * 1000
            luz_str = self.access_card_state.get("condicion_luz", "Iluminación óptima")
            self.lbl_card_metric.config(
                text=f"Distancia L2: {self.access_card_state['distancia']:.3f}  |  {self.access_card_state['confianza']:.0f}% certeza\n⏱️ Latencia: {t_ms:.1f} ms  |  💡 {luz_str}",
                fg="#A7F3D0", bg=bg_card
            )

        elif estado == "DENEGADO" and tiempo_transcurrido <= config.VISUAL_STATUS_PERSISTENCE_SECONDS:
            bg_card = "#4C1D24"
            self.card_frame.config(bg=bg_card)
            if hasattr(self, "sep_card"):
                self.sep_card.config(bg="#EF4444")
            if hasattr(self, "info_grid"):
                self.info_grid.config(bg=bg_card)
            self.lbl_card_icon.config(text="⛔", fg="#F87171", bg=bg_card)
            self.lbl_card_title.config(text="ACCESO DENEGADO", fg="#F87171", bg=bg_card)
            spoof = "suplantación" in str(self.access_card_state.get("carrera", "")).lower()
            self.lbl_card_subtitle.config(text="Posible suplantación (foto/pantalla)" if spoof else "Sujeto NO identificado en padrón institucional", fg="#ffffff", bg=bg_card)
            self.lbl_card_name.config(text=f"Persona: {self.access_card_state.get('name','Desconocida')}" if spoof else "Persona: Desconocida", fg="#ffffff", bg=bg_card)
            self.lbl_card_mat.config(text=f"Matrícula: {self.access_card_state.get('matricula','---')}" if spoof else "Identificador: Sin registro", fg=self.COLOR_TEXT_MUTED, bg=bg_card)
            self.lbl_card_car.config(text="Acceso Restringido", fg="#EF4444", bg=bg_card)
            t_ms = self.access_card_state.get("tiempo_acceso", 0.0) * 1000
            luz_str = self.access_card_state.get("condicion_luz", "Iluminación óptima")
            self.lbl_card_metric.config(
                text=f"Distancia: {self.access_card_state['distancia']:.3f} > {config.FACE_DISTANCE_THRESHOLD:.2f}\n⏱️ Latencia: {t_ms:.1f} ms  |  💡 {luz_str}",
                fg="#FCA5A5", bg=bg_card
            )

        else:
            bg_card = self.COLOR_CARD
            self.card_frame.config(bg=bg_card)
            if hasattr(self, "sep_card"):
                self.sep_card.config(bg=self.COLOR_CARD_BORDER)
            if hasattr(self, "info_grid"):
                self.info_grid.config(bg=bg_card)
            self.lbl_card_icon.config(text="🛡️", fg=self.COLOR_ACCENT, bg=bg_card)
            self.lbl_card_title.config(text="ESPERANDO SUJETO", fg=self.COLOR_TEXT, bg=bg_card)
            self.lbl_card_subtitle.config(text="Aproxime el rostro hacia el sensor biométrico", fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_CARD)
            self.lbl_card_name.config(text="Persona: ---", fg="#ffffff", bg=bg_card)
            self.lbl_card_mat.config(text="Matrícula: ---", fg="#ffffff", bg=bg_card)
            self.lbl_card_car.config(text="Carrera: ---", fg=self.COLOR_TEXT_MUTED, bg=bg_card)
            self.lbl_card_metric.config(text="Distancia L2: ---", fg=self.COLOR_ACCENT, bg=bg_card)

    def _procesar_cuadro_registro(self, frame):
        frame_mirror = cv2.flip(frame, 1)

        # Detección + landmarks solo 1 de cada N cuadros (sobre copia reducida); el resto usa la caché
        if self._frame_counter % config.PROCESS_EVERY_N_FRAMES == 0:
            rgb_frame = cv2.cvtColor(frame_mirror, cv2.COLOR_BGR2RGB)
            boxes = self.encoder.detect_face_locations_scaled(rgb_frame, config.DETECTION_WIDTH)
            self._cache_n_rostros_reg = len(boxes)
            self._cache_calidad_reg = (
                self.encoder.assess_capture_quality(rgb_frame, boxes[0])
                if len(boxes) == 1 else (False, "Debe haber un solo rostro en el encuadre")
            )
            self._cache_landmarks = (
                face_recognition.face_landmarks(rgb_frame, face_locations=boxes)
                if len(boxes) == 1 else []
            )

            # En enrolamiento se exige un parpadeo en cámara en vivo antes de
            # permitir extraer/guardar la plantilla. La identidad observada se
            # mantiene ligada al vector capturado para evitar transferir la
            # prueba de vida a otra persona.
            if config.ENABLE_LIVENESS_CHECK and (self._registro_liveness_active or self._registro_liveness_ok):
                self._actualizar_liveness_registro(rgb_frame, boxes)

        if getattr(self, "_registro_ya_registrado_detectado", None) and self._cache_n_rostros_reg >= 1:
            Visualizer.draw_banner(
                frame_mirror,
                f"⚠️ YA REGISTRADO: {self._registro_ya_registrado_detectado.nombre} ({self._registro_ya_registrado_detectado.matricula})",
                color=(0, 0, 240)
            )
            if self._cache_landmarks:
                Visualizer.draw_facial_landmarks(frame_mirror, self._cache_landmarks[0])
        elif self._registro_liveness_active:
            Visualizer.draw_banner(frame_mirror, "Verificando vitalidad: parpadee", color=(0, 220, 255))
        elif self._registro_liveness_ok:
            Visualizer.draw_banner(frame_mirror, "Vitalidad verificada | Listo para guardar", color=(46, 204, 113))
        elif self._cache_n_rostros_reg == 1 and not self._cache_calidad_reg[0]:
            Visualizer.draw_banner(frame_mirror, self._cache_calidad_reg[1], color=(50, 100, 255))
        elif self._cache_n_rostros_reg == 1 and self._cache_landmarks:
            Visualizer.draw_facial_landmarks(frame_mirror, self._cache_landmarks[0])
            Visualizer.draw_banner(frame_mirror, "Rostro Enfocado | Presione 'Escanear Rostro'", color=(46, 204, 113))
        elif self._cache_n_rostros_reg == 0:
            self._registro_ya_registrado_detectado = None
            Visualizer.draw_banner(frame_mirror, "Buscando rostro... Enfoquese al centro", color=(23, 192, 235))
        else:
            Visualizer.draw_banner(frame_mirror, "Multiples personas detectadas", color=(52, 73, 235))

        self._mostrar_en_label(frame_mirror, self.video_label_registro)

    def _actualizar_liveness_registro(self, rgb_frame, boxes):
        """Actualiza la prueba de parpadeo de forma ultra-rápida sin congelar la GUI."""
        if len(boxes) != 1 or not self._cache_landmarks:
            self._registro_liveness_detector.reset()
            self._registro_liveness_encoding = None
            if self._registro_liveness_ok:
                self._invalidar_captura_registro("El rostro desapareció. Escanee de nuevo y repita la prueba de vitalidad.")
            elif self._registro_liveness_active and time.time() - (self._registro_liveness_started_at or time.time()) >= config.LIVENESS_TIMEOUT_SECONDS:
                self._registro_liveness_active = False
                self._auditar_fallo_liveness_registro("Tiempo agotado sin mantener un rostro frente al sensor")
                self.lbl_scan_result.config(
                    text="❌ Se agotó el tiempo sin prueba de vida. Posible fotografía/pantalla; vuelva a intentarlo.",
                    fg="#FCA5A5", bg="#450A0A"
                )
                self.btn_escanear.config(text="🔄  Reintentar prueba de vitalidad", state=tk.NORMAL)
            return

        if self._registro_liveness_active:
            live, _ear, _blinks = self._registro_liveness_detector.update(self._cache_landmarks[0])
            if live:
                self._registro_liveness_active = False
                self._registro_liveness_ok = True
                self.lbl_scan_result.config(
                    text="✅ Vitalidad verificada. Procesando escaneo...",
                    fg="#34D399", bg="#064E3B"
                )
                self.root.after(40, self._accion_escanear_rostro)
            elif time.time() - (self._registro_liveness_started_at or time.time()) >= config.LIVENESS_TIMEOUT_SECONDS:
                self._registro_liveness_active = False
                self._registro_liveness_ok = False
                self._registro_liveness_detector.reset()
                self._registro_liveness_encoding = None
                self._auditar_fallo_liveness_registro("Posible suplantación (foto/pantalla): no se detectó el parpadeo requerido")
                self.lbl_scan_result.config(
                    text="❌ No se detectó el parpadeo. Posible fotografía/pantalla; vuelva a escanear e intente de nuevo.",
                    fg="#FCA5A5", bg="#450A0A"
                )
                self.btn_escanear.config(text="🔄  Reintentar prueba de vitalidad", state=tk.NORMAL)

    def _invalidar_captura_registro(self, mensaje):
        self.nuevo_vector_candidato = None
        self._capturas_vector_registro = []
        self._registro_liveness_ok = False
        self._registro_liveness_detector.reset()
        self._registro_liveness_encoding = None
        self.btn_guardar.config(state=tk.DISABLED)
        self.btn_escanear.config(text="📸  Escanear Rostro del Candidato", state=tk.NORMAL)
        self.lbl_scan_result.config(text=mensaje, fg="#FCA5A5", bg="#450A0A")

    def _auditar_fallo_liveness_registro(self, detalle):
        try:
            usuario = self.current_user.username if self.current_user else "SISTEMA"
            self.db.log_auditoria(usuario, "LIVENESS_ENROLAMIENTO_DENEGADO", "REGISTRO", detalle, "DENEGADO")
        except Exception as exc:
            print(f"[!] No se pudo registrar el intento de vitalidad fallido: {exc}")

    def _mostrar_en_label(self, frame, label_widget):
        h, w, _ = frame.shape
        parent = label_widget.master
        pw = parent.winfo_width()
        ph = parent.winfo_height()

        if pw > 20 and ph > 20:
            target_w = max(320, pw - 24)
            target_h = max(240, ph - 64)
        else:
            target_w, target_h = 640, 480

        scale = min(target_w / w, target_h / h)
        scale = min(scale, 1.0)
        new_w = max(10, int(w * scale))
        new_h = max(10, int(h * scale))

        interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
        resized = cv2.resize(frame, (new_w, new_h), interpolation=interp)
        rgb_img = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
        img_pil = Image.fromarray(rgb_img)
        img_tk = ImageTk.PhotoImage(image=img_pil)

        label_widget.img_tk = img_tk
        label_widget.configure(image=img_tk)

    def _mostrar_conectando(self, label_widget, mensaje: str = "Conectando con la camara..."):
        """HUD de 'Conectando...' que llena todo el area del label de video."""
        try:
            parent = label_widget.master
            pw = parent.winfo_width()
            ph = parent.winfo_height()
            w = max(640, pw - 24) if pw > 20 else 640
            h = max(480, ph - 64) if ph > 20 else 480
        except Exception:
            w, h = 640, 480

        cx, cy = w // 2, h // 2
        t_now = time.time()

        # ── Fondo: gradiente simulado con bandas horizontales ───────────────
        frame = np.zeros((h, w, 3), dtype=np.uint8)
        for y in range(h):
            v = int(8 + (y / h) * 20)
            frame[y, :] = (v, v + 4, v + 18)

        # ── Grid de puntos tenue (estilo scifi / biométrico) ─────────────
        for gy in range(0, h, 32):
            for gx in range(0, w, 32):
                cv2.circle(frame, (gx, gy), 1, (30, 50, 90), -1)

        # ── Línea horizontal de barrido animada ─────────────────────────
        scan_y = int((t_now * 80) % h)
        cv2.line(frame, (0, scan_y), (w, scan_y), (20, 60, 160), 1)
        # halo de la línea de barrido
        for dy in range(1, 6):
            alpha_val = int(40 * (1 - dy / 6))
            if 0 <= scan_y - dy < h:
                frame[scan_y - dy, :] = np.clip(frame[scan_y - dy, :].astype(int) + alpha_val, 0, 255)

        # ── Hexágono central (anillos de señal) ──────────────────────────
        ring_base = min(w, h) // 7
        pulse = abs(math.sin(t_now * 1.5))
        for i, (r, alpha, thick) in enumerate([
            (ring_base + int(pulse * 10),     55,  1),
            (ring_base * 2 + int(pulse * 6),  35,  1),
            (ring_base * 3 + int(pulse * 3),  20,  1),
        ]):
            color = (int(40 + alpha), int(80 + alpha * 2), int(180 + alpha))
            cv2.circle(frame, (cx, cy - h // 10), r, color, thick, cv2.LINE_AA)

        # ── Icono central: escudo / cámara ────────────────────────────────
        icon_r = ring_base - 4
        cv2.circle(frame, (cx, cy - h // 10), icon_r, (40, 100, 220), -1)
        cv2.circle(frame, (cx, cy - h // 10), icon_r, (80, 160, 255), 2, cv2.LINE_AA)
        # cámara simplificada dentro del círculo
        cam_x, cam_y = cx - icon_r // 2 + 2, cy - h // 10 - icon_r // 3
        cv2.rectangle(frame, (cam_x, cam_y), (cam_x + icon_r - 2, cam_y + icon_r // 2), (180, 220, 255), 2)
        cv2.circle(frame, (cx, cy - h // 10), icon_r // 3, (200, 230, 255), 2)

        # ── Texto principal ───────────────────────────────────────────────
        # Recortar mensaje para que no desborde
        msg_disp = mensaje[:50] if len(mensaje) > 50 else mensaje
        font = cv2.FONT_HERSHEY_DUPLEX
        txt_scale = max(0.55, min(0.9, w / 900))
        (tw, th_), _ = cv2.getTextSize(msg_disp, font, txt_scale, 1)
        tx = max(10, cx - tw // 2)
        ty = cy + h // 10 + 20

        # Sombra
        cv2.putText(frame, msg_disp, (tx + 1, ty + 1), font, txt_scale, (0, 0, 0), 2, cv2.LINE_AA)
        cv2.putText(frame, msg_disp, (tx, ty), font, txt_scale, (120, 190, 255), 1, cv2.LINE_AA)

        # ── Dots animados ─────────────────────────────────────────────────
        dots = "●" * (int(t_now * 2.5) % 4)
        (dw, _), _ = cv2.getTextSize(dots, font, txt_scale * 0.9, 1)
        cv2.putText(frame, dots, (cx - dw // 2, ty + 32),
                    font, txt_scale * 0.9, (60, 140, 240), 1, cv2.LINE_AA)

        # ── Barra de progreso pulsante ────────────────────────────────────
        bar_w = w * 2 // 5
        bar_h = max(4, h // 90)
        bar_x = cx - bar_w // 2
        bar_y = ty + 56
        cv2.rectangle(frame, (bar_x, bar_y), (bar_x + bar_w, bar_y + bar_h), (25, 45, 90), -1)
        fill_w = int(bar_w * (0.4 + 0.5 * abs(math.sin(t_now * 0.8))))
        cv2.rectangle(frame, (bar_x, bar_y), (bar_x + fill_w, bar_y + bar_h), (60, 140, 255), -1)

        # ── Texto de ayuda inferior ───────────────────────────────────────
        ayuda = "Use 'Reconectar / Red' si tarda mas de 15 s"
        (aw, _), _ = cv2.getTextSize(ayuda, cv2.FONT_HERSHEY_SIMPLEX, 0.38, 1)
        cv2.putText(frame, ayuda, (cx - aw // 2, h - 16),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.38, (50, 80, 130), 1, cv2.LINE_AA)

        # ── Esquinas decorativas (corner brackets) ────────────────────────
        blen, bthick = min(30, w // 20), 2
        for (bx, by), (sx, sy) in [
            ((10, 10), (1, 1)), ((w - 10, 10), (-1, 1)),
            ((10, h - 10), (1, -1)), ((w - 10, h - 10), (-1, -1))
        ]:
            cv2.line(frame, (bx, by), (bx + sx * blen, by), (60, 120, 220), bthick)
            cv2.line(frame, (bx, by), (bx, by + sy * blen), (60, 120, 220), bthick)

        # ── Timestamp ──────────────────────────────────────────────────────
        ts = time.strftime("%Y-%m-%d  %H:%M:%S")
        cv2.putText(frame, ts, (12, 22),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, (40, 70, 130), 1, cv2.LINE_AA)

        img_pil = Image.fromarray(frame)
        img_tk = ImageTk.PhotoImage(image=img_pil)
        label_widget.img_tk = img_tk
        label_widget.configure(image=img_tk)

    def _mostrar_error_conexion(self, label_widget, detalle: str = "Camara fuera de linea"):
        """HUD de 'Error de Conexión' que se muestra tras agotarse el tiempo límite."""
        try:
            parent = label_widget.master
            pw = parent.winfo_width()
            ph = parent.winfo_height()
            w = max(640, pw - 24) if pw > 20 else 640
            h = max(480, ph - 64) if ph > 20 else 480
        except Exception:
            w, h = 640, 480

        cx, cy = w // 2, h // 2

        # Fondo rojo oscuro con tinte de alerta
        frame = np.zeros((h, w, 3), dtype=np.uint8)
        for y in range(h):
            v = int(12 + (y / h) * 15)
            frame[y, :] = (v, v + 2, v + 28)

        # Malla de puntos de fondo
        for gy in range(0, h, 32):
            for gx in range(0, w, 32):
                cv2.circle(frame, (gx, gy), 1, (40, 30, 80), -1)

        # Panel central rojo/granate
        px1, py1 = max(10, cx - 280), max(10, cy - 140)
        px2, py2 = min(w - 10, cx + 280), min(h - 10, cy + 140)
        overlay = frame.copy()
        cv2.rectangle(overlay, (px1, py1), (px2, py2), (20, 15, 60), -1)
        cv2.addWeighted(overlay, 0.85, frame, 0.15, 0, frame)
        cv2.rectangle(frame, (px1, py1), (px2, py2), (40, 50, 180), 2)

        # Icono de advertencia / triángulo rojo
        tri_size = 35
        tri_pts = np.array([
            [cx, cy - 65 - tri_size],
            [cx - tri_size, cy - 65 + tri_size],
            [cx + tri_size, cy - 65 + tri_size]
        ])
        cv2.drawContours(frame, [tri_pts], 0, (30, 40, 200), -1)
        cv2.drawContours(frame, [tri_pts], 0, (60, 90, 255), 2)
        cv2.putText(frame, "!", (cx - 7, cy - 50),
                    cv2.FONT_HERSHEY_DUPLEX, 1.2, (255, 255, 255), 2, cv2.LINE_AA)

        # Título principal de error
        titulo = "ERROR DE CONEXION CON SENSOR"
        (tw, _), _ = cv2.getTextSize(titulo, cv2.FONT_HERSHEY_DUPLEX, 0.7, 2)
        cv2.putText(frame, titulo, (cx - tw // 2, cy + 5),
                    cv2.FONT_HERSHEY_DUPLEX, 0.7, (80, 100, 255), 2, cv2.LINE_AA)

        # Subtítulo explicativo
        det_disp = detalle[:55]
        (dw, _), _ = cv2.getTextSize(det_disp, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
        cv2.putText(frame, det_disp, (cx - dw // 2, cy + 35),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (160, 170, 210), 1, cv2.LINE_AA)

        # Instrucciones para el guardia
        instruccion = "1. Verifique Wi-Fi/IP con boton 'Reconectar / Red'  |  2. Presione F8 para Acceso Manual"
        (iw, _), _ = cv2.getTextSize(instruccion, cv2.FONT_HERSHEY_SIMPLEX, 0.42, 1)
        cv2.putText(frame, instruccion, (cx - iw // 2, cy + 70),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, (100, 220, 255), 1, cv2.LINE_AA)

        # Esquinas decorativas en color de alerta
        blen = min(25, w // 20)
        for (bx, by), (sx, sy) in [
            ((10, 10), (1, 1)), ((w - 10, 10), (-1, 1)),
            ((10, h - 10), (1, -1)), ((w - 10, h - 10), (-1, -1))
        ]:
            cv2.line(frame, (bx, by), (bx + sx * blen, by), (50, 70, 220), 2)
            cv2.line(frame, (bx, by), (bx, by + sy * blen), (50, 70, 220), 2)

        # Timestamp
        ts = time.strftime("%Y-%m-%d  %H:%M:%S")
        cv2.putText(frame, f"FALLA REGISTRADA: {ts}", (12, 22),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, (60, 60, 180), 1, cv2.LINE_AA)

        img_pil = Image.fromarray(frame)
        img_tk = ImageTk.PhotoImage(image=img_pil)
        label_widget.img_tk = img_tk
        label_widget.configure(image=img_tk)

    def _mostrar_sin_senal(self, label_widget):
        """Dibuja un overlay oscuro con icono y texto 'Sin señal' en el label de video."""
        try:
            w = max(640, label_widget.winfo_width())
            h = max(480, label_widget.winfo_height())
        except Exception:
            w, h = 640, 480

        # Fondo oscuro con ligero ruido (efecto TV sin señal)
        noise = np.random.randint(10, 35, (h, w, 3), dtype=np.uint8)
        frame = noise.copy()

        # Panel central semitransparente
        px1, py1 = w // 4, h // 3
        px2, py2 = 3 * w // 4, 2 * h // 3
        overlay = frame.copy()
        cv2.rectangle(overlay, (px1, py1), (px2, py2), (20, 20, 40), -1)
        cv2.addWeighted(overlay, 0.85, frame, 0.15, 0, frame)
        cv2.rectangle(frame, (px1, py1), (px2, py2), (60, 80, 120), 2)

        cx, cy = w // 2, h // 2
        # Icono de cámara tachada
        cv2.putText(frame, "CAMARA", (cx - 90, cy - 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.1, (90, 130, 200), 2, cv2.LINE_AA)
        cv2.putText(frame, "SIN SENAL", (cx - 100, cy + 20),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.1, (50, 200, 255), 2, cv2.LINE_AA)
        cv2.putText(frame, "Reconectando automaticamente...", (cx - 170, cy + 60),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (140, 160, 180), 1, cv2.LINE_AA)

        img_pil = Image.fromarray(frame)
        img_tk = ImageTk.PhotoImage(image=img_pil)
        label_widget.img_tk = img_tk
        label_widget.configure(image=img_tk)

    # -------------------------------------------------------------------------
    # ACCIONES DE REGISTRO INSTITUCIONAL (ESCOLAR E INVITADOS)
    # -------------------------------------------------------------------------
    def _on_cambio_tipo_registro(self):
        """Cambia entre la modalidad de Comunidad ITSX e Invitado/Proveedor."""
        modo = self.var_tipo_registro.get()
        if modo == "escolar":
            self.frame_modo_invitado.pack_forget()
            self.frame_modo_escolar.pack(fill=tk.X)
            self.ent_matricula.focus_set()
        else:
            self.frame_modo_escolar.pack_forget()
            self.frame_modo_invitado.pack(fill=tk.X)
            self._set_entry_text(self.ent_matricula_inv, self._generar_folio_invitado())
            self.ent_nombre_inv.focus_set()
        self._limpiar_formulario_registro()

    def _generar_folio_invitado(self) -> str:
        """Genera un folio secuencial único para visitantes (ej. INV-2026-001)."""
        year = datetime.now().year
        todos = self.db.get_all_active_estudiantes()
        invitados = [e for e in todos if e.matricula.startswith(f"INV-{year}-")]
        num = len(invitados) + 1
        folio = f"INV-{year}-{num:03d}"
        while self.db.get_estudiante_by_matricula(folio) is not None:
            num += 1
            folio = f"INV-{year}-{num:03d}"
        return folio

    def _set_entry_text(self, entry: tk.Entry, text: str):
        """Inserta texto en un Entry conservando su estado original."""
        prev = entry.cget("state")
        entry.config(state=tk.NORMAL)
        entry.delete(0, tk.END)
        entry.insert(0, text)
        entry.config(state=prev)

    def _accion_buscar_escolar(self):
        """Busca el número de control en la base de datos escolar simulada del ITSX."""
        clave = self.ent_matricula.get().strip().upper()
        if not clave:
            messagebox.showwarning(
                "Número de Control Requerido",
                "Por favor ingrese el número de control del alumno, docente o personal."
            )
            self.ent_matricula.focus_set()
            return

        # Validación sintáctica institucional previa (Darian)
        from src.utils.validators import validar_matricula_itsx
        es_valida, msg_error = validar_matricula_itsx(clave)
        if not es_valida:
            self.lbl_escolar_status.config(
                text=f"⚠️ {msg_error}",
                fg="#FCA5A5",
                bg="#450A0A"
            )
            messagebox.showwarning(
                "Sintaxis de Matrícula Inválida",
                f"⚠️ Error de sintaxis en el número de control:\n\n{msg_error}\n\n"
                "Por favor corrija la entrada antes de continuar."
            )
            self.ent_matricula.focus_set()
            return

        # Consultar la base de datos escolar simulada
        datos = buscar_en_base_escolar(clave)
        if not datos:
            # NO EXISTE
            self.lbl_escolar_status.config(
                text="❌ Alumno o docente o personal no existe en la base de datos escolar.",
                fg="#FCA5A5",
                bg="#450A0A"
            )
            messagebox.showerror(
                "No Encontrado",
                f"❌ Alumno o docente o personal no existe en la base de datos de la escuela.\n\n"
                f"Número de control ingresado: '{clave}'\n"
                "Verifique que la clave sea correcta o consulte a Servicios Escolares / Recursos Humanos."
            )
            self._set_entry_text(self.ent_nombre, "")
            self._set_entry_text(self.ent_tipo_persona, "")
            self._set_entry_text(self.ent_carrera, "")
            self.datos_escolares_confirmados = False
            self.step2_box.config(fg=self.COLOR_TEXT_MUTED)
            self.btn_guardar.config(state=tk.DISABLED)
            return

        # SÍ EXISTE: Verificar si ya está enrolado en el padrón biométrico
        existente_en_padron = self.db.get_estudiante_by_matricula(clave)
        if existente_en_padron:
            self.lbl_escolar_status.config(
                text=f"⚠️ {datos['nombre_completo']} ({clave}) YA cuenta con biometría registrada.",
                fg="#FCD34D",
                bg="#451A03"
            )
            messagebox.showwarning(
                "Ya Registrado en Padrón",
                f"El registro con número de control '{clave}' ya cuenta con biometría en el padrón:\n\n"
                f"• Nombre: {existente_en_padron.nombre}\n"
                f"• Carrera/Área: {existente_en_padron.carrera}\n\n"
                "Si requiere actualizar sus datos o biometría, utilice la opción 'Editar' en la Pestaña 3 (Bitácora y Padrón)."
            )
            self._set_entry_text(self.ent_nombre, datos["nombre_completo"])
            self._set_entry_text(self.ent_tipo_persona, datos["tipo_usuario"])
            self._set_entry_text(self.ent_carrera, datos["carrera_o_departamento"])
            self.datos_escolares_confirmados = False
            self.btn_guardar.config(state=tk.DISABLED)
            return

        # VÁLIDO Y NUEVO EN PADRÓN
        self._set_entry_text(self.ent_nombre, datos["nombre_completo"])
        self._set_entry_text(self.ent_tipo_persona, datos["tipo_usuario"])
        self._set_entry_text(self.ent_carrera, datos["carrera_o_departamento"])
        self.datos_escolares_confirmados = True

        self.lbl_escolar_status.config(
            text=f"✅ Encontrado: {datos['nombre_completo']} | {datos['tipo_usuario']} | {datos['carrera_o_departamento']}",
            fg="#34D399",
            bg="#064E3B"
        )
        self.step2_box.config(fg=self.COLOR_GREEN)
        self.lbl_scan_result.config(
            text=f"✅ Identidad confirmada: {datos['nombre_completo']}. Posicione a la persona frente a la cámara y presione 'Escanear Rostro'.",
            fg=self.COLOR_ACCENT,
            bg=self.COLOR_CARD
        )

    def _actualizar_campo_otro_motivo(self, _event=None):
        """Muestra la especificación obligatoria cuando se elige el motivo Otro."""
        if self.ent_asunto_inv.get() == "Otro (Especifique)":
            self.frm_otro_motivo.pack(fill=tk.X, before=self.ent_empresa_inv, pady=(0, 4))
            self.ent_otro_motivo.focus_set()
        else:
            self.frm_otro_motivo.pack_forget()
            self.ent_otro_motivo.delete(0, tk.END)

    def _accion_escanear_rostro(self):
        """Escanea el rostro en vivo, valida duplicados inmediatamente y extrae el template biométrico."""
        modo = self.var_tipo_registro.get()
        if modo == "escolar" and not self.datos_escolares_confirmados:
            messagebox.showwarning(
                "Validación Escolar Requerida",
                "Primero debe ingresar el número de control y presionar 'Buscar en Base Escolar' para validar la identidad de la persona."
            )
            self.ent_matricula.focus_set()
            return
        elif modo == "invitado":
            nom = self.ent_nombre_inv.get().strip()
            asu = self.ent_asunto_inv.get().strip()
            otro = self.ent_otro_motivo.get().strip() if asu == "Otro (Especifique)" else ""
            if not nom or not asu or (asu == "Otro (Especifique)" and not otro):
                messagebox.showwarning(
                    "Datos de Invitado Requeridos",
                    "Debe registrar el nombre, el motivo de visita y, si eligió 'Otro', especificarlo antes de escanear el rostro."
                )
                if not nom:
                    self.ent_nombre_inv.focus_set()
                elif asu == "Otro (Especifique)" and not otro:
                    self.ent_otro_motivo.focus_set()
                else:
                    self.ent_asunto_inv.focus_set()
                return

        if self.cap is None or not self.cap.isOpened():
            self._registro_liveness_active = False
            self._registro_liveness_ok = False
            messagebox.showerror("Error de Cámara", "La cámara no está disponible.")
            return

        ret, frame = self.cap.read(timeout=1.0)
        if not ret:
            self._registro_liveness_active = False
            self._registro_liveness_ok = False
            messagebox.showerror("Error", "No se pudo leer el fotograma de la cámara.")
            return

        frame_mirror = cv2.flip(frame, 1)
        rgb_frame = cv2.cvtColor(frame_mirror, cv2.COLOR_BGR2RGB)

        boxes = self.encoder.detect_face_locations_scaled(rgb_frame, config.DETECTION_WIDTH)
        if len(boxes) == 0:
            self.lbl_scan_result.config(
                text="❌ No se detectó ningún rostro. Colóquese de frente al centro con buena iluminación.",
                fg="#FCA5A5",
                bg="#450A0A"
            )
            return

        if len(boxes) > 1:
            self.lbl_scan_result.config(
                text="❌ Múltiples personas en el encuadre. Solo debe colocarse UNA persona a la vez.",
                fg="#FCA5A5",
                bg="#450A0A"
            )
            return

        calidad_ok, mensaje_calidad = self.encoder.assess_capture_quality(rgb_frame, boxes[0])
        if not calidad_ok:
            self.lbl_scan_result.config(text=f"❌ {mensaje_calidad}", fg="#FCA5A5", bg="#450A0A")
            return

        encodings = self.encoder.extract_encodings(rgb_frame, boxes)
        if not encodings:
            self.lbl_scan_result.config(
                text="❌ No se pudo extraer el template biométrico. Intente de nuevo.",
                fg="#FCA5A5",
                bg="#450A0A"
            )
            return

        candidato_vector = encodings[0]

        # ── VERIFICACIÓN DE DUPLICADO INMEDIATA (¡AL MOMENTO DE ESCANEAR!) ──
        ya_registrado, est_existente, dist = verificar_rostro_previo(candidato_vector, self.db)
        if ya_registrado and est_existente:
            self.nuevo_vector_candidato = None
            self._capturas_vector_registro = []
            self._registro_liveness_ok = False
            self._registro_liveness_active = False
            self._registro_liveness_detector.reset()
            self._registro_liveness_encoding = None
            self.btn_guardar.config(state=tk.DISABLED)
            self._registro_ya_registrado_detectado = est_existente

            self.lbl_scan_result.config(
                text=f"⚠️ ROSTRO YA REGISTRADO: {est_existente.nombre} ({est_existente.matricula}). No requiere nuevo registro.",
                fg="#FCD34D",
                bg="#451A03"
            )
            alerta_msg = (
                f"⚠️ ¡ALTO! Este rostro YA ESTÁ REGISTRADO en el sistema:\n\n"
                f"• Nombre: {est_existente.nombre}\n"
                f"• Matrícula/ID: {est_existente.matricula}\n"
                f"• Carrera/Detalle: {est_existente.carrera or 'Sin detalle'}\n"
                f"• Similitud (Distancia L2): {dist:.4f} (<= {config.FACE_DISTANCE_THRESHOLD:.2f})\n\n"
                f"Esta persona ya cuenta con su registro biométrico activo."
            )
            messagebox.showwarning("Rostro Ya Registrado en el ITSX", alerta_msg)
            return

        # Si el rostro es NUEVO y requiere prueba de vitalidad rápida:
        if config.ENABLE_LIVENESS_CHECK and not self._registro_liveness_ok:
            if not self._registro_liveness_active:
                self.nuevo_vector_candidato = None
                self.btn_guardar.config(state=tk.DISABLED)
                self._registro_liveness_detector.reset()
                self._registro_liveness_started_at = time.time()
                self._registro_liveness_active = True
                self.lbl_scan_result.config(
                    text="👁️ Verificando vitalidad: parpadee una vez frente a la cámara...",
                    fg="#FDE047", bg="#78350F"
                )
                self.btn_escanear.config(text="⏳  Parpadee frente a la cámara…", state=tk.DISABLED)
            return

        # Rostro nuevo y vitalidad aprobada
        if self._capturas_vector_registro:
            distancia_misma_persona = min(
                float(np.linalg.norm(v - candidato_vector)) for v in self._capturas_vector_registro
            )
            if distancia_misma_persona > 0.70:
                self.lbl_scan_result.config(
                    text="❌ El rostro parece distinto al de las capturas previas. Confirme la identidad y vuelva a intentar.",
                    fg="#FCA5A5", bg="#450A0A"
                )
                return
            if distancia_misma_persona <= 0.30:
                self.lbl_scan_result.config(
                    text="❌ Captura demasiado similar a una anterior. Cambie ligeramente el ángulo o la expresión.",
                    fg="#FCA5A5", bg="#450A0A"
                )
                return

        self._capturas_vector_registro.append(candidato_vector)
        self.nuevo_vector_candidato = candidato_vector
        self._registro_liveness_active = False
        self._registro_ya_registrado_detectado = None
        self.lbl_scan_result.config(
            text=f"✅ Captura {len(self._capturas_vector_registro)}/5 aceptada. Puede guardar ahora o tomar otro ángulo.",
            fg="#34D399",
            bg="#064E3B"
        )
        self.step3_box.config(fg=self.COLOR_GREEN)
        self.btn_guardar.config(state=tk.NORMAL)
        if len(self._capturas_vector_registro) < 5:
            self.btn_escanear.config(text=f"📸  Capturar otro ángulo ({len(self._capturas_vector_registro)}/5)", state=tk.NORMAL)
        else:
            self.btn_escanear.config(text="✅  Máximo de 5 capturas alcanzado", state=tk.DISABLED)

    def _abrir_modal_aviso_privacidad(self):
        """Abre el Aviso de Privacidad con opción de otorgar o denegar consentimiento expreso (LFPDPPP)."""
        modo = self.var_tipo_registro.get() if hasattr(self, "var_tipo_registro") else "escolar"
        if modo == "escolar":
            matricula = self.ent_matricula.get().strip().upper() if hasattr(self, "ent_matricula") else "PROSPECTO"
            tipo = self.ent_tipo_persona.get().strip() if hasattr(self, "ent_tipo_persona") else "Estudiante"
        else:
            matricula = self.ent_matricula_inv.get().strip().upper() if hasattr(self, "ent_matricula_inv") else "INVITADO"
            tipo = "Invitado"

        def _on_accept():
            self.var_consentimiento.set(True)
            messagebox.showinfo(
                "Consentimiento Otorgado",
                "Se ha aceptado el tratamiento de datos biométricos conforme a los Arts. 3 y 13 de la LFPDPPP.",
                parent=self.root
            )

        def _on_reject():
            self.var_consentimiento.set(False)
            token = self.db.registrar_consentimiento(
                matricula=matricula or "PROSPECTO",
                tipo_usuario=tipo or "Estudiante",
                otorgado=False,
                observaciones="Rechazo explícito del titular en terminal de registro biométrico"
            )
            messagebox.showwarning(
                "Consentimiento Denegado",
                f"Ha denegado el tratamiento de datos biométricos.\n"
                f"Folio de negativa registrado en auditoría: {token[:16]}...\n\n"
                f"En apego estricto a la LFPDPPP, sus datos biométricos NO serán capturados ni almacenados.",
                parent=self.root
            )

        AvisoPrivacidadDialog(
            parent=self.root,
            on_accept=_on_accept,
            on_reject=_on_reject,
            matricula=matricula or "PROSPECTO",
            tipo_usuario=tipo or "Estudiante"
        )

    def _accion_guardar_registro(self):
        """Guarda al alumno, docente, personal o invitado en el padrón institucional."""
        if self.nuevo_vector_candidato is None:
            messagebox.showerror("Error", "Primero debe escanear y validar un rostro.")
            return
        if config.ENABLE_LIVENESS_CHECK and not self._registro_liveness_ok:
            self.nuevo_vector_candidato = None
            self.btn_guardar.config(state=tk.DISABLED)
            messagebox.showerror("Prueba de vida requerida", "Debe completar el parpadeo en cámara y mantener a la misma persona frente al sensor antes de guardar.")
            return

        # Validación obligatoria de Consentimiento Informado (LFPDPPP)
        if hasattr(self, "var_consentimiento") and not self.var_consentimiento.get():
            messagebox.showwarning(
                "Consentimiento Informado Requerido",
                "Conforme a los Arts. 3 y 13 de la LFPDPPP, es requisito indispensable aceptar el Aviso de Privacidad Institucional para registrar los datos biométricos."
            )
            return

        modo = self.var_tipo_registro.get()

        if modo == "escolar":
            matricula = self.ent_matricula.get().strip().upper()
            nombre = self.ent_nombre.get().strip()
            tipo = self.ent_tipo_persona.get().strip() or "Alumno"
            carrera = self.ent_carrera.get().strip()

            if not matricula or not nombre:
                messagebox.showerror("Campos Incompletos", "Debe validar primero la matrícula en la base escolar.")
                return

            detalle_carrera = f"{tipo}: {carrera}" if tipo != "Alumno" else carrera

        else:  # MODO INVITADO
            matricula = self.ent_matricula_inv.get().strip().upper()
            nombre = self.ent_nombre_inv.get().strip()
            asunto = self.ent_asunto_inv.get().strip()
            empresa = self.ent_empresa_inv.get().strip()
            if asunto == "Otro (Especifique)":
                especificacion = self.ent_otro_motivo.get().strip()
                if not especificacion:
                    messagebox.showerror("Falta especificar", "Escriba cuál es el motivo de visita.")
                    self.ent_otro_motivo.focus_set()
                    return
                asunto = f"Otro: {especificacion}"

            if not nombre or not asunto:
                messagebox.showerror("Campos Incompletos", "El nombre completo y el asunto son obligatorios para invitados.")
                return

            if not matricula:
                matricula = self._generar_folio_invitado()

            if empresa:
                detalle_carrera = f"Invitado ({empresa}): {asunto}"
            else:
                detalle_carrera = f"Invitado: {asunto}"

        alumno_m = self.db.get_estudiante_by_matricula(matricula)
        if alumno_m:
            messagebox.showerror(
                "Matrícula Duplicada",
                f"El identificador '{matricula}' ya pertenece a '{alumno_m.nombre}'. Operación cancelada."
            )
            return

        try:
            cantidad_capturas = len(self._capturas_vector_registro or [self.nuevo_vector_candidato])
            self.db.save_estudiante(
                matricula=matricula,
                nombre=nombre,
                carrera=detalle_carrera,
                embedding=np.asarray(self._capturas_vector_registro or [self.nuevo_vector_candidato], dtype=np.float64)
            )

            # Registrar formalmente el consentimiento en base de datos (PB-08)
            token_c = self.db.registrar_consentimiento(
                matricula=matricula,
                tipo_usuario=tipo if modo == "escolar" else "Invitado",
                otorgado=True,
                observaciones="Consentimiento informado aceptado durante alta en terminal biométrica"
            )

            self.nuevo_vector_candidato = None
            self._capturas_vector_registro = []
            self._registro_liveness_active = False
            self._registro_liveness_ok = False
            self._registro_liveness_detector.reset()
            self._registro_liveness_encoding = None
            self._recargar_alumnos()

            self.lbl_scan_result.config(
                text=f"🎉 ¡Éxito! '{nombre}' incorporado al padrón del ITSX ({cantidad_capturas} capturas biométricas cifradas).",
                fg="#34D399",
                bg="#064E3B"
            )
            self.btn_guardar.config(state=tk.DISABLED)
            self.btn_otro_registro.pack(fill=tk.X, pady=(6, 0))

            resp = messagebox.askyesno(
                "Registro Exitoso en ITSX",
                f"✓ Persona: {nombre}\n"
                f"✓ Identificador: {matricula}\n"
                f"✓ Detalle: {detalle_carrera}\n\n"
                f"✓ {cantidad_capturas} captura(s) biométrica(s) cifrada(s) en reposo (LFPDPPP).\n"
                f"✓ Fotograma destruido de memoria RAM.\n\n"
                f"¿Desea registrar a otra persona ahora?"
            )

            if resp:
                self._limpiar_formulario_registro()

        except ValueError as e:
            messagebox.showerror("Validación de Registro", str(e))
        except Exception as e:
            messagebox.showerror("Error al Guardar", f"No se pudo completar el registro: {e}")

    def _limpiar_formulario_registro(self):
        """Limpia y resetea el formulario por completo para permitir registros consecutivos sin bloqueos."""
        self.nuevo_vector_candidato = None
        self._capturas_vector_registro = []
        self._registro_liveness_active = False
        self._registro_liveness_ok = False
        self._registro_liveness_encoding = None
        self._registro_liveness_started_at = None
        self._registro_liveness_detector.reset()
        self.datos_escolares_confirmados = False
        if hasattr(self, "var_consentimiento"):
            self.var_consentimiento.set(False)

        # Limpiar campos escolares
        if hasattr(self, "ent_matricula"):
            self.ent_matricula.delete(0, tk.END)
        if hasattr(self, "ent_nombre"):
            self._set_entry_text(self.ent_nombre, "")
        if hasattr(self, "ent_tipo_persona"):
            self._set_entry_text(self.ent_tipo_persona, "")
        if hasattr(self, "ent_carrera"):
            self._set_entry_text(self.ent_carrera, "")
        if hasattr(self, "lbl_escolar_status"):
            self.lbl_escolar_status.config(
                text="ℹ️ Ingrese el número de control (ej. 208O0123 / DOC-1025) y presione 'Buscar'.",
                fg=self.COLOR_TEXT_MUTED,
                bg=self.COLOR_CARD
            )

        # Limpiar campos de invitado
        if hasattr(self, "ent_matricula_inv"):
            self._set_entry_text(self.ent_matricula_inv, self._generar_folio_invitado())
        if hasattr(self, "ent_nombre_inv"):
            self.ent_nombre_inv.delete(0, tk.END)
        if hasattr(self, "ent_asunto_inv"):
            self.ent_asunto_inv.set("Invitado")
        if hasattr(self, "ent_otro_motivo"):
            self.ent_otro_motivo.delete(0, tk.END)
        if hasattr(self, "frm_otro_motivo"):
            self.frm_otro_motivo.pack_forget()
        if hasattr(self, "ent_empresa_inv"):
            self.ent_empresa_inv.delete(0, tk.END)

        # Reset avisos y botones
        if hasattr(self, "lbl_scan_result"):
            self.lbl_scan_result.config(
                text="Coloque a la persona de frente al sensor y presione 'Escanear Rostro'.",
                fg=self.COLOR_TEXT_MUTED,
                bg=self.COLOR_CARD
            )
        if hasattr(self, "step2_box"):
            self.step2_box.config(fg=self.COLOR_TEXT_MUTED)
        if hasattr(self, "step3_box"):
            self.step3_box.config(fg=self.COLOR_TEXT_MUTED)
        self._registro_ya_registrado_detectado = None
        if hasattr(self, "btn_guardar"):
            self.btn_guardar.config(state=tk.DISABLED)
        if hasattr(self, "btn_escanear"):
            self.btn_escanear.config(text="📸  Escanear Rostro del Candidato", state=tk.NORMAL)
        if hasattr(self, "btn_otro_registro"):
            self.btn_otro_registro.pack_forget()

        # Foco según el modo
        if hasattr(self, "var_tipo_registro") and self.var_tipo_registro.get() == "escolar":
            if hasattr(self, "ent_matricula"):
                self.ent_matricula.focus_set()
        else:
            if hasattr(self, "ent_nombre_inv"):
                self.ent_nombre_inv.focus_set()

    def _habilitar_formulario(self):
        pass

    def _deshabilitar_formulario(self):
        self._limpiar_formulario_registro()

    def _accion_guardar_alumno(self):
        self._accion_guardar_registro()

    # -------------------------------------------------------------------------
    # GESTIÓN DE PADRÓN Y AUDITORÍA
    # -------------------------------------------------------------------------
    # PESTAÑA 4: CONFIGURACIÓN DE CÁMARAS (ADMIN)
    # -------------------------------------------------------------------------
    def _build_tab_configuracion(self):
        """Construye la interfaz de la pestaña de Configuración de Cámaras."""
        main_box = tk.Frame(self.tab_configuracion, bg=self.COLOR_BG, padx=15, pady=15)
        main_box.pack(fill=tk.BOTH, expand=True)

        # Panel izquierdo: tabla de cámaras
        left_panel = tk.Frame(main_box, bg=self.COLOR_PANEL)
        left_panel.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 12))

        tk.Label(left_panel, text="CÁMARAS CONFIGURADAS", font=("Helvetica", 12, "bold"), fg=self.COLOR_GOLD_ITSX, bg=self.COLOR_PANEL).pack(anchor=tk.W, pady=(0, 8))

        cols = ("id", "nombre", "ip", "usuario", "puerto", "ruta_rtsp", "activa")
        self.tree_camaras = ttk.Treeview(left_panel, columns=cols, show="headings", height=12)
        for col in cols:
            self.tree_camaras.heading(col, text=col.upper())
        self.tree_camaras.column("id", width=40, anchor=tk.CENTER)
        self.tree_camaras.column("activa", width=60, anchor=tk.CENTER)
        self.tree_camaras.pack(fill=tk.BOTH, expand=True)
        self.tree_camaras.bind("<<TreeviewSelect>>", self._on_seleccionar_camara)

        # Panel derecho: formulario de edición/creación
        right_panel = tk.Frame(main_box, bg=self.COLOR_PANEL, width=350)
        right_panel.pack(side=tk.RIGHT, fill=tk.Y)
        right_panel.pack_propagate(False)

        tk.Label(right_panel, text="Detalle de Cámara", font=("Helvetica", 12, "bold"), fg=self.COLOR_GOLD_ITSX, bg=self.COLOR_PANEL).pack(pady=(0, 8))

        form_frame = tk.Frame(right_panel, bg=self.COLOR_PANEL)
        form_frame.pack(fill=tk.X, pady=4)

        # Nombre
        tk.Label(form_frame, text="Nombre:", fg=self.COLOR_TEXT, bg=self.COLOR_PANEL).grid(row=0, column=0, sticky=tk.W, pady=2)
        self.ent_cam_nombre = tk.Entry(form_frame)
        self.ent_cam_nombre.grid(row=0, column=1, pady=2, sticky=tk.EW)
        # IP
        tk.Label(form_frame, text="IP:", fg=self.COLOR_TEXT, bg=self.COLOR_PANEL).grid(row=1, column=0, sticky=tk.W, pady=2)
        self.ent_cam_ip = tk.Entry(form_frame)
        self.ent_cam_ip.grid(row=1, column=1, pady=2, sticky=tk.EW)
        # Usuario
        tk.Label(form_frame, text="Usuario:", fg=self.COLOR_TEXT, bg=self.COLOR_PANEL).grid(row=2, column=0, sticky=tk.W, pady=2)
        self.ent_cam_user = tk.Entry(form_frame)
        self.ent_cam_user.grid(row=2, column=1, pady=2, sticky=tk.EW)
        # Contraseña
        tk.Label(form_frame, text="Contraseña:", fg=self.COLOR_TEXT, bg=self.COLOR_PANEL).grid(row=3, column=0, sticky=tk.W, pady=2)
        self.ent_cam_pass = tk.Entry(form_frame, show="*")
        self.ent_cam_pass.grid(row=3, column=1, pady=2, sticky=tk.EW)
        # Puerto
        tk.Label(form_frame, text="Puerto:", fg=self.COLOR_TEXT, bg=self.COLOR_PANEL).grid(row=4, column=0, sticky=tk.W, pady=2)
        self.ent_cam_puerto = tk.Entry(form_frame)
        self.ent_cam_puerto.grid(row=4, column=1, pady=2, sticky=tk.EW)
        # Ruta RTSP
        tk.Label(form_frame, text="Ruta RTSP:", fg=self.COLOR_TEXT, bg=self.COLOR_PANEL).grid(row=5, column=0, sticky=tk.W, pady=2)
        self.ent_cam_rtsp = tk.Entry(form_frame)
        self.ent_cam_rtsp.grid(row=5, column=1, pady=2, sticky=tk.EW)
        # Activa (checkbox)
        self.var_cam_activa = tk.BooleanVar()
        chk_activa = tk.Checkbutton(form_frame, text="Activa", variable=self.var_cam_activa, bg=self.COLOR_PANEL, fg=self.COLOR_TEXT, selectcolor=self.COLOR_CARD)
        chk_activa.grid(row=6, column=0, columnspan=2, pady=4)

        for i in range(2):
            form_frame.columnconfigure(i, weight=1)

        # Botones de acción
        btn_box = tk.Frame(right_panel, bg=self.COLOR_PANEL)
        btn_box.pack(fill=tk.X, pady=12)

        btn_guardar = tk.Button(btn_box, text="💾 Guardar", bg=self.COLOR_GREEN, fg="#ffffff", command=self._guardar_camara)
        btn_guardar.pack(fill=tk.X, pady=2)
        btn_actualizar = tk.Button(btn_box, text="🔄 Actualizar", bg=self.COLOR_ACCENT, fg="#ffffff", command=self._actualizar_camara_seleccionada)
        btn_actualizar.pack(fill=tk.X, pady=2)
        btn_eliminar = tk.Button(btn_box, text="🗑️ Eliminar", bg=self.COLOR_RED, fg="#ffffff", command=self._eliminar_camara_seleccionada)
        btn_eliminar.pack(fill=tk.X, pady=2)
        btn_test = tk.Button(btn_box, text="⚙️ Probar Conexión", bg=self.COLOR_CARD, fg=self.COLOR_TEXT, command=self._probar_conexion_camara)
        btn_test.pack(fill=tk.X, pady=2)
        btn_activar = tk.Button(btn_box, text="🚀 Activar", bg=self.COLOR_GOLD_ITSX, fg="#0F172A", command=self._activar_camara_seleccionada)
        btn_activar.pack(fill=tk.X, pady=2)

        # Cargar datos iniciales
        self._cargar_tabla_camaras()

    def _cargar_tabla_camaras(self):
        """Recarga el Treeview con la lista de cámaras de la base de datos."""
        for row in getattr(self, "tree_camaras", []).get_children():
            self.tree_camaras.delete(row)
        camaras = self.db.obtener_camaras()
        for cam in camaras:
            self.tree_camaras.insert("", tk.END, values=(cam.id, cam.nombre, cam.ip, cam.usuario, cam.puerto, cam.ruta_rtsp, "✅" if cam.activa else "❌"))

    def _on_seleccionar_camara(self, event):
        """Puebla el formulario con los datos de la cámara seleccionada."""
        sel = self.tree_camaras.selection()
        if not sel:
            return
        item = self.tree_camaras.item(sel[0])
        vals = item["values"]
        # vals corresponde a (id, nombre, ip, usuario, puerto, ruta_rtsp, activa)
        self._camara_seleccionada_id = vals[0]
        self.ent_cam_nombre.delete(0, tk.END); self.ent_cam_nombre.insert(0, vals[1])
        self.ent_cam_ip.delete(0, tk.END); self.ent_cam_ip.insert(0, vals[2])
        self.ent_cam_user.delete(0, tk.END); self.ent_cam_user.insert(0, vals[3])
        # La contraseña no se almacena en texto plano, dejamos campo vacío.
        self.ent_cam_pass.delete(0, tk.END)
        self.ent_cam_puerto.delete(0, tk.END); self.ent_cam_puerto.insert(0, vals[4])
        self.ent_cam_rtsp.delete(0, tk.END); self.ent_cam_rtsp.insert(0, vals[5])
        self.var_cam_activa.set(vals[6] == "✅")

    def _prompt_admin(self):
        """Muestra el diálogo de confirmación de administrador y devuelve (usuario, password) o None."""
        # Utilizamos el método de clase 'solicitar' que maneja la lógica modal y devuelve (autorizado, usuario, password)
        autorizado, admin_user, admin_pass = ConfirmAdminDialog.solicitar(
            parent=self.root,
            db=self.db,
            accion_titulo="Operación Administrativa",
            mensaje_detalles="Se requiere confirmar credenciales de administrador para esta acción."
        )
        if autorizado and admin_user and admin_pass:
            return admin_user, admin_pass
        return None

    def _guardar_camara(self):
        """Guarda una nueva cámara después de validar credenciales de administrador."""
        creds = self._prompt_admin()
        if not creds:
            messagebox.showwarning("Permiso", "Operación cancelada o sin credenciales de administrador.")
            return
        admin_user, admin_pass = creds
        nombre = self.ent_cam_nombre.get().strip()
        ip = self.ent_cam_ip.get().strip()
        usuario = self.ent_cam_user.get().strip()
        password = self.ent_cam_pass.get().strip()
        puerto = int(self.ent_cam_puerto.get().strip() or 554)
        ruta = self.ent_cam_rtsp.get().strip() or "/stream2"
        activa = self.var_cam_activa.get()
        cam_id, msg = self.db.guardar_camara(nombre, ip, usuario, password, puerto, ruta, activa, admin_user, admin_pass)
        if cam_id:
            messagebox.showinfo("Éxito", msg)
            self._cargar_tabla_camaras()
        else:
            messagebox.showerror("Error", msg)

    def _actualizar_camara_seleccionada(self):
        """Actualiza la cámara seleccionada en el árbol."""
        if not hasattr(self, "_camara_seleccionada_id"):
            messagebox.showwarning("Selección", "Primero seleccione una cámara de la tabla.")
            return
        creds = self._prompt_admin()
        if not creds:
            return
        admin_user, admin_pass = creds
        nombre = self.ent_cam_nombre.get().strip()
        ip = self.ent_cam_ip.get().strip()
        usuario = self.ent_cam_user.get().strip()
        password = self.ent_cam_pass.get().strip()
        puerto = int(self.ent_cam_puerto.get().strip() or 554)
        ruta = self.ent_cam_rtsp.get().strip() or "/stream2"
        activa = self.var_cam_activa.get()
        ok, msg = self.db.actualizar_camara(
            camara_id=self._camara_seleccionada_id,
            nombre=nombre,
            ip=ip,
            usuario=usuario,
            password_plana=password,
            puerto=puerto,
            ruta_rtsp=ruta,
            activa=activa,
            admin_username=admin_user,
            admin_password=admin_pass
        )
        if ok:
            messagebox.showinfo("Éxito", msg)
            self._cargar_tabla_camaras()
        else:
            messagebox.showerror("Error", msg)

    def _eliminar_camara_seleccionada(self):
        """Elimina la cámara seleccionada tras confirmación y credenciales de admin."""
        if not hasattr(self, "_camara_seleccionada_id"):
            messagebox.showwarning("Selección", "Primero seleccione una cámara.")
            return
        if not messagebox.askyesno("Confirmar", "¿Eliminar la cámara seleccionada?"):
            return
        creds = self._prompt_admin()
        if not creds:
            return
        admin_user, admin_pass = creds
        ok, msg = self.db.eliminar_camara(self._camara_seleccionada_id, admin_user, admin_pass)
        if ok:
            messagebox.showinfo("Éxito", msg)
            self._cargar_tabla_camaras()
        else:
            messagebox.showerror("Error", msg)

    def _activar_camara_seleccionada(self):
        """Marca la cámara seleccionada como activa y actualiza el streaming."""
        if not hasattr(self, "_camara_seleccionada_id"):
            messagebox.showwarning("Selección", "Primero seleccione una cámara.")
            return
        if not self.db.activar_camara(self._camara_seleccionada_id):
            messagebox.showerror("Error", "No se pudo activar la cámara.")
            return
        # Recargar lista para reflejar cambio
        self._cargar_tabla_camaras()
        # Cambiar fuente de video en la aplicación
        cam = self.db.obtener_camara_por_id(self._camara_seleccionada_id)
        if cam:
            self._cambiar_fuente_camara(cam.get_rtsp_url() if cam.ip not in ("0", "", "localhost_cam") else int(cam.ip), cam.nombre)
            messagebox.showinfo("Activada", f"Cámara '{cam.nombre}' ahora es la activa.")

    def _probar_conexion_camara(self):
        """Prueba la conexión a la cámara en un hilo secundario y muestra el resultado."""
        ip = self.ent_cam_ip.get().strip()
        if not ip:
            messagebox.showwarning("Campo requerido", "Ingrese la dirección IP o índice de la cámara.")
            return

        try:
            puerto = int(self.ent_cam_puerto.get().strip() or 554)
        except ValueError:
            puerto = 554

        ruta = self.ent_cam_rtsp.get().strip() or "/stream2"
        user = self.ent_cam_user.get().strip()
        pwd = self.ent_cam_pass.get().strip()

        # Mostrar indicador de progreso mientras se prueba
        self.lbl_status.config(text="⏳ Probando conexión con la cámara...", fg=self.COLOR_GOLD_ITSX)
        self.root.update_idletasks()

        # Tkinter NO es thread-safe: llamar root.after() desde otro hilo puede
        # provocar 'Violación de segmento'. El hilo solo deposita el resultado en
        # una cola y el hilo principal la revisa periódicamente.
        resultado_q: "queue.Queue" = queue.Queue(maxsize=1)

        def _on_resultado(resultado):
            resultado_q.put(resultado)

        def _revisar_resultado():
            try:
                exito, mensaje, resolucion, fps = resultado_q.get_nowait()
            except queue.Empty:
                self.root.after(150, _revisar_resultado)
                return
            if exito:
                res_str = f"{resolucion[0]}x{resolucion[1]} px" if resolucion else "desconocida"
                messagebox.showinfo("Prueba de Conexión",
                                    f"✅ Conexión exitosa\n\nResolución: {res_str}\nFPS: ~{fps:.0f}\n\n{mensaje}")
                self.lbl_status.config(text="🟢 Sistema Biométrico ITSX Operativo", fg=self.COLOR_GREEN)
            else:
                messagebox.showerror("Prueba de Conexión", f"❌ Sin conexión\n\n{mensaje}")
                self.lbl_status.config(text="🔴 Prueba de cámara fallida", fg=self.COLOR_RED)

        # Llamada correcta: ip, user, password, port, ruta, callback
        test_camera_connection_async(ip, user, pwd, puerto, ruta, _on_resultado)
        self.root.after(150, _revisar_resultado)

    # -------------------------------------------------------------------------
    # PESTAÑA 5: SEGURIDAD Y AUDITORÍA (ADMIN)
    # -------------------------------------------------------------------------
    def _build_tab_seguridad(self):
        """Construye la interfaz de la pestaña de Seguridad y Auditoría (bitácora de eventos)."""
        main_box = tk.Frame(self.tab_seguridad, bg=self.COLOR_BG, padx=15, pady=15)
        main_box.pack(fill=tk.BOTH, expand=True)

        toolbar = tk.Frame(main_box, bg=self.COLOR_BG)
        toolbar.pack(fill=tk.X, pady=(0, 8))
        tk.Label(toolbar, text="BITÁCORA DE AUDITORÍA Y SEGURIDAD", font=("Helvetica", 13, "bold"), fg=self.COLOR_GOLD_ITSX, bg=self.COLOR_BG).pack(side=tk.LEFT)

        btn_crear_usr = tk.Button(
            toolbar, text="👤➕  Registrar Nuevo Usuario / Rol", font=("Helvetica", 10, "bold"),
            bg=self.COLOR_GREEN, fg="#ffffff", relief=tk.FLAT, padx=14, pady=6, cursor="hand2",
            command=self._abrir_crear_usuario
        )
        btn_crear_usr.pack(side=tk.RIGHT, padx=5)

        tk.Button(toolbar, text="👥  Administrar usuarios", font=("Helvetica", 10, "bold"),
                  bg="#D97706", fg="#ffffff", relief=tk.FLAT, padx=14, pady=6,
                  cursor="hand2", command=self._administrar_usuarios).pack(side=tk.RIGHT, padx=5)

        btn_refresh = tk.Button(toolbar, text="🔄  Actualizar", font=("Helvetica", 10, "bold"), bg=self.COLOR_PANEL, fg="#ffffff", relief=tk.FLAT, padx=14, pady=6, cursor="hand2", command=self._cargar_auditoria)
        btn_refresh.pack(side=tk.RIGHT, padx=5)

        cols_aud = ("id", "usuario", "operacion", "entidad", "detalles", "resultado", "timestamp")
        self.tree_auditoria = ttk.Treeview(main_box, columns=cols_aud, show="headings", height=20)
        for col in cols_aud:
            self.tree_auditoria.heading(col, text=col.upper())
        self.tree_auditoria.column("id", width=40, anchor=tk.CENTER)
        self.tree_auditoria.column("timestamp", width=150)
        self.tree_auditoria.pack(fill=tk.BOTH, expand=True)

        self._cargar_auditoria()

    def _cargar_auditoria(self):
        """Carga los últimos eventos de auditoría en el Treeview."""
        for row in getattr(self, "tree_auditoria", []).get_children():
            self.tree_auditoria.delete(row)
        logs = self.db.obtener_bitacora_auditoria(limit=200)
        for log in logs:
            self.tree_auditoria.insert("", tk.END, values=(log.id, log.usuario, log.operacion, log.entidad, log.detalles, log.resultado, log.timestamp))

    def _administrar_usuarios(self):
        """Lista, edita y elimina cuentas con una reautenticación administrativa."""
        win = tk.Toplevel(self.root)
        win.title("Administrar usuarios")
        win.geometry("900x560")
        win.minsize(760, 460)
        win.configure(bg=self.COLOR_BG)
        win.transient(self.root)
        header = tk.Frame(win, bg=self.COLOR_PANEL, padx=22, pady=18)
        header.pack(fill=tk.X, padx=16, pady=(16, 8))
        tk.Label(header, text="Administración de usuarios", font=("Helvetica", 16, "bold"),
                 fg=self.COLOR_GOLD_ITSX, bg=self.COLOR_PANEL).pack(anchor=tk.W)
        tk.Label(header, text="Consulta y gestiona las cuentas y roles del sistema.",
                 font=("Helvetica", 10), fg=self.COLOR_TEXT_MUTED, bg=self.COLOR_PANEL).pack(anchor=tk.W, pady=(4, 0))
        wrap = tk.Frame(win, bg=self.COLOR_PANEL, padx=16, pady=14)
        wrap.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 16))
        cols = ("username", "nombre", "rol", "estado")
        tree = ttk.Treeview(wrap, columns=cols, show="headings", height=14)
        for col, label, width in (("username", "Usuario", 170), ("nombre", "Nombre completo", 360), ("rol", "Rol", 150), ("estado", "Estado", 120)):
            tree.heading(col, text=label)
            tree.column(col, width=width, anchor=tk.W if col in ("username", "nombre") else tk.CENTER,
                        stretch=col == "nombre")

        def cargar():
            tree.delete(*tree.get_children())
            for usr in self.db.obtener_usuarios():
                tree.insert("", tk.END, values=(usr.username, usr.nombre_completo, usr.rol, "Activo" if usr.activo else "Inactivo"))

        def usuario_seleccionado():
            sel = tree.selection()
            return tree.item(sel[0], "values") if sel else None

        def editar():
            row = usuario_seleccionado()
            if not row:
                messagebox.showinfo("Seleccionar usuario", "Seleccione una cuenta para editar.", parent=win)
                return
            usr = next((u for u in self.db.obtener_usuarios() if u.username == row[0]), None)
            if not usr:
                cargar()
                return
            form = EditarUsuarioDialog(win, usr)
            win.wait_window(form)
            if not form.confirmado:
                return
            autorizado, admin_user, admin_pass = ConfirmAdminDialog.solicitar(
                win, self.db, f"Editar usuario {usr.username}",
                f"Cuenta: {form.datos['username']}\nNombre: {form.datos['nombre']}\nRol: {form.datos['rol']}"
            )
            if not autorizado:
                return
            ok, msg = self.db.actualizar_usuario_admin(usr.username, form.datos["username"], form.datos["nombre"],
                                                       form.datos["rol"], form.datos["password"], admin_user, admin_pass)
            if ok and self.current_user and self.current_user.username.casefold() == usr.username.casefold():
                self.current_user.username = form.datos["username"]
                self.current_user.nombre_completo = form.datos["nombre"]
                self.current_user.rol = form.datos["rol"]
            (messagebox.showinfo if ok else messagebox.showerror)("Administrar usuarios", msg, parent=win)
            if ok:
                cargar()
                self._cargar_auditoria()

        def eliminar():
            row = usuario_seleccionado()
            if not row:
                messagebox.showinfo("Seleccionar usuario", "Seleccione una cuenta para eliminar.", parent=win)
                return
            if not messagebox.askyesno("Confirmar eliminación", f"¿Eliminar el usuario '{row[0]}'?", parent=win):
                return
            autorizado, admin_user, admin_pass = ConfirmAdminDialog.solicitar(
                win, self.db, f"Eliminar usuario {row[0]}", f"Se eliminará la cuenta de {row[1]}."
            )
            if not autorizado:
                return
            ok, msg = self.db.eliminar_usuario_admin(row[0], admin_user, admin_pass,
                                                     self.current_user.username if self.current_user else None)
            (messagebox.showinfo if ok else messagebox.showerror)("Administrar usuarios", msg, parent=win)
            if ok:
                cargar()
                self._cargar_auditoria()

        buttons = tk.Frame(wrap, bg=self.COLOR_PANEL)
        buttons.pack(fill=tk.X, pady=(10, 0))
        tk.Button(buttons, text="Editar seleccionado", command=editar, bg=self.COLOR_GOLD_ITSX, fg="#0B1120" if self.tema == "oscuro" else "#FFFFFF", relief=tk.FLAT, padx=16, pady=9, cursor="hand2").pack(side=tk.LEFT)
        tk.Button(buttons, text="Eliminar seleccionado", command=eliminar, bg=self.COLOR_RED, fg="white", relief=tk.FLAT, padx=16, pady=9, cursor="hand2").pack(side=tk.LEFT, padx=8)
        tk.Button(buttons, text="Actualizar lista", command=cargar, bg=self.COLOR_CARD, fg=self.COLOR_TEXT, relief=tk.FLAT, padx=16, pady=9, cursor="hand2").pack(side=tk.RIGHT)
        # Empaquetar la tabla después de la barra de acciones reserva siempre
        # espacio visible para los botones en la parte inferior del diálogo.
        tree.pack(fill=tk.BOTH, expand=True)
        cargar()

    # -------------------------------------------------------------------------
    def _abrir_crear_usuario(self):
        """Abre el diálogo para registrar un nuevo usuario / rol del sistema con autorización admin."""
        dlg = CrearUsuarioDialog(self.root)
        dlg.wait_window()

        if not getattr(dlg, "confirmado", False) or not getattr(dlg, "datos", None):
            return

        autorizado, admin_user, admin_pass = ConfirmAdminDialog.solicitar(
            parent=self.root,
            db=self.db,
            accion_titulo=f"Alta de Usuario: {dlg.datos.get('username')}",
            mensaje_detalles=f"Nombre: {dlg.datos.get('nombre')}\nRol solicitado: {dlg.datos.get('rol')}"
        )
        if not autorizado or not admin_user or not admin_pass:
            messagebox.showwarning("Cancelado", "Operación cancelada. Se requieren credenciales válidas de administrador.")
            return

        ok, msg = self.db.crear_usuario(
            username=dlg.datos["username"],
            password=dlg.datos["password"],
            nombre_completo=dlg.datos["nombre"],
            rol=dlg.datos["rol"],
            admin_user=admin_user,
            admin_pass=admin_pass
        )
        if ok:
            messagebox.showinfo("Usuario Registrado", msg)
            self._cargar_auditoria()
        else:
            messagebox.showerror("Error al Crear Usuario", msg)

    def _abrir_cambiar_password(self):
        """Abre el diálogo para que el usuario actual cambie su contraseña (Aleida)."""
        if not self.current_user:
            messagebox.showinfo("Sesión Requerida", "Debe iniciar sesión para cambiar su contraseña.")
            return

        dlg = CambiarPasswordDialog(self.root, self.db, self.current_user.username)
        dlg.wait_window()
        if getattr(dlg, "exito", False):
            self._cargar_auditoria()

    def _generar_reporte_diario_automatico(self):
        """Genera el reporte diario oficial en Excel con nombre normalizado (Guadalupe Velázquez)."""
        try:
            ruta_rep = generar_reporte_diario_excel()
            messagebox.showinfo(
                "Reporte Diario Generado",
                f"✓ Reporte diario oficial en Excel generado exitosamente:\n\n{ruta_rep}"
            )
        except Exception as e:
            messagebox.showerror("Error", f"No se pudo generar el reporte diario: {e}")

    # -------------------------------------------------------------------------
    def _cargar_tablas_bitacora(self):
        """Carga los registros y aplica los filtros activos."""
        self._cache_raw_accesos = self.db.get_recent_accesos(limit=100)
        self._cache_raw_estudiantes = self.db.get_all_active_estudiantes()
        self._filtrar_accesos()
        self._filtrar_estudiantes()

    def _autorizar_acceso_manual(self):
        """Registra una autorización excepcional identificada y con motivo obligatorio."""
        dialog = tk.Toplevel(self.root)
        dialog.title("Autorización manual de contingencia")
        dialog.configure(bg=self.COLOR_PANEL)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)
        body = tk.Frame(dialog, bg=self.COLOR_PANEL, padx=18, pady=16)
        body.pack(fill=tk.BOTH, expand=True)
        tk.Label(body, text="REGISTRO MANUAL DE ACCESO", font=("Helvetica", 12, "bold"),
                 fg=self.COLOR_GOLD_ITSX, bg=self.COLOR_PANEL).pack(anchor=tk.W, pady=(0, 8))
        tk.Label(body, text="Úselo cuando la cámara no esté disponible. Se auditará como contingencia.",
                 wraplength=420, justify=tk.LEFT, fg=self.COLOR_TEXT, bg=self.COLOR_PANEL).pack(anchor=tk.W, pady=(0, 10))
        tk.Label(body, text="Matrícula / identificador:", fg=self.COLOR_TEXT, bg=self.COLOR_PANEL).pack(anchor=tk.W)
        ent_mat = tk.Entry(body, width=38)
        ent_mat.pack(fill=tk.X, pady=(2, 8))
        tk.Label(body, text="Nombre (necesario si la base de datos no responde):", fg=self.COLOR_TEXT, bg=self.COLOR_PANEL).pack(anchor=tk.W)
        ent_nombre_manual = tk.Entry(body, width=38)
        ent_nombre_manual.pack(fill=tk.X, pady=(2, 8))
        tk.Label(body, text="Motivo obligatorio:", fg=self.COLOR_TEXT, bg=self.COLOR_PANEL).pack(anchor=tk.W)
        ent_motivo = tk.Entry(body, width=38)
        ent_motivo.pack(fill=tk.X, pady=(2, 12))

        def guardar():
            matricula = ent_mat.get().strip().upper()
            nombre_manual = ent_nombre_manual.get().strip()
            motivo = ent_motivo.get().strip()
            if not matricula or not motivo:
                messagebox.showwarning("Datos requeridos", "Ingrese identificador y motivo.", parent=dialog)
                return
            estudiante = None
            base_disponible = True
            try:
                estudiante = self.db.get_estudiante_by_matricula(matricula)
            except Exception:
                base_disponible = False
            if base_disponible and (not estudiante or not estudiante.activo):
                messagebox.showerror("No encontrado", "El identificador no corresponde a una persona activa del padrón.", parent=dialog)
                return
            if not estudiante and not nombre_manual:
                messagebox.showwarning("Nombre requerido", "La base no respondió: capture el nombre para dejar un registro manual pendiente.", parent=dialog)
                return
            nombre_autorizado = estudiante.nombre if estudiante else nombre_manual
            estudiante_id = estudiante.id if estudiante else None
            operador = self.current_user.username if self.current_user else "OPERADOR_DESCONOCIDO"
            try:
                acceso = self.db.log_acceso(
                    estudiante_id=estudiante_id, matricula=matricula,
                    nombre=nombre_autorizado, distancia=0.0, estado="PERMITIDO",
                    tipo_usuario="contingencia_manual",
                    condicion_luz=f"Manual por {operador}: {motivo[:180]}"
                )
                try:
                    self.db.log_auditoria(
                        operador, "AUTORIZAR_ACCESO_MANUAL", "ACCESO",
                        f"Autorización manual para {matricula} ({nombre_autorizado}); motivo: {motivo[:300]}",
                        "EXITO"
                    )
                except Exception as exc:
                    # log_acceso ya coloca el evento en el buffer durable si la BD no responde.
                    print(f"[!] Evento manual guardado en contingencia; auditoría inmediata pendiente: {exc}")
                resultado = "guardado en el buffer de contingencia para sincronización" if acceso.id == -1 else "guardado en la bitácora"
                messagebox.showinfo("Acceso registrado", f"Autorización manual registrada para {nombre_autorizado} y {resultado}.", parent=dialog)
                dialog.destroy()
                try:
                    self._cargar_tablas_bitacora()
                except Exception:
                    pass
            except Exception as exc:
                messagebox.showerror("No se pudo registrar", str(exc), parent=dialog)

        actions = tk.Frame(body, bg=self.COLOR_PANEL)
        actions.pack(fill=tk.X)
        tk.Button(actions, text="Cancelar", command=dialog.destroy).pack(side=tk.RIGHT, padx=(6, 0))
        tk.Button(actions, text="Registrar autorización", command=guardar).pack(side=tk.RIGHT)
        ent_mat.focus_set()

    def _filtrar_accesos(self):
        """
        Filtra la tabla de accesos por estado, rango de fechas, rango de horas y texto en tiempo real (PB-07).
        Incorpora validaciones estrictas (Samantha) y retroalimentación explícita (Aleida).
        """
        if not hasattr(self, "tree_accesos"):
            return
        for row in self.tree_accesos.get_children():
            self.tree_accesos.delete(row)

        if hasattr(self, "lbl_aviso_filtro_accesos"):
            self.lbl_aviso_filtro_accesos.config(text="", fg=self.COLOR_GOLD_ITSX)

        filtro_estado = getattr(self, "cmb_filtro_estado", None)
        estado_sel = filtro_estado.get() if filtro_estado else "Todos"

        filtro_fecha_ini = getattr(self, "ent_filtro_fecha_ini", None)
        f_ini = filtro_fecha_ini.get().strip() if filtro_fecha_ini else ""

        filtro_fecha_fin = getattr(self, "ent_filtro_fecha_fin", None)
        f_fin = filtro_fecha_fin.get().strip() if filtro_fecha_fin else ""

        filtro_hora_ini = getattr(self, "ent_filtro_hora_ini", None)
        h_ini = filtro_hora_ini.get().strip() if filtro_hora_ini else ""

        filtro_hora_fin = getattr(self, "ent_filtro_hora_fin", None)
        h_fin = filtro_hora_fin.get().strip() if filtro_hora_fin else ""

        filtro_txt = getattr(self, "ent_buscar_acceso", None)
        txt_query = filtro_txt.get().strip().lower() if filtro_txt else ""

        # --- VALIDACIONES DE CAMPOS VACÍOS PARCIALES Y FORMATOS (Samantha: Regla explícita) ---
        # 1. Validación de fechas
        if f_ini and not f_fin:
            if hasattr(self, "lbl_aviso_filtro_accesos"):
                self.lbl_aviso_filtro_accesos.config(
                    text="⚠️ Rango incompleto: Ha especificado Fecha Inicial pero falta Fecha Final.",
                    fg=self.COLOR_RED
                )
            return

        if f_fin and not f_ini:
            if hasattr(self, "lbl_aviso_filtro_accesos"):
                self.lbl_aviso_filtro_accesos.config(
                    text="⚠️ Rango incompleto: Ha especificado Fecha Final pero falta Fecha Inicial.",
                    fg=self.COLOR_RED
                )
            return

        # 2. Validación de horas
        if h_ini and not h_fin:
            if hasattr(self, "lbl_aviso_filtro_accesos"):
                self.lbl_aviso_filtro_accesos.config(
                    text="⚠️ Rango incompleto: Ha especificado Hora Inicial pero falta Hora Final.",
                    fg=self.COLOR_RED
                )
            return

        if h_fin and not h_ini:
            if hasattr(self, "lbl_aviso_filtro_accesos"):
                self.lbl_aviso_filtro_accesos.config(
                    text="⚠️ Rango incompleto: Ha especificado Hora Final pero falta Hora Inicial.",
                    fg=self.COLOR_RED
                )
            return

        # 3. Validación real de fechas (rechazar 2026-13-45)
        date_ini_obj, date_fin_obj = None, None
        if f_ini and f_fin:
            ok_rango, msg_rango = validar_rango_fechas(f_ini, f_fin)
            if not ok_rango:
                if hasattr(self, "lbl_aviso_filtro_accesos"):
                    self.lbl_aviso_filtro_accesos.config(text=f"⚠️ {msg_rango}", fg=self.COLOR_RED)
                return
            _, date_ini_obj, _ = validar_fecha(f_ini)
            _, date_fin_obj, _ = validar_fecha(f_fin)

        # 4. Validación real de horas (rechazar 25:99)
        time_ini_obj, time_fin_obj = None, None
        if h_ini and h_fin:
            ok_h_rango, msg_h_rango = validar_rango_horas(h_ini, h_fin)
            if not ok_h_rango:
                if hasattr(self, "lbl_aviso_filtro_accesos"):
                    self.lbl_aviso_filtro_accesos.config(text=f"⚠️ {msg_h_rango}", fg=self.COLOR_RED)
                return
            _, time_ini_obj, _ = validar_hora(h_ini)
            _, time_fin_obj, _ = validar_hora(h_fin)

        # 5. Validación de matrícula si el usuario ingresó un patrón tipo matrícula (Darian)
        if txt_query:
            # Si parece un intento de matrícula (inicia con dígitos o INV-)
            txt_upper = txt_query.strip().upper()
            if any(c.isdigit() for c in txt_upper) or txt_upper.startswith("INV-") or txt_upper.startswith("DOC-"):
                # Si contiene caracteres prohibidos evidentes como #, ?, $, advertir antes de consultar
                valida_mat, msg_mat = validar_matricula_itsx(txt_upper)
                if not valida_mat and ("caracteres inválidos" in msg_mat or len(txt_upper) > 9):
                    if hasattr(self, "lbl_aviso_filtro_accesos"):
                        self.lbl_aviso_filtro_accesos.config(text=f"⚠️ {msg_mat}", fg=self.COLOR_RED)
                    return

        self._accesos_filtrados_actuales = []

        for log in getattr(self, "_cache_raw_accesos", []):
            if estado_sel == "✓ AUTORIZADO" and log.estado != "PERMITIDO":
                continue
            if estado_sel == "✗ DENEGADO" and log.estado == "PERMITIDO":
                continue

            ts = str(log.timestamp or "")
            fecha_log_str = ts[:10] if len(ts) >= 10 else ""
            hora_log_str = ts[11:16] if len(ts) >= 16 else ""

            # Comparación con objetos date / time
            if date_ini_obj and date_fin_obj and fecha_log_str:
                try:
                    d_log = datetime.strptime(fecha_log_str, "%Y-%m-%d").date()
                    if d_log < date_ini_obj or d_log > date_fin_obj:
                        continue
                except ValueError:
                    continue

            if time_ini_obj and time_fin_obj and hora_log_str:
                try:
                    t_log = datetime.strptime(hora_log_str, "%H:%M").time()
                    if t_log < time_ini_obj or t_log > time_fin_obj:
                        continue
                except ValueError:
                    continue

            mat = log.matricula or ""
            nom = log.nombre or config.NOMBRE_NO_REGISTRADO
            if str(nom).lower() == "desconocido":
                nom = config.NOMBRE_NO_REGISTRADO

            # Búsqueda flexible de nombre/matrícula independiente del orden y sin acentos (Samantha)
            if txt_query:
                texto_registro = f"{mat} {nom}"
                if not coincide_nombre(txt_query, texto_registro):
                    continue

            self._accesos_filtrados_actuales.append(log)

            estado_tag = "auth" if log.estado == "PERMITIDO" else "den"
            self.tree_accesos.insert(
                "", tk.END,
                values=(
                    log.id,
                    log.timestamp,
                    log.matricula or "---",
                    nom,
                    f"{log.distancia:.3f}",
                    ("✓ AUTORIZADO · MANUAL" if getattr(log, "tipo_usuario", "") == "contingencia_manual"
                     else "✓ AUTORIZADO") if log.estado == "PERMITIDO" else "✗ DENEGADO"
                ),
                tags=(estado_tag,)
            )

        self.tree_accesos.tag_configure("auth", foreground=self.COLOR_GREEN)
        self.tree_accesos.tag_configure("den", foreground=self.COLOR_RED)

        # Mensaje de retroalimentación explícita (Aleida: no dejar la interfaz en silencio)
        if hasattr(self, "lbl_aviso_filtro_accesos"):
            total_filtrados = len(self._accesos_filtrados_actuales)
            if total_filtrados == 0:
                self.lbl_aviso_filtro_accesos.config(
                    text="ℹ️ No se encontraron registros de accesos con los criterios ingresados.",
                    fg=self.COLOR_GOLD_ITSX
                )
            else:
                self.lbl_aviso_filtro_accesos.config(
                    text=f"✓ Se muestran {total_filtrados} registro(s) coincidentes.",
                    fg="#38BDF8"
                )

    def _limpiar_filtros_accesos(self):
        """Restablece los filtros de búsqueda de accesos a sus valores por defecto."""
        if hasattr(self, "cmb_filtro_estado"):
            self.cmb_filtro_estado.set("Todos")
        if hasattr(self, "ent_filtro_fecha_ini"):
            self.ent_filtro_fecha_ini.delete(0, tk.END)
        if hasattr(self, "ent_filtro_fecha_fin"):
            self.ent_filtro_fecha_fin.delete(0, tk.END)
        if hasattr(self, "ent_filtro_hora_ini"):
            self.ent_filtro_hora_ini.delete(0, tk.END)
        if hasattr(self, "ent_filtro_hora_fin"):
            self.ent_filtro_hora_fin.delete(0, tk.END)
        if hasattr(self, "ent_buscar_acceso"):
            self.ent_buscar_acceso.delete(0, tk.END)
        if hasattr(self, "lbl_aviso_filtro_accesos"):
            self.lbl_aviso_filtro_accesos.config(text="")
        self._filtrar_accesos()

    def _filtrar_estudiantes(self):
        """
        Filtra la tabla del padrón de alumnos por texto en tiempo real.
        Permite búsqueda tolerante por apellidos o nombres indiferente al orden (Samantha)
        y emite alertas cuando no se encuentre a la persona (Aleida).
        """
        if not self._root_alive() or not hasattr(self, "tree_estudiantes"):
            return
        self._limpiar_botones_acciones_padron()
        for row in self.tree_estudiantes.get_children():
            self.tree_estudiantes.delete(row)

        filtro_txt = getattr(self, "ent_buscar_estudiante", None)
        txt_query = filtro_txt.get().strip() if filtro_txt else ""

        if txt_query:
            txt_upper = txt_query.strip().upper()
            if any(c.isdigit() for c in txt_upper) or txt_upper.startswith("INV-") or txt_upper.startswith("DOC-"):
                valida_mat, msg_mat = validar_matricula_itsx(txt_upper)
                if not valida_mat and ("caracteres inválidos" in msg_mat or len(txt_upper) > 9):
                    if hasattr(self, "lbl_aviso_filtro_estudiantes"):
                        self.lbl_aviso_filtro_estudiantes.config(text=f"⚠️ {msg_mat}", fg=self.COLOR_RED)
                    return

        encontrados = 0
        for al in getattr(self, "_cache_raw_estudiantes", []):
            mat = al.matricula or ""
            nom = al.nombre or ""
            car = al.carrera or ""
            texto_registro = f"{mat} {nom} {car}"

            if txt_query and not coincide_nombre(txt_query, texto_registro):
                continue

            encontrados += 1
            es_invitado = mat.startswith("INV-") or "invitado" in car.lower()
            iid = self.tree_estudiantes.insert(
                "", tk.END,
                values=(al.id, al.matricula, al.nombre, al.carrera or "N/A", "1024 bytes (cifrado)", "")
            )
            if es_invitado:
                edit = tk.Button(self.tree_estudiantes, text="Editar", bg="#FACC15", fg="#111827",
                                 activebackground="#EAB308", relief=tk.FLAT, font=("Helvetica", 8, "bold"),
                                 command=lambda row=iid: self._accion_invitado_fila(row, editar=True))
                delete = tk.Button(self.tree_estudiantes, text="Eliminar", bg="#DC2626", fg="#ffffff",
                                   activebackground="#B91C1C", relief=tk.FLAT, font=("Helvetica", 8, "bold"),
                                   command=lambda row=iid: self._accion_invitado_fila(row, editar=False))
                self._padron_action_buttons[iid] = (edit, delete)
                self.root.after_idle(self._reposicionar_acciones_padron)

        if hasattr(self, "lbl_aviso_filtro_estudiantes"):
            if txt_query and encontrados == 0:
                self.lbl_aviso_filtro_estudiantes.config(
                    text=f"❌ No se encontró ningún estudiante con '{txt_query}'.",
                    fg=self.COLOR_RED
                )
            elif txt_query:
                self.lbl_aviso_filtro_estudiantes.config(
                    text=f"✓ {encontrados} estudiante(s) coincidente(s).",
                    fg="#38BDF8"
                )
            else:
                self.lbl_aviso_filtro_estudiantes.config(text="")

    def _limpiar_botones_acciones_padron(self):
        for buttons in getattr(self, "_padron_action_buttons", {}).values():
            for button in buttons:
                button.destroy()
        self._padron_action_buttons = {}

    def _reposicionar_acciones_padron(self):
        tree = getattr(self, "tree_estudiantes", None)
        if tree is None:
            return
        for iid, buttons in getattr(self, "_padron_action_buttons", {}).items():
            try:
                cell = tree.bbox(iid, "accion")
            except tk.TclError:
                cell = ()
            if not cell:
                for button in buttons:
                    button.place_forget()
                continue
            x, y, width, height = cell
            gap = 3
            button_width = max(1, (width - 3 * gap) // 2)
            button_height = max(1, height - 4)
            buttons[0].place(x=x + gap, y=y + 2, width=button_width, height=button_height)
            buttons[1].place(x=x + 2 * gap + button_width, y=y + 2, width=button_width, height=button_height)

    def _actualizar_scroll_padron(self, first, last):
        if hasattr(self, "scroll_estudiantes"):
            self.scroll_estudiantes.set(first, last)
        try:
            self.root.after_idle(self._reposicionar_acciones_padron)
        except tk.TclError:
            pass

    def _scroll_padron(self, *args):
        try:
            self.tree_estudiantes.yview(*args)
            self.root.after_idle(self._reposicionar_acciones_padron)
        except tk.TclError:
            pass

    def _accion_invitado_fila(self, iid, editar):
        if not self._root_alive() or not hasattr(self, "tree_estudiantes"):
            return
        try:
            if not self.tree_estudiantes.exists(iid):
                return
            values = self.tree_estudiantes.item(iid, "values")
            matricula = str(values[1]) if len(values) > 1 else ""
            estudiante = next((item for item in self.estudiantes if str(item.matricula) == matricula), None)
            if not estudiante or not (matricula.startswith("INV-") or "invitado" in (estudiante.carrera or "").lower()):
                return
            self.tree_estudiantes.selection_set(iid)
        except tk.TclError:
            return
        if editar:
            self._editar_alumno_seleccionado()
        else:
            self._eliminar_alumno_seleccionado()

    def _recargar_alumnos(self):
        self.estudiantes = self.db.get_all_active_estudiantes()
        self.matcher.set_known_students(self.estudiantes)
        self.lbl_db_badge.config(
            text=f"🟢 EN LÍNEA | MOTOR: {config.DB_ENGINE.upper()} | PADRÓN: {len(self.estudiantes)} ALUMNOS"
        )
        self._cargar_tablas_bitacora()

    def _editar_alumno_seleccionado(self):
        """Abre el diálogo de edición para el alumno seleccionado en el padrón."""
        if not self._root_alive():
            return
        seleccion = self.tree_estudiantes.selection()
        if not seleccion:
            self._mostrar_mensaje_seguro(messagebox.showinfo, "Aviso", "Por favor seleccione un estudiante del padrón.")
            return

        item = self.tree_estudiantes.item(seleccion[0])
        matricula = str(item["values"][1])

        # Buscar el objeto Estudiante completo
        estudiante = next((e for e in self.estudiantes if str(e.matricula) == matricula), None)
        if not estudiante:
            self._mostrar_mensaje_seguro(messagebox.showerror, "Error", "No se encontró el registro del estudiante.")
            return
        es_invitado = estudiante.matricula.startswith("INV-") or "invitado" in (estudiante.carrera or "").lower()
        if not es_invitado:
            self._mostrar_mensaje_seguro(messagebox.showwarning, "Edición restringida", "En esta sección solo se permite editar perfiles de invitados.")
            return

        # Mostrar diálogo de edición
        dlg = EditEstudianteDialog(self.root, estudiante, CARRERAS_ITSX, es_invitado=True)
        dlg.wait_window()

        if not self._root_alive():
            return
        if not dlg.confirmado:
            return

        # Solicitar credenciales de administrador para autorizar
        autorizado, admin_user, admin_pass = ConfirmAdminDialog.solicitar(
            parent=self.root,
            db=self.db,
            accion_titulo=f"Modificar datos de: {estudiante.nombre}",
            mensaje_detalles=f"Matrícula: {matricula}\nNombre nuevo: {dlg.nuevo_nombre}\nCarrera: {dlg.nueva_carrera}",
            default_user=self.current_user.username if self.current_user else "",
            allow_operator=True
        )
        if not self._root_alive():
            return
        if not autorizado:
            self._mostrar_mensaje_seguro(messagebox.showwarning, "Cancelado", "Operación cancelada. Se requiere revalidar la contraseña de su cuenta de operador o administrador.")
            return

        ok, msg = self.db.update_estudiante(
            matricula_actual=matricula,
            nuevo_nombre=dlg.nuevo_nombre,
            nueva_carrera=dlg.nueva_carrera,
            admin_username=admin_user,
            admin_password=admin_pass
        )
        if ok:
            self._mostrar_mensaje_seguro(messagebox.showinfo, "Actualizado", msg)
            self._recargar_alumnos()
        else:
            self._mostrar_mensaje_seguro(messagebox.showerror, "Error", msg)

    def _root_alive(self):
        try:
            return bool(self.root.winfo_exists())
        except tk.TclError:
            return False

    def _mostrar_mensaje_seguro(self, dialogo, titulo, mensaje):
        """Evita abrir un messagebox Tk cuando la ventana principal ya se cerró."""
        if not self._root_alive():
            return
        try:
            return dialogo(titulo, mensaje, parent=self.root)
        except tk.TclError:
            return

    def _eliminar_alumno_seleccionado(self):
        """Elimina el alumno seleccionado del padrón, requiriendo credenciales de administrador."""
        try:
            if not self.root.winfo_exists():
                return
        except tk.TclError:
            return
        seleccion = self.tree_estudiantes.selection()
        if not seleccion:
            self._mostrar_mensaje_seguro(messagebox.showinfo, "Aviso", "Por favor seleccione un estudiante del padrón.")
            return

        item = self.tree_estudiantes.item(seleccion[0])
        matricula = str(item["values"][1])
        nombre = str(item["values"][2])
        estudiante = next((e for e in self.estudiantes if str(e.matricula) == matricula), None)
        if not estudiante or not (estudiante.matricula.startswith("INV-") or "invitado" in (estudiante.carrera or "").lower()):
            self._mostrar_mensaje_seguro(messagebox.showwarning, "Eliminación restringida", "En esta sección solo se permite eliminar perfiles de invitados.")
            return

        try:
            confirmar = messagebox.askyesno(
                "Confirmar Baja",
                f"¿Desea dar de baja a {nombre} ({matricula}) del padrón institucional?\n\nConfirme la operación con su contraseña de operador o administrador.",
                parent=self.root
            )
        except tk.TclError:
            return
        if not confirmar:
            return

        # Exigir credenciales admin antes de eliminar
        autorizado, admin_user, admin_pass = ConfirmAdminDialog.solicitar(
            parent=self.root,
            db=self.db,
            accion_titulo=f"Eliminar alumno: {nombre}",
            mensaje_detalles=f"Matrícula: {matricula}\nEsta acción eliminará permanentemente el vector biométrico y el registro.",
            default_user=self.current_user.username if self.current_user else "",
            allow_operator=True
        )
        if not self._root_alive():
            return
        if not autorizado:
            self._mostrar_mensaje_seguro(messagebox.showwarning, "Cancelado", "Operación cancelada. Se requiere revalidar la contraseña de su cuenta de operador o administrador.")
            return

        ok, msg = self.db.delete_invitado(matricula, admin_username=admin_user, admin_password=admin_pass)
        if ok:
            self._mostrar_mensaje_seguro(messagebox.showinfo, "Baja Confirmada", f"El invitado {nombre} y su vector fueron eliminados del padrón.")
            self._recargar_alumnos()
        else:
            self._mostrar_mensaje_seguro(messagebox.showerror, "Error", msg or "No se pudo eliminar el invitado. Verifique las credenciales de su cuenta.")

    def _exportar_csv(self):
        filename = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("Archivos CSV", "*.csv")],
            initialfile=f"itsx_auditoria_accesos_{time.strftime('%Y%m%d_%H%M%S')}.csv"
        )
        if not filename:
            return

        try:
            from src.modules.admin import exportar_accesos_csv
            datos_a_exportar = getattr(self, "_accesos_filtrados_actuales", None)
            exportar_accesos_csv(filename, logs_data=datos_a_exportar)
            messagebox.showinfo("Exportación Completada", f"Auditoría exportada exitosamente a:\n{filename}")
        except Exception as e:
            messagebox.showerror("Error al Exportar", f"Ocurrió un error: {e}")

    def _exportar_excel(self):
        filename = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Libro de Excel (*.xlsx)", "*.xlsx")],
            initialfile=f"itsx_auditoria_accesos_{time.strftime('%Y%m%d_%H%M%S')}.xlsx"
        )
        if not filename:
            return

        try:
            from src.modules.admin import exportar_accesos_excel
            datos_a_exportar = getattr(self, "_accesos_filtrados_actuales", None)
            exportar_accesos_excel(filename, logs_data=datos_a_exportar)
            messagebox.showinfo(
                "Exportación Completada",
                f"Auditoría exportada exitosamente en formato Excel nativo (.xlsx) a:\n{filename}"
            )
        except Exception as e:
            messagebox.showerror("Error al Exportar Excel", f"Ocurrió un error: {e}")

    def _on_tab_changed(self, event):
        # Limpiar cachés de detección para no mostrar cajas/landmarks de otra pestaña
        self._cache_acceso = []
        self._cache_landmarks = []
        self._cache_n_rostros_reg = 0
        if self.notebook.index(self.notebook.select()) == 2:
            self._cargar_tablas_bitacora()

    def _on_close(self):
        self._app_running = False
        self.is_camera_running = False
        if self.cap is not None:
            self.cap.release()
        try:
            self.db.purgar_invitados_expirados()
            from datetime import date, timedelta
            cutoff = (date.today() - timedelta(days=config.LOG_KEEP_DAYS)).isoformat()
            for day in (d for d in self.db.obtener_fechas_accesos() if d <= cutoff):
                self._exportar_y_limpiar_dia(day, show_errors=False)
            # Mantenimiento preventivo al cerrar: purga y rotación automática (Guadalupe Velázquez)
            self.db.rotar_registros_antiguos()
        except Exception as e_rot:
            print(f"[!] Aviso al cerrar: error en mantenimiento de registros: {e_rot}")
        self.root.destroy()

    def _exportar_y_limpiar_dia(self, fecha, show_errors=True):
        """Genera, verifica y luego purga de forma segura el reporte diario."""
        try:
            path = generar_reporte_diario_excel(fecha=fecha)
            import openpyxl
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
            count = max(0, wb.active.max_row - 1)
            wb.close()
            deleted = self.db.eliminar_accesos_dia_exportado(fecha, count)
            return path, deleted
        except Exception as exc:
            if show_errors:
                messagebox.showerror("Error al exportar y limpiar", f"No se borró ningún acceso. {exc}")
            raise

    def _exportar_limpiar_manual(self):
        from datetime import date, timedelta
        candidates = [day for day in self.db.obtener_fechas_accesos()
                      if day <= (date.today() - timedelta(days=config.LOG_KEEP_DAYS)).isoformat()]
        try:
            total = 0
            files = []
            for day in candidates:
                path, deleted = self._exportar_y_limpiar_dia(day)
                total += deleted
                files.append(path)
            messagebox.showinfo("Exportar y limpiar", f"Proceso completado. Accesos eliminados: {total}\nReportes: {len(files)}")
        except Exception:
            return


def iniciar_gui():
    """
    Punto de entrada de la aplicación gráfica del ITSX.
    Garantiza que la pantalla de inicio de sesión aparezca sola en primer plano.
    La interfaz completa del sistema se inicializa y muestra únicamente tras validar credenciales.
    """
    db = Database()
    db.init_db()

    usuario_autenticado = {"user": None}

    # 1. Ventana de Inicio de Sesión
    login_win = tk.Tk()
    login_win.title("ITSX - Control de Acceso Biométrico | Inicio de Sesión")
    login_win.geometry("500x680")
    login_win.resizable(False, False)
    login_win.configure(bg="#0B1120")

    def on_login_success(usuario: Usuario):
        usuario_autenticado["user"] = usuario
        login_win.destroy()

    def on_login_cancel():
        login_win.destroy()

    # Si la base de datos está recién instalada y sin usuarios
    if not db.has_usuarios():
        dlg_admin = PrimerInicioAdminDialog(login_win, db)
        login_win.wait_window(dlg_admin)

    # Si aún no hay usuarios tras cancelar el asistente inicial, salir
    if not db.has_usuarios():
        login_win.destroy()
        return

    # Instanciar el diálogo de login anidado en login_win o usar su frame
    dlg = LoginDialog(
        parent=login_win,
        db=db,
        on_success=on_login_success,
        on_cancel=on_login_cancel
    )
    login_win.withdraw()  # Ocultamos el root vacío de login ya que LoginDialog (Toplevel) es el UI

    # Manejar cierre de la ventana
    def _al_cerrar_login():
        if login_win.winfo_exists():
            login_win.destroy()

    dlg.protocol("WM_DELETE_WINDOW", _al_cerrar_login)
    login_win.mainloop()

    # 2. Si el usuario se autenticó exitosamente, abrir la interfaz principal del sistema
    if usuario_autenticado["user"] is not None:
        root = tk.Tk()
        app = GuardApp(root, current_user=usuario_autenticado["user"])
        root.mainloop()


if __name__ == "__main__":
    iniciar_gui()

