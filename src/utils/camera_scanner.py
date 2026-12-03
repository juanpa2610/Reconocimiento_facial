"""
Módulo de Auto-Detección y Escaneo de Cámaras RTSP en Red Local.
Utiliza sockets nativos concurrentes para localizar dispositivos con puerto 554 abierto.
"""
import socket
import concurrent.futures
from typing import List, Optional


def obtener_ip_local() -> str:
    """Detecta la IP local de la computadora en la interfaz de red activa."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # No envía paquetes reales, solo resuelve la interfaz de salida
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
    except Exception:
        ip = "127.0.0.1"
    finally:
        s.close()
    return ip


def probar_puerto_rtsp(ip: str, timeout: float = 0.25) -> Optional[str]:
    """Verifica si la IP tiene el puerto RTSP 554 escuchando."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        resultado = sock.connect_ex((ip, 554))
        if resultado == 0:
            return ip
    except Exception:
        pass
    finally:
        sock.close()
    return None


def escanear_red_camaras(timeout_por_host: float = 0.25) -> List[str]:
    """
    Escanea en paralelo los 254 hosts de la subred /24 actual.
    Retorna la lista de IPs con puerto RTSP (554) abierto en ~1 segundo.
    """
    ip_local = obtener_ip_local()
    if ip_local.startswith("127."):
        return []

    segmentos = ip_local.split(".")[:3]
    base_red = ".".join(segmentos)
    ips_candidatas = [f"{base_red}.{i}" for i in range(1, 255)]

    camaras_encontradas = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=60) as executor:
        futuros = {
            executor.submit(probar_puerto_rtsp, ip, timeout_por_host): ip
            for ip in ips_candidatas
        }
        for futuro in concurrent.futures.as_completed(futuros):
            ip_valida = futuro.result()
            if ip_valida:
                camaras_encontradas.append(ip_valida)

    return sorted(camaras_encontradas)
