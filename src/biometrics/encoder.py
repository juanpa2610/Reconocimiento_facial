"""
Módulo de Extracción y Codificación Biométrica (Face Encoder).
Implementa la detección, alineación y extracción del vector matemático (embedding de 128-D)
utilizando redes neuronales convolucionales profundas basadas en ResNet (Dlib / face_recognition).

PRINCIPIO DE PRIVACIDAD:
Las matrices de imagen recibidas se procesan exclusivamente en memoria volátil y se descartan
tan pronto como se obtiene el vector numérico. No se efectúa escritura en disco de ninguna fotografía.
"""

import cv2
import face_recognition
import numpy as np
from typing import List, Tuple, Optional

import config


class FaceEncoder:
    def __init__(self, model: str = config.DETECTION_MODEL):
        """
        Inicializa el codificador facial.
        :param model: 'hog' (optimizado para CPU) o 'cnn' (requiere GPU/CUDA)
        """
        self.model = model

    def convert_to_rgb(self, frame_bgr: np.ndarray) -> np.ndarray:
        """Convierte una imagen de BGR (OpenCV) a RGB (face_recognition / dlib)."""
        return cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)

    def detect_face_locations(self, frame_rgb: np.ndarray) -> List[Tuple[int, int, int, int]]:
        """
        Localiza las coordenadas de los rostros en el fotograma.
        Retorna una lista de tuplas con formato (top, right, bottom, left).
        """
        return face_recognition.face_locations(frame_rgb, model=self.model)

    def detect_face_locations_scaled(
        self,
        frame_rgb: np.ndarray,
        target_width: int = config.DETECTION_WIDTH
    ) -> List[Tuple[int, int, int, int]]:
        """
        Detecta rostros sobre una copia REDUCIDA del cuadro (más rápido) y devuelve las cajas
        (top, right, bottom, left) ya reescaladas a las coordenadas del cuadro ORIGINAL.
        El encoding se puede calcular después sobre el cuadro original (mejor calidad del vector).
        """
        h, w = frame_rgb.shape[:2]
        if not target_width or w <= target_width:
            return self.detect_face_locations(frame_rgb)

        scale = w / target_width
        small = cv2.resize(frame_rgb, (target_width, max(1, int(h / scale))), interpolation=cv2.INTER_AREA)
        boxes = self.detect_face_locations(small)
        return [
            (int(t * scale), int(r * scale), int(b * scale), int(l * scale))
            for (t, r, b, l) in boxes
        ]

    def extract_encodings(
        self,
        frame_rgb: np.ndarray,
        locations: Optional[List[Tuple[int, int, int, int]]] = None
    ) -> List[np.ndarray]:
        """
        Calcula el vector de embedding de 128 dimensiones para cada rostro detectado.
        """
        if locations is None:
            locations = self.detect_face_locations(frame_rgb)
        
        if not locations:
            return []

        # Extraer vectores de 128 flotantes normalizados
        encodings = face_recognition.face_encodings(frame_rgb, known_face_locations=locations)
        return [np.array(enc, dtype=np.float64) for enc in encodings]

    @staticmethod
    def assess_capture_quality(
        frame_rgb: np.ndarray,
        box: Tuple[int, int, int, int],
        min_face_width: int = 100,
        min_brightness: float = 45.0,
        max_brightness: float = 220.0,
        min_sharpness: float = 25.0,
    ) -> Tuple[bool, str]:
        """Reject captures that are too small, dark, overexposed, or blurry."""
        top, right, bottom, left = (int(v) for v in box)
        h, w = frame_rgb.shape[:2]
        top, bottom = max(0, top), min(h, bottom)
        left, right = max(0, left), min(w, right)
        face = frame_rgb[top:bottom, left:right]
        if face.size == 0:
            return False, "No se pudo medir el rostro; vuelva a encuadrarse."
        if face.shape[1] < min_face_width or face.shape[0] < min_face_width:
            return False, "Acérquese un poco más a la cámara para que el rostro se vea completo."
        gray = cv2.cvtColor(face, cv2.COLOR_RGB2GRAY)
        brightness = float(np.mean(gray))
        if brightness < min_brightness:
            return False, "Hay poca luz. Ilumine el rostro de frente y vuelva a intentar."
        if brightness > max_brightness:
            return False, "La imagen está sobreexpuesta. Reduzca la luz directa y vuelva a intentar."
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        if sharpness < min_sharpness:
            return False, "El rostro se ve desenfocado. Manténgase quieto y limpie el lente."
        return True, "Calidad de captura adecuada."

    def extract_single_face_encoding(self, frame_bgr: np.ndarray) -> Tuple[Optional[np.ndarray], Optional[Tuple[int, int, int, int]], str]:
        """
        Procesa un fotograma para el proceso de REGISTRO.
        Asegura que exista exactamente UN solo rostro claramente enfocado.
        Retorna (embedding_128d, bounding_box, mensaje_estado).
        """
        rgb_frame = self.convert_to_rgb(frame_bgr)
        locations = self.detect_face_locations(rgb_frame)

        if len(locations) == 0:
            return None, None, "No se detectó ningún rostro en el encuadre."
        
        if len(locations) > 1:
            return None, None, "Se detectaron múltiples rostros. Por favor enfóquese solo una persona."

        # Exactamente 1 rostro detectado
        box = locations[0]
        quality_ok, quality_message = self.assess_capture_quality(rgb_frame, box)
        if not quality_ok:
            return None, box, quality_message
        encodings = face_recognition.face_encodings(rgb_frame, known_face_locations=[box])

        if not encodings or len(encodings) == 0:
            return None, None, "No fue posible generar el embedding biométrico del rostro."

        vector_128d = np.array(encodings[0], dtype=np.float64)

        # Validación formal del tamaño del template
        if vector_128d.shape != (128,):
            return None, None, f"Error en dimensión del vector: {vector_128d.shape}"

        return vector_128d, box, "Rostro capturado y vectorizado con éxito."
