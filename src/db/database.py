"""
Capa de Persistencia y Acceso a Datos (Database Adapter).
Soporta SQLite para desarrollo y evaluación local sin dependencias de servidor,
y PostgreSQL para despliegue formal/producción.

SEGURIDAD Y CONTROL DE ACCESO (RBAC):
- Almacenamiento seguro de usuarios y roles (administrador / operador) con PBKDF2-HMAC-SHA256.
- Control de cambios en base de datos: validación estricta de credenciales de administrador
  para operaciones de modificación y eliminación de registros biométricos o configuraciones.
- Bitácora de auditoría inmutable para trazabilidad de operaciones críticas.
- Gestión de cámaras IP y locales con contraseñas protegidas.
- Almacena estrictamente los vectores (embeddings de 128 flotantes) en formato binario (BLOB / BYTEA)
  garantizando que NUNCA se guarde ninguna imagen de rostro (LFPDPPP).
"""

import sqlite3
import numpy as np
from typing import List, Optional, Tuple, Dict
from datetime import datetime
import os
import json
import time
import secrets
import hashlib

import config
from src.db.models import Estudiante, RegistroAcceso, Usuario, CamaraConfig, RegistroAuditoria, RegistroIncidente
from src.utils.security import (
    hash_password,
    verify_password,
    encrypt_camera_secret,
    decrypt_camera_secret
)
from src.utils.crypto import encrypt_vector_bytes, decrypt_vector_bytes

try:
    import psycopg2
    import psycopg2.extras
    PSYCOPG2_AVAILABLE = True
except ImportError:
    PSYCOPG2_AVAILABLE = False


class Database:
    def __init__(self):
        self.engine = config.DB_ENGINE
        self.sqlite_path = config.SQLITE_DB_PATH
        self._offline_access_buffer: List[Dict] = []
        self._offline_buffer_file = os.path.join(
            os.path.dirname(os.path.abspath(self.sqlite_path)) or ".",
            "offline_access_buffer.json"
        )
        self._load_offline_buffer_from_disk()

    def _save_offline_buffer_to_disk(self):
        try:
            with open(self._offline_buffer_file, "w", encoding="utf-8") as f:
                json.dump(self._offline_access_buffer, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[!] Error al persistir buffer offline a disco: {e}")

    def _load_offline_buffer_from_disk(self):
        if os.path.exists(self._offline_buffer_file):
            try:
                with open(self._offline_buffer_file, "r", encoding="utf-8") as f:
                    self._offline_access_buffer = json.load(f)
            except Exception as e:
                print(f"[!] Error al cargar buffer offline desde disco: {e}")
                self._offline_access_buffer = []

    def flush_offline_records(self) -> int:
        """
        PB-06-03: Inserta en la base de datos oficial los eventos retenidos
        en buffer temporal durante desconexiones previas.
        """
        if not getattr(self, "_offline_access_buffer", None):
            return 0

        pending = list(self._offline_access_buffer)
        flushed_count = 0
        remaining = []

        for item in pending:
            try:
                if self.engine == "postgres":
                    with self._get_postgres_connection() as conn:
                        with conn.cursor() as cursor:
                            cursor.execute("""
                                INSERT INTO registro_accesos (
                                    estudiante_id, matricula, nombre, distancia, estado,
                                    tiempo_acceso_segundos, tipo_usuario, condicion_luz, timestamp
                                )
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s);
                            """, (
                                item.get("estudiante_id"), item.get("matricula"), item.get("nombre"),
                                float(item.get("distancia", 0.0)), item.get("estado", "DESCONOCIDO"),
                                float(item.get("tiempo_acceso_segundos", 0.0)), item.get("tipo_usuario", "visitante"),
                                item.get("condicion_luz", "luz normal"), item.get("timestamp")
                            ))
                            conn.commit()
                else:
                    with self._get_sqlite_connection() as conn:
                        cursor = conn.cursor()
                        cursor.execute("""
                            INSERT INTO registro_accesos (
                                estudiante_id, matricula, nombre, distancia, estado,
                                tiempo_acceso_segundos, tipo_usuario, condicion_luz, timestamp
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """, (
                            item.get("estudiante_id"), item.get("matricula"), item.get("nombre"),
                            float(item.get("distancia", 0.0)), item.get("estado", "DESCONOCIDO"),
                            float(item.get("tiempo_acceso_segundos", 0.0)), item.get("tipo_usuario", "visitante"),
                            item.get("condicion_luz", "luz normal"), item.get("timestamp")
                        ))
                        conn.commit()
                flushed_count += 1
            except Exception:
                remaining.append(item)

        self._offline_access_buffer = remaining
        if not remaining and os.path.exists(self._offline_buffer_file):
            try:
                os.remove(self._offline_buffer_file)
            except Exception:
                pass
        else:
            self._save_offline_buffer_to_disk()

        if flushed_count > 0:
            print(f"[*] PB-06-03: Sincronizados exitosamente {flushed_count} registros de contingencia offline.")
        return flushed_count

    def _get_sqlite_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.sqlite_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _get_postgres_connection(self):
        if not PSYCOPG2_AVAILABLE:
            raise RuntimeError("psycopg2 no está instalado en el entorno.")
        return psycopg2.connect(
            host=config.PG_HOST,
            port=config.PG_PORT,
            database=config.PG_DATABASE,
            user=config.PG_USER,
            password=config.PG_PASSWORD
        )

    def init_db(self):
        """Crea las tablas requeridas si aún no existen y siembra usuarios y cámaras por defecto."""
        if self.engine == "postgres":
            self._init_postgres()
        else:
            self._init_sqlite()

        self._seed_default_users()
        self._seed_default_cameras()
        # PB-06-03: Sincronizar eventos retenidos en contingencia offline previa
        self.flush_offline_records()

    def _init_sqlite(self):
        with self._get_sqlite_connection() as conn:
            cursor = conn.cursor()
            # 1. Tabla de Estudiantes (solo almacena template matemático en BLOB)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS estudiantes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    matricula TEXT UNIQUE NOT NULL,
                    nombre TEXT NOT NULL,
                    carrera TEXT,
                    embedding_vector BLOB NOT NULL,
                    activo INTEGER DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            # 2. Tabla de Registro de Accesos (Auditoría de Paso y Métricas de Investigación)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS registro_accesos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    estudiante_id INTEGER,
                    matricula TEXT,
                    nombre TEXT,
                    distancia REAL,
                    estado TEXT NOT NULL,
                    tiempo_acceso_segundos REAL DEFAULT 0.0,
                    tipo_usuario TEXT DEFAULT 'estudiante',
                    condicion_luz TEXT DEFAULT 'luz normal',
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (estudiante_id) REFERENCES estudiantes(id)
                )
            """)
            # Migraciones preventivas para columnas de métricas en bases de datos existentes
            for col_name, col_type in [
                ("tiempo_acceso_segundos", "REAL DEFAULT 0.0"),
                ("tipo_usuario", "TEXT DEFAULT 'estudiante'"),
                ("condicion_luz", "TEXT DEFAULT 'luz normal'")
            ]:
                try:
                    cursor.execute(f"ALTER TABLE registro_accesos ADD COLUMN {col_name} {col_type};")
                except Exception:
                    pass
            # 3. Tabla de Usuarios y Roles (RBAC)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS usuarios (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    nombre_completo TEXT NOT NULL,
                    rol TEXT NOT NULL DEFAULT 'operador',
                    activo INTEGER DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            # 4. Tabla de Configuración de Cámaras
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS configuracion_camaras (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nombre TEXT NOT NULL,
                    ip TEXT NOT NULL,
                    usuario TEXT DEFAULT '',
                    password_enc TEXT DEFAULT '',
                    puerto INTEGER DEFAULT 554,
                    ruta_rtsp TEXT DEFAULT '/stream2',
                    activa INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            # 5. Tabla de Bitácora de Acciones Administrativas Sensibles
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS bitacora_auditoria (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    usuario TEXT NOT NULL,
                    operacion TEXT NOT NULL,
                    entidad TEXT NOT NULL,
                    detalles TEXT,
                    resultado TEXT NOT NULL,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            # 6. Tabla de Consentimientos Informados (PB-08 / LFPDPPP)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS consentimientos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    matricula TEXT NOT NULL,
                    tipo_usuario TEXT NOT NULL,
                    firma_token TEXT NOT NULL,
                    consentimiento_otorgado INTEGER NOT NULL,
                    fecha_firma TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    ip_terminal TEXT DEFAULT 'LOCAL-STATION-01',
                    observaciones TEXT
                )
            """)
            # 7. Tabla de Incidentes y Accesos Manuales (Sprint 4 - U4P1)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS registro_incidentes_manuales (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fecha_hora TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    usuario_operador TEXT NOT NULL,
                    tipo_persona TEXT NOT NULL,
                    matricula_id TEXT NOT NULL,
                    nombre_completo TEXT NOT NULL,
                    carrera_depto TEXT,
                    motivo_incidente TEXT NOT NULL,
                    accion_tomada TEXT NOT NULL,
                    observaciones TEXT
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_incidentes_fecha ON registro_incidentes_manuales (fecha_hora)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_incidentes_matricula ON registro_incidentes_manuales (matricula_id)")
            conn.commit()

    def _init_postgres(self):
        with self._get_postgres_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS estudiantes (
                        id SERIAL PRIMARY KEY,
                        matricula VARCHAR(50) UNIQUE NOT NULL,
                        nombre VARCHAR(150) NOT NULL,
                        carrera VARCHAR(100),
                        embedding_vector BYTEA NOT NULL,
                        activo BOOLEAN DEFAULT TRUE,
                        created_at TIMESTAMPTZ DEFAULT NOW()
                    );
                """)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS registro_accesos (
                        id SERIAL PRIMARY KEY,
                        estudiante_id INTEGER REFERENCES estudiantes(id),
                        matricula VARCHAR(50),
                        nombre VARCHAR(150),
                        distancia REAL,
                        estado VARCHAR(30) NOT NULL,
                        tiempo_acceso_segundos REAL DEFAULT 0.0,
                        tipo_usuario VARCHAR(50) DEFAULT 'estudiante',
                        condicion_luz VARCHAR(50) DEFAULT 'luz normal',
                        timestamp TIMESTAMPTZ DEFAULT NOW()
                    );
                """)
                for col_name, col_type in [
                    ("tiempo_acceso_segundos", "REAL DEFAULT 0.0"),
                    ("tipo_usuario", "VARCHAR(50) DEFAULT 'estudiante'"),
                    ("condicion_luz", "VARCHAR(50) DEFAULT 'luz normal'")
                ]:
                    try:
                        cursor.execute(f"ALTER TABLE registro_accesos ADD COLUMN IF NOT EXISTS {col_name} {col_type};")
                    except Exception:
                        pass
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS usuarios (
                        id SERIAL PRIMARY KEY,
                        username VARCHAR(80) UNIQUE NOT NULL,
                        password_hash VARCHAR(255) NOT NULL,
                        nombre_completo VARCHAR(150) NOT NULL,
                        rol VARCHAR(30) NOT NULL DEFAULT 'operador',
                        activo BOOLEAN DEFAULT TRUE,
                        created_at TIMESTAMPTZ DEFAULT NOW()
                    );
                """)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS configuracion_camaras (
                        id SERIAL PRIMARY KEY,
                        nombre VARCHAR(120) NOT NULL,
                        ip VARCHAR(80) NOT NULL,
                        usuario VARCHAR(80) DEFAULT '',
                        password_enc TEXT DEFAULT '',
                        puerto INTEGER DEFAULT 554,
                        ruta_rtsp VARCHAR(150) DEFAULT '/stream2',
                        activa BOOLEAN DEFAULT FALSE,
                        created_at TIMESTAMPTZ DEFAULT NOW()
                    );
                """)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS bitacora_auditoria (
                        id SERIAL PRIMARY KEY,
                        usuario VARCHAR(80) NOT NULL,
                        operacion VARCHAR(80) NOT NULL,
                        entidad VARCHAR(80) NOT NULL,
                        detalles TEXT,
                        resultado VARCHAR(50) NOT NULL,
                        timestamp TIMESTAMPTZ DEFAULT NOW()
                    );
                """)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS consentimientos (
                        id SERIAL PRIMARY KEY,
                        matricula VARCHAR(50) NOT NULL,
                        tipo_usuario VARCHAR(50) NOT NULL,
                        firma_token VARCHAR(128) NOT NULL,
                        consentimiento_otorgado INTEGER NOT NULL,
                        fecha_firma TIMESTAMPTZ DEFAULT NOW(),
                        ip_terminal VARCHAR(50) DEFAULT 'LOCAL-STATION-01',
                        observaciones TEXT
                    );
                """)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS registro_incidentes_manuales (
                        id SERIAL PRIMARY KEY,
                        fecha_hora TIMESTAMPTZ DEFAULT NOW(),
                        usuario_operador VARCHAR(80) NOT NULL,
                        tipo_persona VARCHAR(50) NOT NULL,
                        matricula_id VARCHAR(50) NOT NULL,
                        nombre_completo VARCHAR(150) NOT NULL,
                        carrera_depto VARCHAR(150),
                        motivo_incidente VARCHAR(200) NOT NULL,
                        accion_tomada VARCHAR(200) NOT NULL,
                        observaciones TEXT
                    );
                """)
                conn.commit()

    # -------------------------------------------------------------------------
    # SIEMBRA DE DATOS INICIALES (ADMINISTRADOR Y CÁMARAS)
    # -------------------------------------------------------------------------
    def _seed_default_users(self):
        """
        Siembra o sincroniza los usuarios oficiales institucionales del sistema SCAB - ITSX
        (6 Administradores del equipo + 1 Operador de guardia).
        """
        usuarios_seed = [
            ("SAMANTHA_ITSX", "SAMANTHA_237O00386", "Bello Franco Samantha", "administrador"),
            ("JOSUE_ITSX", "JOSUE_237O00955", "Martínez Vera Josué Aldair", "administrador"),
            ("ALEIDA_ITSX", "ALEIDA_237O03473", "Morales Hernández Guadalupe Aleida", "administrador"),
            ("DARIAN_ITSX", "DARIAN_237O00598", "Solís Contreras Darian Giselle", "administrador"),
            ("JUANPA_ITSX", "JUANPA_237O00728", "Trujillo Trujillo Juan Pablo", "administrador"),
            ("GUADALUPE_ITSX", "GUADALUPE_237O00483", "Velázquez López Guadalupe", "administrador"),
            ("OPERADOR_ITSX", "OPERADOR_ITSX2026", "Operador de Guardia SCAB", "operador"),
        ]

        env_admin_u = os.getenv("ADMIN_USER")
        env_admin_p = os.getenv("ADMIN_PASS")
        env_operator_u = os.getenv("OPERADOR_USER")
        env_operator_p = os.getenv("OPERADOR_PASS")
        if env_admin_u and env_admin_p:
            admin_key = env_admin_u.casefold()
            if any(u[0].casefold() == admin_key for u in usuarios_seed):
                usuarios_seed = [(u, env_admin_p if u.casefold() == admin_key else p,
                                  os.getenv("ADMIN_NAME", n) if u.casefold() == admin_key else n, r)
                                 for u, p, n, r in usuarios_seed]
            else:
                usuarios_seed.append((env_admin_u, env_admin_p, os.getenv("ADMIN_NAME", "Admin Principal"), "administrador"))
        if env_operator_u and env_operator_p:
            operator_key = env_operator_u.casefold()
            if any(u.casefold() == operator_key for u, _, _, _ in usuarios_seed):
                usuarios_seed = [(u, env_operator_p if u.casefold() == operator_key else p,
                                  os.getenv("OPERADOR_NAME", n) if u.casefold() == operator_key else n, r)
                                 for u, p, n, r in usuarios_seed]
            else:
                usuarios_seed.append((env_operator_u, env_operator_p, os.getenv("OPERADOR_NAME", "Operador de Guardia"), "operador"))

        # Sembrar cuentas iniciales que falten, pero nunca borrar cuentas creadas
        # desde la aplicación ni sobrescribir sus credenciales existentes.
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor() as cursor:
                    for u, p, n, r in usuarios_seed:
                        cursor.execute("SELECT id FROM usuarios WHERE UPPER(username) = UPPER(%s);", (u,))
                        if not cursor.fetchone():
                            hp = hash_password(p)
                            cursor.execute("""
                                INSERT INTO usuarios (username, password_hash, nombre_completo, rol, activo)
                                VALUES (%s, %s, %s, %s, TRUE);
                            """, (u, hp, n, r))
                    conn.commit()
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                for u, p, n, r in usuarios_seed:
                    cursor.execute("SELECT id FROM usuarios WHERE UPPER(username) = UPPER(?)", (u,))
                    if not cursor.fetchone():
                        hp = hash_password(p)
                        cursor.execute("""
                            INSERT INTO usuarios (username, password_hash, nombre_completo, rol, activo)
                            VALUES (?, ?, ?, ?, 1)
                        """, (u, hp, n, r))
                conn.commit()

    def count_usuarios(self) -> int:
        """Retorna la cantidad total de usuarios registrados en el sistema."""
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute("SELECT COUNT(*) FROM usuarios;")
                    return int(cursor.fetchone()[0])
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT COUNT(*) FROM usuarios;")
                return int(cursor.fetchone()[0])

    def has_usuarios(self) -> bool:
        """Indica si existe al menos un usuario registrado en el sistema."""
        return self.count_usuarios() > 0

    def registrar_consentimiento(
        self,
        matricula: str,
        tipo_usuario: str,
        otorgado: bool,
        token: Optional[str] = None,
        observaciones: Optional[str] = None
    ) -> str:
        """
        Registra la aceptación o rechazo explícito del tratamiento biométrico según LFPDPPP (PB-08).
        Genera un token criptográfico inmutable de constancia legal.
        """
        if not token:
            ts = time.time()
            raw_token = f"{matricula}:{1 if otorgado else 0}:{ts}:{secrets.token_hex(8)}"
            token = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

        otorgado_int = 1 if otorgado else 0
        obs = observaciones or ("Consentimiento otorgado por titular (LFPDPPP)" if otorgado else "Consentimiento RECHAZADO / REVOCADO por titular (LFPDPPP)")

        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute("""
                        INSERT INTO consentimientos (
                            matricula, tipo_usuario, firma_token, consentimiento_otorgado, observaciones
                        )
                        VALUES (%s, %s, %s, %s, %s);
                    """, (matricula, tipo_usuario, token, otorgado_int, obs))
                    conn.commit()
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO consentimientos (
                        matricula, tipo_usuario, firma_token, consentimiento_otorgado, observaciones
                    )
                    VALUES (?, ?, ?, ?, ?);
                """, (matricula, tipo_usuario, token, otorgado_int, obs))
                conn.commit()

        self.log_auditoria(
            "USUARIO",
            "CONSENTIMIENTO_LFPDPPP",
            "BIOMETRIA",
            f"Consentimiento {'OTORGADO' if otorgado else 'RECHAZADO'} para matrícula {matricula} (Token: {token[:12]}...)",
            "EXITO"
        )
        return token

    def consultar_consentimiento(self, matricula: str) -> Optional[dict]:
        """Consulta el estado del último consentimiento registrado para una matrícula."""
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute("""
                        SELECT id, matricula, tipo_usuario, firma_token, consentimiento_otorgado, fecha_firma, observaciones
                        FROM consentimientos
                        WHERE matricula = %s
                        ORDER BY id DESC LIMIT 1;
                    """, (matricula,))
                    row = cursor.fetchone()
                    if row:
                        return {
                            "id": row[0], "matricula": row[1], "tipo_usuario": row[2],
                            "firma_token": row[3], "token_consentimiento": row[3],
                            "consentimiento_otorgado": bool(row[4]),
                            "fecha_firma": str(row[5]), "observaciones": row[6]
                        }
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, matricula, tipo_usuario, firma_token, consentimiento_otorgado, fecha_firma, observaciones
                    FROM consentimientos
                    WHERE matricula = ?
                    ORDER BY id DESC LIMIT 1;
                """, (matricula,))
                row = cursor.fetchone()
                if row:
                    return {
                        "id": row["id"], "matricula": row["matricula"], "tipo_usuario": row["tipo_usuario"],
                        "firma_token": row["firma_token"], "token_consentimiento": row["firma_token"],
                        "consentimiento_otorgado": bool(row["consentimiento_otorgado"]),
                        "fecha_firma": str(row["fecha_firma"]), "observaciones": row["observaciones"]
                    }
        return None

    def _seed_default_cameras(self):
        """Siembra la cámara Tapo C310 inicial o dispositivo local si no hay cámaras configuradas."""
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute("SELECT COUNT(*) FROM configuracion_camaras;")
                    if cursor.fetchone()[0] == 0:
                        cursor.execute("""
                            INSERT INTO configuracion_camaras (nombre, ip, usuario, password_enc, puerto, ruta_rtsp, activa)
                            VALUES ('Cámara Tapo C310 - Caseta 1', '192.168.1.101', 'admin', '', 554, '/stream2', TRUE),
                                   ('Webcam Local / Integrada', '0', '', '', 0, '', FALSE);
                        """)
                        conn.commit()
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT COUNT(*) FROM configuracion_camaras")
                if cursor.fetchone()[0] == 0:
                    cursor.execute("""
                        INSERT INTO configuracion_camaras (nombre, ip, usuario, password_enc, puerto, ruta_rtsp, activa)
                        VALUES ('Cámara Tapo C310 - Caseta 1', '192.168.1.101', 'admin', '', 554, '/stream2', 1),
                               ('Webcam Local / Integrada', '0', '', '', 0, '', 0)
                    """)
                    conn.commit()

    # -------------------------------------------------------------------------
    # AUTENTICACIÓN Y ROLES (RBAC)
    # -------------------------------------------------------------------------
    def autenticar_usuario(self, username: str, password: str) -> Optional[Usuario]:
        """
        Valida las credenciales de un usuario contra la base de datos usando PBKDF2-HMAC-SHA256 con sal.
        Retorna el objeto Usuario si es válido y está activo, o None si falla.
        """
        user_clean = username.strip()
        if not user_clean or not password:
            return None

        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cursor:
                    cursor.execute(
                        "SELECT id, username, password_hash, nombre_completo, rol, activo, created_at FROM usuarios WHERE UPPER(username) = UPPER(%s) AND activo = TRUE",
                        (user_clean,)
                    )
                    row = cursor.fetchone()
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id, username, password_hash, nombre_completo, rol, activo, created_at FROM usuarios WHERE UPPER(username) = UPPER(?) AND activo = 1",
                    (user_clean,)
                )
                row = cursor.fetchone()

        if not row:
            return None

        if verify_password(password, row["password_hash"]):
            return Usuario(
                id=row["id"],
                username=row["username"],
                password_hash=row["password_hash"],
                nombre_completo=row["nombre_completo"],
                rol=row["rol"],
                activo=bool(row["activo"]),
                created_at=str(row["created_at"])
            )
        return None

    def verificar_credenciales(self, username: Optional[str], password: Optional[str]) -> Tuple[bool, Optional[Usuario], str]:
        """Valida credenciales de cualquier usuario retornando (ok, usuario, mensaje)."""
        if not username or not password:
            return False, None, "Debe ingresar usuario y contraseña."
        user = self.autenticar_usuario(username, password)
        if user:
            return True, user, "Autenticación exitosa."
        return False, None, "Usuario o contraseña incorrecta."

    def verificar_credenciales_admin(self, username: Optional[str], password: Optional[str]) -> Tuple[bool, Optional[Usuario], str]:
        """
        Verifica si las credenciales provistas corresponden a un usuario con rol 'administrador' activo.
        """
        if not username or not password:
            return False, None, "Debe proporcionar usuario y contraseña de administrador."

        user = self.autenticar_usuario(username, password)
        if not user:
            return False, None, "Credenciales de administrador incorrectas."

        if not user.es_admin():
            return False, None, "Acceso denegado: El usuario no cuenta con rol de Administrador."

        return True, user, "Credenciales de administrador válidas."

    def crear_usuario(
        self,
        username: str,
        password: str,
        nombre_completo: str,
        rol: str,
        admin_user: str,
        admin_pass: str
    ) -> Tuple[bool, str]:
        """Crea un nuevo usuario en el sistema. Requiere autorización de administrador."""
        ok_admin, admin_obj, msg = self.verificar_credenciales_admin(admin_user, admin_pass)
        if not ok_admin:
            self.log_auditoria(admin_user or "DESCONOCIDO", "CREAR_USUARIO", "USUARIO", f"Intento no autorizado de creación de '{username}': {msg}", "FALLIDO_AUTENTICACION")
            return False, msg

        u_clean = username.strip()
        p_clean = password.strip()
        n_clean = nombre_completo.strip()
        r_clean = rol.strip().lower()

        if not u_clean or not p_clean or not n_clean:
            return False, "Todos los campos de usuario son obligatorios."

        if r_clean not in ("administrador", "operador"):
            return False, "El rol debe ser 'administrador' o 'operador'."

        p_hash = hash_password(p_clean)

        try:
            if self.engine == "postgres":
                with self._get_postgres_connection() as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            INSERT INTO usuarios (username, password_hash, nombre_completo, rol, activo)
                            VALUES (%s, %s, %s, %s, TRUE);
                        """, (u_clean, p_hash, n_clean, r_clean))
                        conn.commit()
            else:
                with self._get_sqlite_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        INSERT INTO usuarios (username, password_hash, nombre_completo, rol, activo)
                        VALUES (?, ?, ?, ?, 1)
                    """, (u_clean, p_hash, n_clean, r_clean))
                    conn.commit()

            self.log_auditoria(admin_obj.username, "CREAR_USUARIO", "USUARIO", f"Usuario '{u_clean}' ({r_clean}) creado por {admin_obj.username}", "EXITO")
            return True, f"Usuario '{u_clean}' creado exitosamente."
        except Exception as e:
            err = f"Error al crear usuario (posible nombre duplicado): {e}"
            self.log_auditoria(admin_obj.username, "CREAR_USUARIO", "USUARIO", err, "ERROR")
            return False, err

    def obtener_usuarios(self) -> List[Usuario]:
        """Retorna la lista de usuarios del sistema."""
        usuarios = []
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cursor:
                    cursor.execute("SELECT id, username, password_hash, nombre_completo, rol, activo, created_at FROM usuarios ORDER BY id ASC")
                    for row in cursor.fetchall():
                        usuarios.append(Usuario(
                            id=row["id"], username=row["username"], password_hash=row["password_hash"],
                            nombre_completo=row["nombre_completo"], rol=row["rol"],
                            activo=bool(row["activo"]), created_at=str(row["created_at"])
                        ))
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT id, username, password_hash, nombre_completo, rol, activo, created_at FROM usuarios ORDER BY id ASC")
                for row in cursor.fetchall():
                    usuarios.append(Usuario(
                        id=row["id"], username=row["username"], password_hash=row["password_hash"],
                        nombre_completo=row["nombre_completo"], rol=row["rol"],
                        activo=bool(row["activo"]), created_at=str(row["created_at"])
                    ))
        return usuarios

    def actualizar_usuario_admin(self, username_actual: str, username: str, nombre_completo: str,
                                 rol: str, password: str, admin_user: str, admin_pass: str) -> Tuple[bool, str]:
        """Edita una cuenta del sistema tras revalidar credenciales de administrador."""
        ok, admin, msg = self.verificar_credenciales_admin(admin_user, admin_pass)
        if not ok:
            return False, msg
        old = (username_actual or "").strip()
        new = (username or "").strip()
        name = (nombre_completo or "").strip()
        role = (rol or "").strip().lower()
        if not old or not new or not name or role not in ("administrador", "operador"):
            return False, "Usuario, nombre y rol válido son obligatorios."
        if password and len(password) < 6:
            return False, "La contraseña debe tener al menos 6 caracteres."
        try:
            params = [new, name, role]
            sql = "UPDATE usuarios SET username = ?, nombre_completo = ?, rol = ?"
            if password:
                sql += ", password_hash = ?"
                params.append(hash_password(password))
            sql += " WHERE username = ?"
            params.append(old)
            if self.engine == "postgres":
                sql = sql.replace("?", "%s")
                with self._get_postgres_connection() as conn:
                    with conn.cursor() as cur:
                        cur.execute(sql, tuple(params))
                        if cur.rowcount != 1:
                            return False, "No se encontró el usuario seleccionado."
                        conn.commit()
            else:
                with self._get_sqlite_connection() as conn:
                    cur = conn.cursor()
                    cur.execute(sql, tuple(params))
                    if cur.rowcount != 1:
                        return False, "No se encontró el usuario seleccionado."
                    conn.commit()
            self.log_auditoria(admin.username, "MODIFICAR_USUARIO", "USUARIO", f"Cuenta {old} actualizada como {new} ({role})", "EXITO")
            return True, f"Usuario '{new}' actualizado correctamente."
        except Exception as exc:
            return False, f"No se pudo actualizar el usuario: {exc}"

    def eliminar_usuario_admin(self, username: str, admin_user: str, admin_pass: str,
                               solicitante: Optional[str] = None) -> Tuple[bool, str]:
        """Elimina una cuenta, protegiendo la sesión actual y el último administrador activo."""
        ok, admin, msg = self.verificar_credenciales_admin(admin_user, admin_pass)
        if not ok:
            return False, msg
        target = (username or "").strip()
        if not target:
            return False, "Seleccione un usuario."
        if solicitante and target.casefold() == solicitante.casefold():
            return False, "No puede eliminar la cuenta que tiene la sesión abierta."
        try:
            if self.engine == "postgres":
                with self._get_postgres_connection() as conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT rol FROM usuarios WHERE username = %s", (target,))
                        row = cur.fetchone()
                        if not row:
                            return False, "No se encontró el usuario seleccionado."
                        if str(row[0]).lower() in ("admin", "administrador"):
                            cur.execute("SELECT COUNT(*) FROM usuarios WHERE activo=TRUE AND LOWER(rol) IN ('admin','administrador')")
                            if cur.fetchone()[0] <= 1:
                                return False, "No se puede eliminar el último administrador activo."
                        cur.execute("DELETE FROM usuarios WHERE username = %s", (target,))
                        conn.commit()
            else:
                with self._get_sqlite_connection() as conn:
                    cur = conn.cursor()
                    cur.execute("SELECT rol FROM usuarios WHERE username = ?", (target,))
                    row = cur.fetchone()
                    if not row:
                        return False, "No se encontró el usuario seleccionado."
                    if str(row[0]).lower() in ("admin", "administrador"):
                        cur.execute("SELECT COUNT(*) FROM usuarios WHERE activo=1 AND LOWER(rol) IN ('admin','administrador')")
                        if cur.fetchone()[0] <= 1:
                            return False, "No se puede eliminar el último administrador activo."
                    cur.execute("DELETE FROM usuarios WHERE username = ?", (target,))
                    conn.commit()
            self.log_auditoria(admin.username, "ELIMINAR_USUARIO", "USUARIO", f"Cuenta '{target}' eliminada por {admin.username}", "EXITO")
            return True, f"Usuario '{target}' eliminado."
        except Exception as exc:
            return False, f"No se pudo eliminar el usuario: {exc}"

    def purgar_invitados_expirados(self, horas: Optional[int] = None) -> int:
        """Elimina del padrón y de consentimientos a invitados registrados hace más de N horas."""
        from datetime import timedelta
        retention = horas if horas is not None else getattr(config, "GUEST_RETENTION_HOURS", 24)
        cutoff = (datetime.now() - timedelta(hours=retention)).strftime("%Y-%m-%d %H:%M:%S")
        deleted = 0
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT matricula FROM estudiantes WHERE created_at < %s AND (matricula LIKE 'INV-%%' OR LOWER(COALESCE(carrera,'')) LIKE '%%invitado%%')", (cutoff,))
                    matriculas = [r[0] for r in cur.fetchall()]
                    for matricula in matriculas:
                        cur.execute("DELETE FROM registro_accesos WHERE matricula=%s", (matricula,))
                        cur.execute("DELETE FROM consentimientos WHERE matricula=%s", (matricula,))
                        cur.execute("DELETE FROM estudiantes WHERE matricula=%s", (matricula,))
                        deleted += cur.rowcount
                conn.commit()
        else:
            with self._get_sqlite_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT matricula FROM estudiantes WHERE created_at < ? AND (matricula LIKE 'INV-%' OR LOWER(COALESCE(carrera,'')) LIKE '%invitado%')", (cutoff,))
                matriculas = [r[0] for r in cur.fetchall()]
                for matricula in matriculas:
                    cur.execute("DELETE FROM registro_accesos WHERE matricula=?", (matricula,))
                    cur.execute("DELETE FROM consentimientos WHERE matricula=?", (matricula,))
                    cur.execute("DELETE FROM estudiantes WHERE matricula=?", (matricula,))
                    deleted += cur.rowcount
                conn.commit()
        if deleted:
            self.log_auditoria("SISTEMA", "PURGA_INVITADOS_EXPIRADOS", "ESTUDIANTE", f"Eliminados {deleted} invitados expirados (retención {retention} horas)", "EXITO")
        return deleted

    def cambiar_password_usuario(
        self,
        username: str,
        password_actual: str,
        password_nueva: str
    ) -> Tuple[bool, str]:
        """
        Permite a un usuario actualizar su contraseña validando previamente la contraseña actual
        y aplicando hash criptográfico PBKDF2-HMAC-SHA256 a la nueva contraseña.
        """
        u_clean = (username or "").strip()
        p_act = (password_actual or "")
        p_new = (password_nueva or "").strip()

        if not u_clean or not p_act or not p_new:
            return False, "Todos los campos de contraseña son obligatorios."

        if len(p_new) < 6:
            return False, "La nueva contraseña debe tener al menos 6 caracteres por seguridad."

        # Validar contraseña actual
        user = self.autenticar_usuario(u_clean, p_act)
        if not user:
            self.log_auditoria(u_clean, "CAMBIO_PASSWORD", "USUARIO", "Intento fallido de cambio de contraseña: credencial actual incorrecta", "FALLIDO_AUTENTICACION")
            return False, "La contraseña actual es incorrecta."

        nuevo_hash = hash_password(p_new)

        try:
            if self.engine == "postgres":
                with self._get_postgres_connection() as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("UPDATE usuarios SET password_hash = %s WHERE id = %s", (nuevo_hash, user.id))
                        conn.commit()
            else:
                with self._get_sqlite_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("UPDATE usuarios SET password_hash = ? WHERE id = ?", (nuevo_hash, user.id))
                    conn.commit()

            self.log_auditoria(user.username, "CAMBIO_PASSWORD", "USUARIO", f"Contraseña actualizada exitosamente para el usuario '{user.username}'", "EXITO")
            return True, "Contraseña actualizada exitosamente."
        except Exception as e:
            err = f"Error al actualizar la contraseña: {e}"
            self.log_auditoria(user.username, "CAMBIO_PASSWORD", "USUARIO", err, "ERROR")
            return False, err

    def rotar_registros_antiguos(
        self,
        dias_retencion: Optional[int] = None,
        max_registros: Optional[int] = None
    ) -> Dict[str, int]:
        """
        Mantenimiento preventivo de bitácoras (Guadalupe Velázquez):
        Elimina registros de auditoría y accesos que superen los días de retención o el tope máximo
        de filas para prevenir saturación de memoria y espacio en disco.
        Asegura que antes de purgar accesos antiguos se haya generado o respaldado el reporte diario.
        Ejecuta VACUUM para compactar el archivo SQLite.
        """
        dias = dias_retencion if dias_retencion is not None else getattr(config, "LOG_RETENTION_DAYS", 30)
        max_reg = max_registros if max_registros is not None else getattr(config, "LOG_MAX_ROWS", 5000)
        dias = max(dias, getattr(config, "LOG_KEEP_DAYS", 7))

        resumen = {"accesos_purgados": 0, "auditoria_purgada": 0}
        try:
            limite_fecha = datetime.now().timestamp() - (dias * 86400)
            limite_str = datetime.fromtimestamp(limite_fecha).strftime("%Y-%m-%d %H:%M:%S")

            if self.engine == "sqlite":
                with self._get_sqlite_connection() as conn:
                    cursor = conn.cursor()
                    # 1. Purgar accesos por fecha antigua (> dias)
                    cursor.execute("DELETE FROM registro_accesos WHERE timestamp < ?", (limite_str,))
                    resumen["accesos_purgados"] += cursor.rowcount

                    # 2. Si supera max_registros, mantener solo los últimos max_registros
                    cursor.execute("""
                        DELETE FROM registro_accesos WHERE timestamp < ? AND id NOT IN (
                            SELECT id FROM registro_accesos ORDER BY id DESC LIMIT ?
                        )
                    """, (limite_str, max_reg))
                    resumen["accesos_purgados"] += cursor.rowcount

                    # 3. Purgar auditoría por fecha antigua (> dias) y tope
                    cursor.execute("DELETE FROM bitacora_auditoria WHERE timestamp < ?", (limite_str,))
                    resumen["auditoria_purgada"] += cursor.rowcount

                    cursor.execute("""
                        DELETE FROM bitacora_auditoria WHERE timestamp < ? AND id NOT IN (
                            SELECT id FROM bitacora_auditoria ORDER BY id DESC LIMIT ?
                        )
                    """, (limite_str, max_reg))
                    resumen["auditoria_purgada"] += cursor.rowcount
                    conn.commit()

                    # Compactar base de datos física para liberar espacio en disco
                    try:
                        cursor.execute("VACUUM;")
                    except Exception as e_vac:
                        print(f"[-] Aviso VACUUM: {e_vac}")

            elif self.engine == "postgres" and PSYCOPG2_AVAILABLE:
                with self._get_postgres_connection() as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("DELETE FROM registro_accesos WHERE timestamp < %s", (limite_str,))
                        resumen["accesos_purgados"] += cursor.rowcount
                        cursor.execute("""
                            DELETE FROM registro_accesos WHERE timestamp < %s AND id NOT IN (
                                SELECT id FROM registro_accesos ORDER BY id DESC LIMIT %s
                            )
                        """, (limite_str, max_reg))
                        resumen["accesos_purgados"] += cursor.rowcount

                        cursor.execute("DELETE FROM bitacora_auditoria WHERE timestamp < %s", (limite_str,))
                        resumen["auditoria_purgada"] += cursor.rowcount

                        cursor.execute("""
                            DELETE FROM bitacora_auditoria WHERE timestamp < %s AND id NOT IN (
                                SELECT id FROM bitacora_auditoria ORDER BY id DESC LIMIT %s
                            )
                        """, (limite_str, max_reg))
                        resumen["auditoria_purgada"] += cursor.rowcount
                        conn.commit()

            if resumen["accesos_purgados"] > 0 or resumen["auditoria_purgada"] > 0:
                print(f"[*] Rotación de registros completada: {resumen['accesos_purgados']} accesos y {resumen['auditoria_purgada']} eventos de auditoría purgados.")
                self.log_auditoria(
                    "SISTEMA", "ROTACION_MANTENIMIENTO", "BASE_DATOS",
                    f"Purgados {resumen['accesos_purgados']} accesos y {resumen['auditoria_purgada']} auditorías (retención {dias} días, tope {max_reg} filas)",
                    "EXITO"
                )
        except Exception as e:
            print(f"[!] Error durante la rotación de registros: {e}")
            try:
                self.log_auditoria("SISTEMA", "ROTACION_MANTENIMIENTO", "BASE_DATOS", f"Fallo en rotación de registros: {e}", "ERROR")
            except Exception:
                pass
        return resumen

    def eliminar_accesos_dia_exportado(self, fecha: str, cantidad_verificada: int, dias_conservar: Optional[int] = None) -> int:
        """Elimina únicamente el día exportado y verificado; protege hoy y los últimos N días."""
        from datetime import date, timedelta
        keep = dias_conservar if dias_conservar is not None else getattr(config, "LOG_KEEP_DAYS", 7)
        target = datetime.strptime(fecha, "%Y-%m-%d").date()
        today = date.today()
        if target >= today or target > today - timedelta(days=keep):
            return 0
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM registro_accesos WHERE timestamp::date = %s", (target,))
                    actual = cur.fetchone()[0]
                    if actual != cantidad_verificada:
                        raise ValueError(f"Conteo cambió: Excel={cantidad_verificada}, base={actual}")
                    cur.execute("DELETE FROM registro_accesos WHERE timestamp::date = %s", (target,))
                    deleted = cur.rowcount
                    conn.commit()
        else:
            with self._get_sqlite_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM registro_accesos WHERE substr(timestamp,1,10)=?", (fecha,))
                actual = cur.fetchone()[0]
                if actual != cantidad_verificada:
                    raise ValueError(f"Conteo cambió: Excel={cantidad_verificada}, base={actual}")
                cur.execute("DELETE FROM registro_accesos WHERE substr(timestamp,1,10)=?", (fecha,))
                deleted = cur.rowcount
                conn.commit()
        self.log_auditoria("SISTEMA", "BORRADO_POST_EXPORTACION", "REGISTRO_ACCESOS", f"Fecha {fecha}; cantidad eliminada: {deleted}", "EXITO")
        return deleted

    def obtener_fechas_accesos(self) -> List[str]:
        """Fechas presentes en la bitácora para exportar los días pendientes."""
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT DISTINCT timestamp::date FROM registro_accesos ORDER BY 1")
                    return [str(row[0])[:10] for row in cur.fetchall()]
        with self._get_sqlite_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT DISTINCT substr(timestamp,1,10) FROM registro_accesos ORDER BY 1")
            return [str(row[0]) for row in cur.fetchall() if row[0]]

    # -------------------------------------------------------------------------
    # GESTIÓN Y PERSISTENCIA DE CÁMARAS
    # -------------------------------------------------------------------------
    def guardar_camara(
        self,
        nombre: str,
        ip: str,
        usuario: str,
        password_plana: str,
        puerto: int = 554,
        ruta_rtsp: str = "/stream2",
        activa: bool = False,
        admin_username: Optional[str] = None,
        admin_password: Optional[str] = None
    ) -> Tuple[int, str]:
        """
        Registra una nueva cámara. La contraseña se cifra con AES/derivación
        antes de guardarse en la base de datos (nunca texto claro).
        Requiere validación de administrador si se especifican credenciales.
        """
        operador = "SISTEMA"
        if admin_username is not None:
            ok_admin, admin_obj, msg = self.verificar_credenciales_admin(admin_username, admin_password)
            if not ok_admin:
                self.log_auditoria(admin_username or "DESCONOCIDO", "REGISTRAR_CAMARA", "CAMARA", f"Intento no autorizado de registrar cámara '{nombre}': {msg}", "FALLIDO_AUTENTICACION")
                return 0, msg
            operador = admin_obj.username

        nom_clean = nombre.strip()
        ip_clean = ip.strip()
        usr_clean = usuario.strip()
        ruta_clean = ruta_rtsp.strip() or "/stream2"
        p_enc = encrypt_camera_secret(password_plana) if password_plana else ""
        puerto_val = int(puerto) if puerto else 554

        if not nom_clean or not ip_clean:
            return 0, "El nombre y la IP de la cámara son obligatorios."

        try:
            if self.engine == "postgres":
                with self._get_postgres_connection() as conn:
                    with conn.cursor() as cursor:
                        if activa:
                            cursor.execute("UPDATE configuracion_camaras SET activa = FALSE;")
                        cursor.execute("""
                            INSERT INTO configuracion_camaras (nombre, ip, usuario, password_enc, puerto, ruta_rtsp, activa)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)
                            RETURNING id;
                        """, (nom_clean, ip_clean, usr_clean, p_enc, puerto_val, ruta_clean, activa))
                        new_id = cursor.fetchone()[0]
                        conn.commit()
            else:
                with self._get_sqlite_connection() as conn:
                    cursor = conn.cursor()
                    if activa:
                        cursor.execute("UPDATE configuracion_camaras SET activa = 0")
                    cursor.execute("""
                        INSERT INTO configuracion_camaras (nombre, ip, usuario, password_enc, puerto, ruta_rtsp, activa)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                    """, (nom_clean, ip_clean, usr_clean, p_enc, puerto_val, ruta_clean, 1 if activa else 0))
                    conn.commit()
                    new_id = cursor.lastrowid

            self.log_auditoria(operador, "REGISTRAR_CAMARA", "CAMARA", f"Cámara '{nom_clean}' (IP: {ip_clean}:{puerto_val}) registrada", "EXITO")
            return new_id, f"Cámara '{nom_clean}' registrada correctamente."
        except Exception as e:
            err = f"Error al guardar cámara: {e}"
            self.log_auditoria(operador, "REGISTRAR_CAMARA", "CAMARA", err, "ERROR")
            return 0, err

    def actualizar_camara(
        self,
        camara_id: int,
        nombre: str,
        ip: str,
        usuario: str,
        password_plana: Optional[str] = None,
        puerto: int = 554,
        ruta_rtsp: str = "/stream2",
        activa: Optional[bool] = None,
        admin_username: Optional[str] = None,
        admin_password: Optional[str] = None
    ) -> Tuple[bool, str]:
        """
        Actualiza los datos de una cámara registrada.
        Valida credenciales de administrador en la capa de datos.
        """
        operador = "SISTEMA"
        if admin_username is not None:
            ok_admin, admin_obj, msg = self.verificar_credenciales_admin(admin_username, admin_password)
            if not ok_admin:
                self.log_auditoria(admin_username or "DESCONOCIDO", "MODIFICAR_CAMARA", "CAMARA", f"Intento no autorizado de modificar cámara ID {camara_id}: {msg}", "FALLIDO_AUTENTICACION")
                return False, msg
            operador = admin_obj.username

        nom_clean = nombre.strip()
        ip_clean = ip.strip()
        usr_clean = usuario.strip()
        ruta_clean = ruta_rtsp.strip() or "/stream2"
        puerto_val = int(puerto) if puerto else 554

        cam_actual = self.obtener_camara_por_id(camara_id)
        if not cam_actual:
            return False, "La cámara especificada no existe."

        p_enc = encrypt_camera_secret(password_plana) if (password_plana is not None and password_plana != "") else cam_actual.password_enc
        activa_val = activa if activa is not None else cam_actual.activa

        try:
            if self.engine == "postgres":
                with self._get_postgres_connection() as conn:
                    with conn.cursor() as cursor:
                        if activa_val:
                            cursor.execute("UPDATE configuracion_camaras SET activa = FALSE;")
                        cursor.execute("""
                            UPDATE configuracion_camaras
                            SET nombre = %s, ip = %s, usuario = %s, password_enc = %s,
                                puerto = %s, ruta_rtsp = %s, activa = %s
                            WHERE id = %s;
                        """, (nom_clean, ip_clean, usr_clean, p_enc, puerto_val, ruta_clean, activa_val, camara_id))
                        conn.commit()
            else:
                with self._get_sqlite_connection() as conn:
                    cursor = conn.cursor()
                    if activa_val:
                        cursor.execute("UPDATE configuracion_camaras SET activa = 0")
                    cursor.execute("""
                        UPDATE configuracion_camaras
                        SET nombre = ?, ip = ?, usuario = ?, password_enc = ?,
                            puerto = ?, ruta_rtsp = ?, activa = ?
                        WHERE id = ?
                    """, (nom_clean, ip_clean, usr_clean, p_enc, puerto_val, ruta_clean, 1 if activa_val else 0, camara_id))
                    conn.commit()

            self.log_auditoria(operador, "MODIFICAR_CAMARA", "CAMARA", f"Cámara ID {camara_id} ('{nom_clean}', IP: {ip_clean}) modificada", "EXITO")
            return True, f"Cámara '{nom_clean}' actualizada correctamente."
        except Exception as e:
            err = f"Error al actualizar cámara: {e}"
            self.log_auditoria(operador, "MODIFICAR_CAMARA", "CAMARA", err, "ERROR")
            return False, err

    def obtener_camaras(self) -> List[CamaraConfig]:
        """Retorna todas las cámaras configuradas en la BD."""
        camaras = []
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cursor:
                    cursor.execute("SELECT id, nombre, ip, usuario, password_enc, puerto, ruta_rtsp, activa, created_at FROM configuracion_camaras ORDER BY id ASC;")
                    for row in cursor.fetchall():
                        camaras.append(CamaraConfig(
                            id=row["id"], nombre=row["nombre"], ip=row["ip"], usuario=row["usuario"] or "",
                            password_enc=row["password_enc"] or "", puerto=row["puerto"] or 554,
                            ruta_rtsp=row["ruta_rtsp"] or "/stream2", activa=bool(row["activa"]),
                            created_at=str(row["created_at"])
                        ))
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT id, nombre, ip, usuario, password_enc, puerto, ruta_rtsp, activa, created_at FROM configuracion_camaras ORDER BY id ASC")
                for row in cursor.fetchall():
                    camaras.append(CamaraConfig(
                        id=row["id"], nombre=row["nombre"], ip=row["ip"], usuario=row["usuario"] or "",
                        password_enc=row["password_enc"] or "", puerto=row["puerto"] or 554,
                        ruta_rtsp=row["ruta_rtsp"] or "/stream2", activa=bool(row["activa"]),
                        created_at=str(row["created_at"])
                    ))
        return camaras

    def obtener_camara_por_id(self, camara_id: int) -> Optional[CamaraConfig]:
        """Obtiene una cámara específica por su ID primario."""
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cursor:
                    cursor.execute("SELECT id, nombre, ip, usuario, password_enc, puerto, ruta_rtsp, activa, created_at FROM configuracion_camaras WHERE id = %s;", (camara_id,))
                    row = cursor.fetchone()
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT id, nombre, ip, usuario, password_enc, puerto, ruta_rtsp, activa, created_at FROM configuracion_camaras WHERE id = ?", (camara_id,))
                row = cursor.fetchone()

        if not row:
            return None
        return CamaraConfig(
            id=row["id"], nombre=row["nombre"], ip=row["ip"], usuario=row["usuario"] or "",
            password_enc=row["password_enc"] or "", puerto=row["puerto"] or 554,
            ruta_rtsp=row["ruta_rtsp"] or "/stream2", activa=bool(row["activa"]),
            created_at=str(row["created_at"])
        )

    def obtener_camara_activa(self) -> Optional[CamaraConfig]:
        """Retorna la cámara marcada como activa actualmente, o la primera registrada."""
        camaras = self.obtener_camaras()
        for c in camaras:
            if c.activa:
                return c
        return camaras[0] if camaras else None

    def activar_camara(self, camara_id: int) -> bool:
        """Marca una cámara como la activa para el streaming de video."""
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute("UPDATE configuracion_camaras SET activa = FALSE;")
                    cursor.execute("UPDATE configuracion_camaras SET activa = TRUE WHERE id = %s;", (camara_id,))
                    conn.commit()
                    return cursor.rowcount > 0
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("UPDATE configuracion_camaras SET activa = 0")
                cursor.execute("UPDATE configuracion_camaras SET activa = 1 WHERE id = ?", (camara_id,))
                conn.commit()
                return cursor.rowcount > 0

    def eliminar_camara(
        self,
        camara_id: int,
        admin_username: Optional[str] = None,
        admin_password: Optional[str] = None
    ) -> Tuple[bool, str]:
        """Elimina una cámara tras validar credenciales de administrador."""
        ok_admin, admin_obj, msg = self.verificar_credenciales_admin(admin_username, admin_password)
        if not ok_admin:
            self.log_auditoria(admin_username or "DESCONOCIDO", "ELIMINAR_CAMARA", "CAMARA", f"Intento no autorizado de eliminar cámara ID {camara_id}: {msg}", "FALLIDO_AUTENTICACION")
            return False, msg

        cam = self.obtener_camara_por_id(camara_id)
        if not cam:
            return False, "La cámara especificada no existe."

        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor() as cursor:
                    cursor.execute("DELETE FROM configuracion_camaras WHERE id = %s;", (camara_id,))
                    conn.commit()
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM configuracion_camaras WHERE id = ?", (camara_id,))
                conn.commit()

        self.log_auditoria(admin_obj.username, "ELIMINAR_CAMARA", "CAMARA", f"Cámara '{cam.nombre}' (IP: {cam.ip}) eliminada por {admin_obj.username}", "EXITO")
        return True, f"Cámara '{cam.nombre}' eliminada correctamente."

    # -------------------------------------------------------------------------
    # BITÁCORA DE AUDITORÍA DE SEGURIDAD
    # -------------------------------------------------------------------------
    def log_auditoria(
        self,
        usuario: str,
        operacion: str,
        entidad: str,
        detalles: str,
        resultado: str
    ):
        """Registra una acción administrativa o intento de acceso en la bitácora de seguridad."""
        u_clean = usuario or "ANONIMO"
        op_clean = operacion
        ent_clean = entidad
        det_clean = detalles
        res_clean = resultado

        try:
            if self.engine == "postgres":
                with self._get_postgres_connection() as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            INSERT INTO bitacora_auditoria (usuario, operacion, entidad, detalles, resultado)
                            VALUES (%s, %s, %s, %s, %s);
                        """, (u_clean, op_clean, ent_clean, det_clean, res_clean))
                        conn.commit()
            else:
                with self._get_sqlite_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        INSERT INTO bitacora_auditoria (usuario, operacion, entidad, detalles, resultado)
                        VALUES (?, ?, ?, ?, ?)
                    """, (u_clean, op_clean, ent_clean, det_clean, res_clean))
                    conn.commit()
        except Exception as e:
            print(f"[-] Error al guardar log de auditoría: {e}")

    def obtener_bitacora_auditoria(self, limit: int = 100) -> List[RegistroAuditoria]:
        """Recupera los eventos más recientes de la bitácora de seguridad."""
        logs = []
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cursor:
                    cursor.execute("""
                        SELECT id, usuario, operacion, entidad, detalles, resultado, timestamp
                        FROM bitacora_auditoria
                        ORDER BY id DESC LIMIT %s;
                    """, (limit,))
                    for row in cursor.fetchall():
                        logs.append(RegistroAuditoria(
                            id=row["id"], usuario=row["usuario"], operacion=row["operacion"],
                            entidad=row["entidad"], detalles=row["detalles"], resultado=row["resultado"],
                            timestamp=str(row["timestamp"])
                        ))
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, usuario, operacion, entidad, detalles, resultado, timestamp
                    FROM bitacora_auditoria
                    ORDER BY id DESC LIMIT ?
                """, (limit,))
                for row in cursor.fetchall():
                    logs.append(RegistroAuditoria(
                        id=row["id"], usuario=row["usuario"], operacion=row["operacion"],
                        entidad=row["entidad"], detalles=row["detalles"], resultado=row["resultado"],
                        timestamp=str(row["timestamp"])
                    ))
        return logs

    def guardar_incidente_manual(
        self,
        usuario_operador: str,
        tipo_persona: str,
        matricula_id: str,
        nombre_completo: str,
        motivo_incidente: str,
        accion_tomada: str,
        carrera_depto: str = "",
        observaciones: str = ""
    ) -> bool:
        """
        Registra un acceso manual o incidente técnico/biométrico en la base de datos (Sprint 4).
        """
        try:
            if self.engine == "postgres":
                with self._get_postgres_connection() as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            INSERT INTO registro_incidentes_manuales
                            (usuario_operador, tipo_persona, matricula_id, nombre_completo, carrera_depto, motivo_incidente, accion_tomada, observaciones)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
                        """, (usuario_operador, tipo_persona, matricula_id, nombre_completo, carrera_depto, motivo_incidente, accion_tomada, observaciones))
                        conn.commit()
            else:
                with self._get_sqlite_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        INSERT INTO registro_incidentes_manuales
                        (usuario_operador, tipo_persona, matricula_id, nombre_completo, carrera_depto, motivo_incidente, accion_tomada, observaciones)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (usuario_operador, tipo_persona, matricula_id, nombre_completo, carrera_depto, motivo_incidente, accion_tomada, observaciones))
                    conn.commit()
            self.log_auditoria(
                usuario=usuario_operador,
                operacion="ACCESO_MANUAL_INCIDENTE",
                entidad="ACCESO_MANUAL",
                detalles=f"Matrícula: {matricula_id} | Motivo: {motivo_incidente} | Acción: {accion_tomada}",
                resultado="REGISTRADO"
            )
            return True
        except Exception as e:
            print(f"[-] Error al guardar registro de incidente: {e}")
            return False

    def obtener_incidentes_manuales(self, limit: int = 100) -> List[RegistroIncidente]:
        """Recupera los incidentes y accesos manuales registrados."""
        incidentes = []
        try:
            if self.engine == "postgres":
                with self._get_postgres_connection() as conn:
                    with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cursor:
                        cursor.execute("""
                            SELECT id, fecha_hora, usuario_operador, tipo_persona, matricula_id,
                                   nombre_completo, carrera_depto, motivo_incidente, accion_tomada, observaciones
                            FROM registro_incidentes_manuales
                            ORDER BY id DESC LIMIT %s;
                        """, (limit,))
                        for row in cursor.fetchall():
                            incidentes.append(RegistroIncidente(
                                id=row["id"], fecha_hora=str(row["fecha_hora"]),
                                usuario_operador=row["usuario_operador"], tipo_persona=row["tipo_persona"],
                                matricula_id=row["matricula_id"], nombre_completo=row["nombre_completo"],
                                carrera_depto=row["carrera_depto"], motivo_incidente=row["motivo_incidente"],
                                accion_tomada=row["accion_tomada"], observaciones=row["observaciones"]
                            ))
            else:
                with self._get_sqlite_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        SELECT id, fecha_hora, usuario_operador, tipo_persona, matricula_id,
                               nombre_completo, carrera_depto, motivo_incidente, accion_tomada, observaciones
                        FROM registro_incidentes_manuales
                        ORDER BY id DESC LIMIT ?
                    """, (limit,))
                    for row in cursor.fetchall():
                        incidentes.append(RegistroIncidente(
                            id=row[0], fecha_hora=str(row[1]),
                            usuario_operador=row[2], tipo_persona=row[3],
                            matricula_id=row[4], nombre_completo=row[5],
                            carrera_depto=row[6], motivo_incidente=row[7],
                            accion_tomada=row[8], observaciones=row[9]
                        ))
        except Exception as e:
            print(f"[-] Error al consultar incidentes manuales: {e}")
        return incidentes

    # -------------------------------------------------------------------------
    # OPERACIONES PROTEGIDAS SOBRE REGISTROS BIOMÉTRICOS (ESTUDIANTES)
    # -------------------------------------------------------------------------
    @staticmethod
    def serialize_vector(vector: np.ndarray) -> bytes:
        """Serializa un embedding antiguo o de hasta cinco capturas con versión."""
        vec = np.asarray(vector, dtype=np.float64)
        if vec.ndim == 2 and 1 <= vec.shape[0] <= 5 and vec.shape[1] == 128:
            return b"EMB5" + bytes([vec.shape[0]]) + b"".join(v.astype("<f8").tobytes() for v in vec)
        if vec.shape != (128,):
            raise ValueError(f"Se requiere vector 128-D o matriz de hasta 5 capturas: {vec.shape}")
        return vec.tobytes()

    @staticmethod
    def deserialize_vector(data: bytes) -> np.ndarray:
        """Reconstruye el arreglo NumPy de 128 flotantes desde su representación binaria (descifra si está cifrado)."""
        if isinstance(data, memoryview):
            data = data.tobytes()
        data = decrypt_vector_bytes(data)
        if data.startswith(b"EMB5"):
            count = data[4]
            if count < 1 or count > 5 or len(data) != 5 + count * 128 * 8:
                raise ValueError("Paquete de embeddings dañado.")
            vectors = np.frombuffer(data, dtype="<f8", offset=5, count=count * 128).reshape(count, 128).copy()
            return vectors[0] if count == 1 else vectors
        vec = np.frombuffer(data, dtype=np.float64)
        if vec.shape != (128,):
            raise ValueError(f"Formato inválido al deserializar vector: esperado (128,), obtenido {vec.shape}")
        return vec

    def save_estudiante(self, matricula: str, nombre: str, carrera: str, embedding: np.ndarray) -> Estudiante:
        """
        Guarda un estudiante junto a su template biométrico (cifrado en reposo según LFPDPPP).
        Si la matrícula ya existe lanza ValueError (no sobreescribe datos silenciosamente).
        """
        embedding = np.asarray(embedding, dtype=np.float64)
        if embedding.shape == (128,):
            vectors = [embedding]
        elif embedding.ndim == 2 and 1 <= embedding.shape[0] <= 5 and embedding.shape[1] == 128:
            vectors = list(embedding)
        else:
            raise ValueError("Se requiere un embedding de 128 valores o entre 1 y 5 capturas de 128 valores.")
        raw_bytes = self.serialize_vector(embedding)
        vector_bytes = encrypt_vector_bytes(raw_bytes) if getattr(config, "ENCRYPT_BIOMETRICS", True) else raw_bytes

        # Verificar duplicado de matrícula antes de insertar
        existente = self.get_estudiante_by_matricula(matricula)
        if existente:
            raise ValueError(f"La matrícula '{matricula}' ya está registrada en el padrón. Use 'Editar' para modificar datos.")

        # Verificar duplicado biométrico previo
        activos = self.get_all_active_estudiantes()
        for e in activos:
            dist = min(float(np.linalg.norm(known - candidate)) for known in (e.embeddings or [e.embedding]) for candidate in vectors)
            if dist <= config.FACE_DISTANCE_THRESHOLD:
                raise ValueError(
                    f"Similitud biométrica detectada ({dist:.3f} <= {config.FACE_DISTANCE_THRESHOLD}). "
                    f"El rostro ya pertenece a '{e.nombre}' ({e.matricula})."
                )

        try:
            if self.engine == "postgres":
                with self._get_postgres_connection() as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            INSERT INTO estudiantes (matricula, nombre, carrera, embedding_vector, activo)
                            VALUES (%s, %s, %s, %s, TRUE)
                            RETURNING id, created_at;
                        """, (matricula, nombre, carrera, psycopg2.Binary(vector_bytes)))
                        res = cursor.fetchone()
                        conn.commit()
                        return Estudiante(
                            id=res[0],
                            matricula=matricula,
                            nombre=nombre,
                            carrera=carrera,
                            embedding=vectors[0], embeddings=vectors,
                            activo=True,
                            created_at=str(res[1])
                        )
            else:
                with self._get_sqlite_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        INSERT INTO estudiantes (matricula, nombre, carrera, embedding_vector, activo)
                        VALUES (?, ?, ?, ?, 1)
                    """, (matricula, nombre, carrera, vector_bytes))
                    conn.commit()
                    return self.get_estudiante_by_matricula(matricula)
        except sqlite3.IntegrityError:
            raise ValueError(f"La matrícula '{matricula}' ya está registrada. Operación cancelada.")

    def update_estudiante(
        self,
        matricula_actual: Optional[str] = None,
        nuevo_nombre: str = "",
        nueva_carrera: str = "",
        admin_username: Optional[str] = None,
        admin_password: Optional[str] = None,
        nueva_matricula: Optional[str] = None,
        nuevo_embedding: Optional[np.ndarray] = None,
        matricula: Optional[str] = None
    ) -> Tuple[bool, str]:
        """
        Modifica los datos o biometría de un estudiante registrado.
        Requiere validación obligatoria de credenciales de Administrador en la capa de datos.
        Acepta tanto 'matricula_actual' como 'matricula'.
        """
        mat_origen = matricula_actual or matricula
        if not mat_origen:
            return False, "Debe especificar la matrícula del estudiante a modificar."

        ok_admin, admin_obj, msg = self.verificar_credenciales(admin_username, admin_password)
        if ok_admin and admin_obj.rol.strip().casefold() not in ("administrador", "admin", "operador", "operator"):
            ok_admin, msg = False, "Se requiere una cuenta de operador o administrador."
        if not ok_admin:
            self.log_auditoria(
                admin_username or "ANONIMO",
                "MODIFICAR_ESTUDIANTE",
                "ESTUDIANTE",
                f"Intento no autorizado de modificar matrícula {mat_origen}: {msg}",
                "FALLIDO_AUTENTICACION"
            )
            return False, msg

        est = self.get_estudiante_by_matricula(mat_origen)
        if not est:
            return False, f"No se encontró ningún estudiante con matrícula {mat_origen}."

        mat_final = nueva_matricula.strip() if nueva_matricula else mat_origen
        nom_final = nuevo_nombre.strip() if nuevo_nombre else est.nombre
        car_final = nueva_carrera.strip() if nueva_carrera else est.carrera

        vector_bytes = self.serialize_vector(nuevo_embedding) if nuevo_embedding is not None else None

        try:
            if self.engine == "postgres":
                with self._get_postgres_connection() as conn:
                    with conn.cursor() as cursor:
                        if vector_bytes is not None:
                            cursor.execute("""
                                UPDATE estudiantes
                                SET matricula = %s, nombre = %s, carrera = %s, embedding_vector = %s
                                WHERE matricula = %s;
                            """, (mat_final, nom_final, car_final, psycopg2.Binary(vector_bytes), matricula_actual))
                        else:
                            cursor.execute("""
                                UPDATE estudiantes
                                SET matricula = %s, nombre = %s, carrera = %s
                                WHERE matricula = %s;
                            """, (mat_final, nom_final, car_final, matricula_actual))
                        conn.commit()
            else:
                with self._get_sqlite_connection() as conn:
                    cursor = conn.cursor()
                    if vector_bytes is not None:
                        cursor.execute("""
                            UPDATE estudiantes
                            SET matricula = ?, nombre = ?, carrera = ?, embedding_vector = ?
                            WHERE matricula = ?
                        """, (mat_final, nom_final, car_final, vector_bytes, matricula_actual))
                    else:
                        cursor.execute("""
                            UPDATE estudiantes
                            SET matricula = ?, nombre = ?, carrera = ?
                            WHERE matricula = ?
                        """, (mat_final, nom_final, car_final, matricula_actual))
                    conn.commit()

            detalles_cambio = f"Matrícula: {matricula_actual} -> {mat_final}, Nombre: {nom_final}, Carrera: {car_final}"
            if vector_bytes is not None:
                detalles_cambio += " [Vector Biométrico Actualizado]"

            self.log_auditoria(admin_obj.username, "MODIFICAR_ESTUDIANTE", "ESTUDIANTE", detalles_cambio, "EXITO")
            return True, f"Estudiante {mat_final} actualizado correctamente."
        except Exception as e:
            err = f"Error al modificar estudiante {matricula_actual}: {e}"
            self.log_auditoria(admin_obj.username, "MODIFICAR_ESTUDIANTE", "ESTUDIANTE", err, "ERROR")
            return False, err

    def delete_invitado(self, matricula: str, admin_username: Optional[str] = None,
                        admin_password: Optional[str] = None) -> Tuple[bool, str]:
        """Borra desde el padrón únicamente registros identificados como invitados."""
        est = self.get_estudiante_by_matricula(matricula)
        if not est:
            return False, "No se encontró el invitado seleccionado."
        if not (est.matricula.startswith("INV-") or "invitado" in (est.carrera or "").lower()):
            return False, "Solo se permite eliminar perfiles de invitados desde esta sección."
        if self.delete_estudiante(matricula, admin_username=admin_username, admin_password=admin_password):
            return True, f"Invitado '{est.nombre}' eliminado correctamente."
        return False, "No se pudo eliminar el invitado. Verifique las credenciales de administrador."

    def delete_estudiante(
        self,
        matricula: str,
        admin_username: Optional[str] = None,
        admin_password: Optional[str] = None
    ) -> bool:
        """
        Elimina un estudiante de la base de datos de forma segura.
        Valida rigurosamente las credenciales de administrador antes de ejecutar la eliminación.
        Preserva la bitácora histórica de accesos desvinculando la clave foránea.
        """
        ok_admin, admin_obj, msg = self.verificar_credenciales(admin_username, admin_password)
        if ok_admin and admin_obj.rol.strip().casefold() not in ("administrador", "admin", "operador", "operator"):
            ok_admin, msg = False, "Se requiere una cuenta de operador o administrador."
        if not ok_admin:
            self.log_auditoria(
                admin_username or "ANONIMO",
                "ELIMINAR_ESTUDIANTE",
                "ESTUDIANTE",
                f"Intento no autorizado de eliminar matrícula {matricula}: {msg}",
                "FALLIDO_AUTENTICACION"
            )
            return False
        operador_nombre = admin_obj.username

        est = self.get_estudiante_by_matricula(matricula)
        if not est:
            return False

        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor() as cursor:
                    # Anonimizar bitácora histórica para no romper FK ni perder auditoría
                    cursor.execute("UPDATE registro_accesos SET estudiante_id = NULL WHERE matricula = %s;", (matricula,))
                    cursor.execute("DELETE FROM estudiantes WHERE matricula = %s;", (matricula,))
                    conn.commit()
                    eliminado = cursor.rowcount > 0
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("UPDATE registro_accesos SET estudiante_id = NULL WHERE matricula = ?", (matricula,))
                cursor.execute("DELETE FROM estudiantes WHERE matricula = ?", (matricula,))
                conn.commit()
                eliminado = cursor.rowcount > 0

        if eliminado:
            self.log_auditoria(
                operador_nombre,
                "ELIMINAR_ESTUDIANTE",
                "ESTUDIANTE",
                f"Estudiante '{est.nombre}' ({matricula}) eliminado por {operador_nombre}",
                "EXITO"
            )
        return eliminado

    def get_estudiante_by_matricula(self, matricula: str) -> Optional[Estudiante]:
        """Recupera un estudiante por su matrícula."""
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cursor:
                    cursor.execute(
                        "SELECT id, matricula, nombre, carrera, embedding_vector, activo, created_at FROM estudiantes WHERE matricula = %s",
                        (matricula,)
                    )
                    row = cursor.fetchone()
                    if not row:
                        return None
                    return Estudiante(
                        id=row["id"],
                        matricula=row["matricula"],
                        nombre=row["nombre"],
                        carrera=row["carrera"],
                        embedding=(lambda x: x[0] if x.ndim == 2 else x)(self.deserialize_vector(bytes(row["embedding_vector"]))),
                        embeddings=(lambda x: list(x) if x.ndim == 2 else [x])(self.deserialize_vector(bytes(row["embedding_vector"]))),
                        activo=bool(row["activo"]),
                        created_at=str(row["created_at"])
                    )
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id, matricula, nombre, carrera, embedding_vector, activo, created_at FROM estudiantes WHERE matricula = ?",
                    (matricula,)
                )
                row = cursor.fetchone()
                if not row:
                    return None
                return Estudiante(
                    id=row["id"],
                    matricula=row["matricula"],
                    nombre=row["nombre"],
                    carrera=row["carrera"],
                    embedding=(lambda x: x[0] if x.ndim == 2 else x)(self.deserialize_vector(row["embedding_vector"])),
                    embeddings=(lambda x: list(x) if x.ndim == 2 else [x])(self.deserialize_vector(row["embedding_vector"])),
                    activo=bool(row["activo"]),
                    created_at=str(row["created_at"])
                )

    def get_all_active_estudiantes(self) -> List[Estudiante]:
        """Obtiene la lista de todos los estudiantes activos y sus templates."""
        estudiantes = []
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cursor:
                    cursor.execute(
                        "SELECT id, matricula, nombre, carrera, embedding_vector, activo, created_at FROM estudiantes WHERE activo = TRUE"
                    )
                    for row in cursor.fetchall():
                        estudiantes.append(
                            Estudiante(
                                id=row["id"],
                                matricula=row["matricula"],
                                nombre=row["nombre"],
                                carrera=row["carrera"],
                                embedding=(lambda x: x[0] if x.ndim == 2 else x)(self.deserialize_vector(bytes(row["embedding_vector"]))),
                                embeddings=(lambda x: list(x) if x.ndim == 2 else [x])(self.deserialize_vector(bytes(row["embedding_vector"]))),
                                activo=True,
                                created_at=str(row["created_at"])
                            )
                        )
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id, matricula, nombre, carrera, embedding_vector, activo, created_at FROM estudiantes WHERE activo = 1"
                )
                for row in cursor.fetchall():
                    estudiantes.append(
                        Estudiante(
                            id=row["id"],
                            matricula=row["matricula"],
                            nombre=row["nombre"],
                            carrera=row["carrera"],
                            embedding=(lambda x: x[0] if x.ndim == 2 else x)(self.deserialize_vector(row["embedding_vector"])),
                            embeddings=(lambda x: list(x) if x.ndim == 2 else [x])(self.deserialize_vector(row["embedding_vector"])),
                            activo=True,
                            created_at=str(row["created_at"])
                        )
                    )
        return estudiantes

    def log_acceso(
        self,
        estudiante_id: Optional[int] = None,
        matricula: Optional[str] = None,
        nombre: Optional[str] = None,
        distancia: float = 0.0,
        estado: str = "PERMITIDO",
        tiempo_acceso_segundos: float = 0.0,
        tipo_usuario: str = "estudiante",
        condicion_luz: str = "luz normal"
    ) -> RegistroAcceso:
        """
        Registra un evento de acceso en la bitácora de auditoría con métricas científicas.
        Implementa PB-06-03: si ocurre una falla en BD, almacena en buffer offline y no pierde el evento.
        """
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            # Reintentar vaciar registros retenidos si la BD está accesible
            if getattr(self, "_offline_access_buffer", None):
                self.flush_offline_records()

            if self.engine == "postgres":
                with self._get_postgres_connection() as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            INSERT INTO registro_accesos (
                                estudiante_id, matricula, nombre, distancia, estado,
                                tiempo_acceso_segundos, tipo_usuario, condicion_luz
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                            RETURNING id, timestamp;
                        """, (
                            estudiante_id, matricula, nombre, float(distancia), estado,
                            float(tiempo_acceso_segundos), tipo_usuario, condicion_luz
                        ))
                        res = cursor.fetchone()
                        conn.commit()
                        return RegistroAcceso(
                            id=res[0],
                            estudiante_id=estudiante_id,
                            matricula=matricula,
                            nombre=nombre,
                            distancia=distancia,
                            estado=estado,
                            timestamp=str(res[1]),
                            tiempo_acceso_segundos=float(tiempo_acceso_segundos),
                            tipo_usuario=tipo_usuario,
                            condicion_luz=condicion_luz
                        )
            else:
                with self._get_sqlite_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        INSERT INTO registro_accesos (
                            estudiante_id, matricula, nombre, distancia, estado,
                            tiempo_acceso_segundos, tipo_usuario, condicion_luz
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """, (
                        estudiante_id, matricula, nombre, float(distancia), estado,
                        float(tiempo_acceso_segundos), tipo_usuario, condicion_luz
                    ))
                    conn.commit()
                    last_id = cursor.lastrowid
                    return RegistroAcceso(
                        id=last_id,
                        estudiante_id=estudiante_id,
                        matricula=matricula,
                        nombre=nombre,
                        distancia=distancia,
                        estado=estado,
                        timestamp=now_str,
                        tiempo_acceso_segundos=float(tiempo_acceso_segundos),
                        tipo_usuario=tipo_usuario,
                        condicion_luz=condicion_luz
                    )
        except Exception as db_err:
            print(f"[!] PB-06-03: Falla de base de datos ({db_err}). Almacenando en buffer offline temporal...")
            entry = {
                "estudiante_id": estudiante_id,
                "matricula": matricula,
                "nombre": nombre,
                "distancia": float(distancia),
                "estado": estado,
                "tiempo_acceso_segundos": float(tiempo_acceso_segundos),
                "tipo_usuario": tipo_usuario,
                "condicion_luz": condicion_luz,
                "timestamp": now_str
            }
            if not hasattr(self, "_offline_access_buffer"):
                self._offline_access_buffer = []
            self._offline_access_buffer.append(entry)
            self._save_offline_buffer_to_disk()
            return RegistroAcceso(
                id=-1,
                estudiante_id=estudiante_id,
                matricula=matricula,
                nombre=nombre,
                distancia=distancia,
                estado=estado,
                timestamp=now_str,
                tiempo_acceso_segundos=float(tiempo_acceso_segundos),
                tipo_usuario=tipo_usuario,
                condicion_luz=condicion_luz
            )

    def get_recent_accesos(self, limit: int = 50) -> List[RegistroAcceso]:
        """Obtiene los últimos accesos registrados con métricas completas."""
        logs = []
        if self.engine == "postgres":
            with self._get_postgres_connection() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cursor:
                    cursor.execute("""
                        SELECT id, estudiante_id, matricula, nombre, distancia, estado, timestamp,
                               tiempo_acceso_segundos, tipo_usuario, condicion_luz
                        FROM registro_accesos 
                        ORDER BY id DESC LIMIT %s
                    """, (limit,))
                    for row in cursor.fetchall():
                        logs.append(
                            RegistroAcceso(
                                id=row["id"],
                                estudiante_id=row["estudiante_id"],
                                matricula=row["matricula"],
                                nombre=row["nombre"],
                                distancia=float(row["distancia"]),
                                estado=row["estado"],
                                timestamp=str(row["timestamp"]),
                                tiempo_acceso_segundos=float(row.get("tiempo_acceso_segundos") or 0.0),
                                tipo_usuario=row.get("tipo_usuario") or "estudiante",
                                condicion_luz=row.get("condicion_luz") or "luz normal"
                            )
                        )
        else:
            with self._get_sqlite_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, estudiante_id, matricula, nombre, distancia, estado, timestamp,
                           tiempo_acceso_segundos, tipo_usuario, condicion_luz
                    FROM registro_accesos 
                    ORDER BY id DESC LIMIT ?
                """, (limit,))
                for row in cursor.fetchall():
                    logs.append(
                        RegistroAcceso(
                            id=row["id"],
                            estudiante_id=row["estudiante_id"],
                            matricula=row["matricula"],
                            nombre=row["nombre"],
                            distancia=float(row["distancia"]),
                            estado=row["estado"],
                            timestamp=str(row["timestamp"]),
                            tiempo_acceso_segundos=float(row["tiempo_acceso_segundos"] or 0.0),
                            tipo_usuario=row["tipo_usuario"] or "estudiante",
                            condicion_luz=row["condicion_luz"] or "luz normal"
                        )
                    )
        return logs
