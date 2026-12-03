import tkinter as tk
from tkinter import ttk, simpledialog, messagebox, colorchooser
import threading
import time
import json
import os
import math

try:
    from supabase_sync import SupabaseSync
except ImportError:
    SupabaseSync = None

try:
    import numpy as np
    import cv2
    import mss
    HAS_VISION = True
except ImportError:
    HAS_VISION = False

try:
    from PIL import Image, ImageTk
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# ──────────────────────────────────────────────
# CONFIGURACIÓN POR DEFECTO (Mejor meter las coordenadas iniciales aquí, pero se puede poner en la propia aplicación)
# ──────────────────────────────────────────────
DEFAULT_CONFIG = {
    "geo_corners": {
        "NW": {"lat": 43.40, "lon": -3.10},
        "NE": {"lat": 43.40, "lon": -2.80},
        "SW": {"lat": 43.25, "lon": -3.10},
        "SE": {"lat": 43.25, "lon": -2.80},
    },
    "ais_color_hsv": {
        "hue_min": 0,   "hue_max": 180, #min=0, max=180 para color BLANCO
        "sat_min": 0,   "sat_max": 255, #min=0, max=255 para color BLANCO
        "val_min": 0, "val_max": 30, #min=220, max=255 para color BLANCO
    },
    "overlay_alpha": 0.0,
    "scan_interval_ms": 1500, #Se puede bajar a medio segundo dependiendo si duplica el rastro AIS
    "min_contour_area": 3,
    "max_contour_area": 400,
    "dilate_iterations": 1,
    "sim_window_title": "XVR OS 10.3",
    "map_image_path": "",
    "map_corners": {
        "NW": {"x": 100, "y": 100},
        "NE": {"x": 700, "y": 100},
        "SW": {"x": 100, "y": 500},
        "SE": {"x": 700, "y": 500},
    },
    "ships": {}
}


CONFIG_FILE = os.path.join(os.path.dirname(__file__), "ais_config.json")

# ──────────────────────────────────────────────
# UTILIDADES DE COORDENADAS
# ──────────────────────────────────────────────
def pixel_to_geo(px, py, screen_w, screen_h, corners):

    u = px / screen_w
    v = py / screen_h

    nw = corners["NW"]; ne = corners["NE"]
    sw = corners["SW"]; se = corners["SE"]

    lat = (nw["lat"] * (1-u) * (1-v) +
           ne["lat"] *    u  * (1-v) +
           sw["lat"] * (1-u) *    v  +
           se["lat"] *    u  *    v)

    lon = (nw["lon"] * (1-u) * (1-v) +
           ne["lon"] *    u  * (1-v) +
           sw["lon"] * (1-u) *    v  +
           se["lon"] *    u  *    v)

    return lat, lon

def pixel_to_image_xy(px, py, screen_w, screen_h, corners):
    """
    Igual que pixel_to_geo pero interpola hacia coordenadas (x, y) en píxeles
    de una imagen de fondo, usando las 4 esquinas NW/NE/SW/SE definidas por
    el usuario sobre esa imagen.
    """
    u = px / screen_w
    v = py / screen_h

    nw = corners["NW"]; ne = corners["NE"]
    sw = corners["SW"]; se = corners["SE"]

    x = (nw["x"] * (1-u) * (1-v) +
         ne["x"] *    u  * (1-v) +
         sw["x"] * (1-u) *    v  +
         se["x"] *    u  *    v)

    y = (nw["y"] * (1-u) * (1-v) +
         ne["y"] *    u  * (1-v) +
         sw["y"] * (1-u) *    v  +
         se["y"] *    u  *    v)

    return x, y


def inverse_bilinear_uv(x, y, corners):
    """
    Inversa de la interpolación bilineal anterior: dado un punto (x, y) sobre
    la imagen de fondo, devuelve (u, v) en [0, 1] — la posición relativa que
    tendría ese punto en la pantalla VIRTUAL del simulador. Con (u, v) se
    puede recuperar lat/lon reutilizando pixel_to_geo, igual que en modo
    simulador en vivo.

    Como las 4 esquinas pueden formar un cuadrilátero irregular (no solo un
    rectángulo), despejar (u, v) exige resolver una ecuación cuadrática
    (es el problema clásico de "inverse bilinear interpolation").
    """
    nw, ne, sw, se = corners["NW"], corners["NE"], corners["SW"], corners["SE"]

    a1, b1, c1 = nw["x"], ne["x"] - nw["x"], sw["x"] - nw["x"]
    d1 = se["x"] - ne["x"] - sw["x"] + nw["x"]
    a2, b2, c2 = nw["y"], ne["y"] - nw["y"], sw["y"] - nw["y"]
    d2 = se["y"] - ne["y"] - sw["y"] + nw["y"]

    X = x - a1
    Y = y - a2

    Aq = c2 * d1 - c1 * d2
    Bq = X * d2 - c1 * b2 - Y * d1 + c2 * b1
    Cq = X * b2 - Y * b1

    if abs(Aq) < 1e-9:
        # Cuadrilátero ~ paralelogramo (caso degenerado): ecuación lineal
        v = (-Cq / Bq) if abs(Bq) > 1e-9 else 0.0
    else:
        disc = max(Bq * Bq - 4 * Aq * Cq, 0.0)
        sqrt_disc = math.sqrt(disc)
        v1 = (-Bq + sqrt_disc) / (2 * Aq)
        v2 = (-Bq - sqrt_disc) / (2 * Aq)
        # De las dos raíces, la válida es la más cercana al rango [0,1]
        v = v1 if abs(v1 - 0.5) <= abs(v2 - 0.5) else v2

    denom = b1 + d1 * v
    u = (X - c1 * v) / denom if abs(denom) > 1e-9 else 0.0

    return u, v

    return x, y

def format_dms(deg, pos_label, neg_label):
    label = pos_label if deg >= 0 else neg_label
    deg = abs(deg)
    d = int(deg)
    m = (deg - d) * 60
    s = (m - int(m)) * 60
    return f"{d}°{int(m):02d}'{s:04.1f}\" {label}"

# ──────────────────────────────────────────────
# DETECTOR DE FLECHAS AIS
# ──────────────────────────────────────────────
class AISDetector:
    def __init__(self, config):
        self.config = config
        self.last_detections = []

    def _find_sim_hwnd(self):
        """Busca la ventana del simulador por título (búsqueda parcial, insensible a mayúsculas)."""
        import win32gui
        title = self.config.get("sim_window_title", "XVR OS 10.3").lower()
        found = []
        def _cb(hwnd, _):
            if win32gui.IsWindowVisible(hwnd):
                wt = win32gui.GetWindowText(hwnd).lower()
                if title in wt:
                    found.append(hwnd)
        win32gui.EnumWindows(_cb, None)
        return found[0] if found else None

    def capture_screen(self):
        """
        Captura el fotograma para detección usando PrintWindow sobre la ventana
        del simulador (título configurado en sim_window_title).
        PrintWindow renderiza solo esa ventana, sin el overlay encima,
        por lo que la opacidad del HUD no afecta en absoluto a la detección.
        Si la ventana no se encuentra, cae a mss como fallback que significa
        básicamente que captura la pantalla completa (incluye el overlay).
        """
        try:
            import win32gui
            hwnd = self._find_sim_hwnd()
            if hwnd:
                return self._capture_hwnd(hwnd)
            else:
                title = self.config.get("sim_window_title", "XVR OS 10.3")
                print(f"[Capture] Ventana '{title}' no encontrada, capturando la pantalla completa (el overlay también)")
        except ImportError:
            print("[Capture] pywin32 no disponible, capturando la pantalla completa (el overlay también)")
        except Exception as e:
            print(f"[Capture] PrintWindow falló ({e}), capturando la pantalla completa (el overlay también)")

        # Fallback: mss captura pantalla completa (incluye el overlay)
        with mss.mss() as sct:
            monitor = sct.monitors[1]
            img = sct.grab(monitor)
            frame = np.frombuffer(img.bgra, dtype=np.uint8)
            frame = frame.reshape((img.height, img.width, 4))
            return cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR), img.width, img.height

    def _capture_hwnd(self, hwnd):
        """
        Captura una ventana concreta con PrintWindow + PW_RENDERFULLCONTENT.
        No incluye ninguna ventana superpuesta (overlay, etc.).
        Requiere pywin32 (MIRAR README.md).
        """
        import win32gui, win32ui, win32con #De momento ignoramos los errores amarillos porque no sé porque me siguen saliendo
        from ctypes import windll

        left, top, right, bot = win32gui.GetWindowRect(hwnd)
        w = right - left
        h = bot - top
        if w <= 0 or h <= 0:
            raise ValueError(f"Ventana hwnd={hwnd} tiene tamaño inválido ({w}x{h})")

        hwnd_dc  = win32gui.GetWindowDC(hwnd)
        mfc_dc   = win32ui.CreateDCFromHandle(hwnd_dc)
        save_dc  = mfc_dc.CreateCompatibleDC()
        bmp      = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(mfc_dc, w, h)
        save_dc.SelectObject(bmp)

        # PW_RENDERFULLCONTENT=2 captura contenido acelerado por GPU (DirectX/OpenGL)
        PW_RENDERFULLCONTENT = 2
        windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), PW_RENDERFULLCONTENT)

        bmp_info = bmp.GetInfo()
        bmp_bits = bmp.GetBitmapBits(True)

        win32gui.DeleteObject(bmp.GetHandle())
        save_dc.DeleteDC()
        mfc_dc.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwnd_dc)

        img = np.frombuffer(bmp_bits, dtype=np.uint8)
        img = img.reshape((bmp_info["bmHeight"], bmp_info["bmWidth"], 4))
        return cv2.cvtColor(img, cv2.COLOR_BGRA2BGR), w, h

    def detect_ais_arrows(self):
        """Detecta flechas AIS por color HSV en la captura del simulador."""
        if not HAS_VISION:
            return []

        try:
            frame, w, h = self.capture_screen()
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)

            c = self.config["ais_color_hsv"]
            # Hue ya está en escala OpenCV 0-180, NO dividir por 2
            lower = np.array([c["hue_min"], c["sat_min"], c["val_min"]])
            upper = np.array([c["hue_max"], c["sat_max"], c["val_max"]])

            mask = cv2.inRange(hsv, lower, upper)

            # MORPH_CLOSE: rellena huecos pequeños dentro de un mismo blip
            kernel = np.ones((3, 3), np.uint8)
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

            # Dilatación: "engorda" cada blob un número de píxeles configurable.
            # Esto permite que un punto de color minúsculo (p.ej. un remolcador
            # a 2-3px) crezca lo suficiente para superar min_contour_area, sin
            # tener que bajar ese umbral global y arriesgarse a aceptar ruido
            # disperso de un único píxel suelto (que la dilatación no agrupa
            # con nada porque no tiene vecinos del mismo color cerca).
            
            dilate_iter = self.config.get("dilate_iterations", 0)
            if dilate_iter > 0:
                dilate_kernel = np.ones((3, 3), np.uint8)
                mask = cv2.dilate(mask, dilate_kernel, iterations=dilate_iter)

            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

            detections = []
            for cnt in contours:
                area = cv2.contourArea(cnt)
                if self.config["min_contour_area"] <= area <= self.config["max_contour_area"]:
                    M = cv2.moments(cnt)
                    if M["m00"] > 0:
                        cx = int(M["m10"] / M["m00"])
                        cy = int(M["m01"] / M["m00"])
                        detections.append({"px": cx, "py": cy, "screen_w": w, "screen_h": h})

            self.last_detections = detections
            return detections
        except Exception as e:
            print(f"[AISDetector] Error: {e}")
            return []


# ──────────────────────────────────────────────
# VENTANA DE CONFIGURACIÓN GEOGRÁFICA
# ──────────────────────────────────────────────
class GeoConfigWindow(tk.Toplevel):
    def __init__(self, parent, config, on_save):
        super().__init__(parent)
        self.title("Configurar Área Geográfica")
        self.resizable(False, False)
        self.on_save = on_save
        self.config_ref = config
        self.attributes("-topmost", True)

        self._build_ui()

    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}
        corners = self.config_ref["geo_corners"]

        tk.Label(self, text="Define las 4 esquinas del área visible",
                 font=("Consolas", 10, "bold"), fg="#00ffcc", bg="#1a1f2e").pack(pady=(10,4))

        self.configure(bg="#1a1f2e")

        frame = tk.Frame(self, bg="#1a1f2e")
        frame.pack(padx=16, pady=8)

        self.entries = {}
        labels = [("NW", 0, 0), ("NE", 0, 2), ("SW", 2, 0), ("SE", 2, 2)]

        for corner, row, col in labels:
            lf = tk.LabelFrame(frame, text=corner, font=("Consolas", 16, "bold"),
                               fg="#00ffcc", bg="#1a1f2e", bd=1, relief="groove")
            lf.grid(row=row, column=col, padx=10, pady=6, sticky="nsew")

            tk.Label(lf, text="Lat:", bg="#1a1f2e", fg="#aabbcc",
                     font=("Consolas", 16)).grid(row=0, column=0, **pad, sticky="e")
            lat_e = tk.Entry(lf, width=10, bg="#0d1117", fg="#00ffcc",
                             insertbackground="#00ffcc", font=("Consolas", 16),
                             relief="flat", bd=2)
            lat_e.insert(0, str(corners[corner]["lat"]))
            lat_e.grid(row=0, column=1, **pad)

            tk.Label(lf, text="Lon:", bg="#1a1f2e", fg="#aabbcc",
                     font=("Consolas", 16)).grid(row=1, column=0, **pad, sticky="e")
            lon_e = tk.Entry(lf, width=10, bg="#0d1117", fg="#00ffcc",
                             insertbackground="#00ffcc", font=("Consolas", 16),
                             relief="flat", bd=2)
            lon_e.insert(0, str(corners[corner]["lon"]))
            lon_e.grid(row=1, column=1, **pad)

            self.entries[corner] = {"lat": lat_e, "lon": lon_e}

        # ── Ajuste color AIS ──
        color_frame = tk.LabelFrame(self, text="Color AIS (HSV)", font=("Consolas", 16, "bold"),
                                    fg="#ff88ff", bg="#1a1f2e", bd=1, relief="groove")
        color_frame.pack(padx=16, pady=4, fill="x")

        c = self.config_ref["ais_color_hsv"]

        def hsv_field(label, key, row, col, color="#ff88ff"):
            tk.Label(color_frame, text=label, bg="#1a1f2e", fg="#aabbcc",
                     font=("Consolas", 16)).grid(row=row, column=col*2, **pad, sticky="e")
            e = tk.Entry(color_frame, width=6, bg="#0d1117", fg=color,
                         insertbackground=color, font=("Consolas", 16), relief="flat", bd=2)
            e.insert(0, str(c[key]))
            e.grid(row=row, column=col*2+1, **pad)
            return e

        self.hue_min = hsv_field("Hue min (0-180):", "hue_min", 0, 0)
        self.hue_max = hsv_field("Hue max (0-180):", "hue_max", 0, 1)
        self.sat_min = hsv_field("Sat min (0-255):", "sat_min", 1, 0, color="#88ccff")
        self.sat_max = hsv_field("Sat max (0-255):", "sat_max", 1, 1, color="#88ccff")
        self.val_min = hsv_field("Val min (0-255):", "val_min", 2, 0, color="#ffffff")
        self.val_max = hsv_field("Val max (0-255):", "val_max", 2, 1, color="#ffffff")

        tk.Label(color_frame,
                 text="Tip: para BLANCO → Hue 0-180, Sat baja (0-60), Val alto (220-255)\nTip: para NEGRO → Hue 0-180, Sat 0-255, Val bajo (0-35)",
                 bg="#1a1f2e", fg="#667788", font=("Consolas", 7), wraplength=320,
                 justify="left").grid(row=3, column=0, columnspan=4, padx=8, pady=(2, 6), sticky="w")

        # ── Sensibilidad de detección (tamaño mínimo / dilatación) ──
        sens_frame = tk.LabelFrame(self, text="Sensibilidad de detección", font=("Consolas", 16, "bold"),
                                   fg="#00ffcc", bg="#1a1f2e", bd=1, relief="groove")
        sens_frame.pack(padx=16, pady=4, fill="x")

        d = self.config_ref

        tk.Label(sens_frame, text="Área mín. contorno (px²):", bg="#1a1f2e", fg="#aabbcc",
                 font=("Consolas", 16)).grid(row=0, column=0, **pad, sticky="e")
        self.min_area = tk.Entry(sens_frame, width=6, bg="#0d1117", fg="#00ffcc",
                                 insertbackground="#00ffcc", font=("Consolas", 16), relief="flat", bd=2)
        self.min_area.insert(0, str(d.get("min_contour_area", 3)))
        self.min_area.grid(row=0, column=1, **pad)

        tk.Label(sens_frame, text="Dilatación (0-3):", bg="#1a1f2e", fg="#aabbcc",
                 font=("Consolas", 16)).grid(row=0, column=2, **pad, sticky="e")
        self.dilate_it = tk.Entry(sens_frame, width=6, bg="#0d1117", fg="#00ffcc",
                                  insertbackground="#00ffcc", font=("Consolas", 16), relief="flat", bd=2)
        self.dilate_it.insert(0, str(d.get("dilate_iterations", 1)))
        self.dilate_it.grid(row=0, column=3, **pad)

        tk.Label(sens_frame,
                 text="Sube 'Dilatación' si se escapan barcos pequeños (remolcadores).\n"
                      "Baja 'Área mínima' solo si lo anterior no es suficiente; valores\n"
                      "muy bajos sin dilatación pueden captar ruido como barcos falsos.",
                 bg="#1a1f2e", fg="#667788", font=("Consolas", 7), wraplength=320,
                 justify="left").grid(row=1, column=0, columnspan=4, padx=8, pady=(2, 6), sticky="w")

        # Botones
        btn_frame = tk.Frame(self, bg="#1a1f2e")
        btn_frame.pack(pady=10)

        tk.Button(btn_frame, text="✓ Guardar", command=self._save,
                  bg="#00aa66", fg="white", font=("Consolas", 16, "bold"),
                  relief="flat", padx=12, pady=4, cursor="hand2").pack(side="left", padx=8)
        tk.Button(btn_frame, text="✕ Cancelar", command=self.destroy,
                  bg="#883333", fg="white", font=("Consolas", 16),
                  relief="flat", padx=12, pady=4, cursor="hand2").pack(side="left", padx=8)

    def _save(self):
        try:
            for corner, widgets in self.entries.items():
                self.config_ref["geo_corners"][corner]["lat"] = float(widgets["lat"].get())
                self.config_ref["geo_corners"][corner]["lon"] = float(widgets["lon"].get())
            self.config_ref["ais_color_hsv"]["hue_min"] = int(self.hue_min.get())
            self.config_ref["ais_color_hsv"]["hue_max"] = int(self.hue_max.get())
            self.config_ref["ais_color_hsv"]["sat_min"] = int(self.sat_min.get())
            self.config_ref["ais_color_hsv"]["sat_max"] = int(self.sat_max.get())
            self.config_ref["ais_color_hsv"]["val_min"] = int(self.val_min.get())
            self.config_ref["ais_color_hsv"]["val_max"] = int(self.val_max.get())
            self.config_ref["min_contour_area"] = int(self.min_area.get())
            self.config_ref["dilate_iterations"] = int(self.dilate_it.get())
            self.on_save()
            self.destroy()
        except ValueError:
            messagebox.showerror("Error", "Introduce valores numéricos válidos.", parent=self)


# ──────────────────────────────────────────────
# VENTANA DE EDICIÓN DE BARCO
# ──────────────────────────────────────────────
class ShipEditWindow(tk.Toplevel):
    def __init__(self, parent, ship_id, ship_data, on_save, on_delete):
        super().__init__(parent)
        self.title(f"Barco — {ship_id}")
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self.configure(bg="#1a1f2e")
        self.ship_id = ship_id
        self.on_save = on_save
        self.on_delete = on_delete
        self._build(ship_data)

    def _build(self, data):
        pad = {"padx": 10, "pady": 5}

        tk.Label(self, text="📡 Datos del Barco AIS", font=("Consolas", 16, "bold"),
                 fg="#00ffcc", bg="#1a1f2e").pack(pady=(12, 6))

        fields_frame = tk.Frame(self, bg="#1a1f2e")
        fields_frame.pack(padx=20, pady=4)

        def row(label, key, default=""):
            tk.Label(fields_frame, text=label, bg="#1a1f2e", fg="#aabbcc",
                     font=("Consolas", 16), anchor="e", width=14).grid(
                row=len(self.entries), column=0, **pad, sticky="e")
            e = tk.Entry(fields_frame, width=20, bg="#0d1117", fg="#00ffcc",
                         insertbackground="#00ffcc", font=("Consolas", 16), relief="flat", bd=2)
            e.insert(0, str(data.get(key, default)))
            e.grid(row=len(self.entries), column=1, **pad)
            self.entries[key] = e

        self.entries = {}
        row("Nombre:", "name", "UNKNOWN")
        row("Organismo", "organismo", "UNKNOWN")
        row("Estado","estado","UNKNOWN")
        row("Tipo buque:", "tipo", "UNKNOWN")
        row("Ubicación", "ubicacion", "UNKNOWN")
        row("MMSI:", "mmsi", "000000000") 
        row("Notas:", "notes", "")

        # Color de la flecha
        self.ship_color = data.get("color") or ("#ffcc44" if data.get("manual") else "#ff88ff")
        color_row = tk.Frame(fields_frame, bg="#1a1f2e")
        color_row.grid(row=len(self.entries), column=0, columnspan=2, **pad, sticky="ew")
        tk.Label(color_row, text="Color flecha:", bg="#1a1f2e", fg="#aabbcc",
                 font=("Consolas", 16), anchor="e", width=14).pack(side="left")
        self.color_swatch = tk.Label(
            color_row, text="      ", bg=self.ship_color, relief="flat",
            width=8, cursor="hand2"
        )
        self.color_swatch.pack(side="left", padx=(6, 0))
        self.color_swatch.bind("<Button-1>", lambda e: self._pick_color())

        # Coordenadas (solo lectura)
        lat = data.get("lat", 0)
        lon = data.get("lon", 0)
        info_frame = tk.Frame(self, bg="#1a1f2e")
        info_frame.pack(padx=20, pady=2, fill="x")
        tk.Label(info_frame, text=f"Pos: {format_dms(lat,'N','S')}  {format_dms(lon,'E','W')}",
                 font=("Consolas", 16), fg="#5577aa", bg="#1a1f2e").pack()

        btn_frame = tk.Frame(self, bg="#1a1f2e")
        btn_frame.pack(pady=12)
        tk.Button(btn_frame, text="✓ Guardar", command=self._save,
                  bg="#00aa66", fg="white", font=("Consolas", 16, "bold"),
                  relief="flat", padx=10, pady=3, cursor="hand2").pack(side="left", padx=6)
        tk.Button(btn_frame, text="🗑 Eliminar", command=self._delete,
                  bg="#883333", fg="white", font=("Consolas", 16),
                  relief="flat", padx=10, pady=3, cursor="hand2").pack(side="left", padx=6)
        tk.Button(btn_frame, text="✕ Cerrar", command=self.destroy,
                  bg="#334455", fg="#aabbcc", font=("Consolas", 16),
                  relief="flat", padx=10, pady=3, cursor="hand2").pack(side="left", padx=6)

    def _pick_color(self):
        rgb, hexcode = colorchooser.askcolor(
            color=self.ship_color, title="Color de la flecha AIS", parent=self
        )
        if hexcode:
            self.ship_color = hexcode
            self.color_swatch.configure(bg=hexcode)

    def _save(self):
        updated = {k: e.get() for k, e in self.entries.items()}
        updated["color"] = self.ship_color
        self.on_save(self.ship_id, updated)
        self.destroy()

    def _delete(self):
        self.on_delete(self.ship_id)
        self.destroy()


# ──────────────────────────────────────────────
# APLICACIÓN PRINCIPAL — HUD OVERLAY
# ──────────────────────────────────────────────
class AISOverlay:
    def __init__(self):
        self.config = self._load_config()
        self.lock = threading.RLock()   # protege self.ships (hilos: escaneo, sincronización, Tk)
        self.sync = None
        self.ships = self.config.get("ships", {})
        numeric_ship_ids = [int(ship_id) for ship_id in self.ships if str(ship_id).isdigit()]
        try:
            configured_next_id = int(self.config.get("next_ship_id", 1))
        except (TypeError, ValueError):
            configured_next_id = 1
        self.next_ship_id = max(configured_next_id, max(numeric_ship_ids, default=0) + 1, 1)
        self.hovered_ship = None
        self.selected_ship = None
        self.ship_markers = {}   # ship_id → canvas_ids
        self.scan_active = True
        self.detector = AISDetector(self.config) if HAS_VISION else None
        self.click_through = False
        self.view_mode = "live"      # "live" = overlay transparente sobre el simulador
                                     # "map"  = imagen de fondo cargada con calibración propia
        self.map_photo = None         # referencia viva al PhotoImage (evita garbage collection)
        self.calibrating_map = False
        self.map_calib_points = []
        self.rendered_pos = {}        # ship_id -> (cx, cy) realmente dibujado en el canvas

        self._build_window()
        self._build_hud()
        self._start_scan_thread()
        self._poll_hotkey()  # Ctrl+Alt+T global para salir de click-through
        self._start_sync()

        self.root.mainloop()

    # ── CONFIG ──────────────────────────────────
    def _load_config(self):
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r") as f:
                    loaded = json.load(f)
                    # Merge con defaults
                    merged = dict(DEFAULT_CONFIG)
                    merged.update(loaded)
                    merged["geo_corners"] = loaded.get("geo_corners", DEFAULT_CONFIG["geo_corners"])
                    return merged
            except Exception:
                pass
        return dict(DEFAULT_CONFIG)

    def _save_config(self):
        with self.lock:
            self.config["ships"] = self.ships
            self.config["next_ship_id"] = self.next_ship_id
            with open(CONFIG_FILE, "w") as f:
                json.dump(self.config, f, indent=2)

    # ── VENTANA ──────────────────────────────────
    def _build_window(self):
        self.root = tk.Tk()
        self.root.title("AIS HUD Overlay")
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.85)
        self.root.configure(bg="#0a0e1a")

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry(f"{sw}x{sh}+0+0")
        self.root.overrideredirect(True)   # sin bordes

        self.screen_w = sw
        self.screen_h = sh

        # Click derecho en cualquier lugar abre el menú
        self.root.bind("<Button-3>", self._show_context_menu)
        self.root.bind("<Escape>", lambda e: self._quit())

        # NOTA: ya NO se usa SetWindowDisplayAffinity/WDA_EXCLUDEFROMCAPTURE.
        # Combinado con WS_EX_LAYERED (transparencia) hacía que la ventana
        # también se volviera invisible para el usuario, no solo para la
        # captura. Además ya no hace falta: la detección captura la ventana
        # del simulador directamente con PrintWindow, no el escritorio.

    def _get_top_hwnd(self):
        """
        Tkinter en Windows usa dos HWNDs anidados por cada ventana: un
        wrapper de nivel superior (el que gestiona el sistema, con los
        estilos WS_EX_*) y un frame hijo interno donde van los widgets.
        winfo_id() devuelve el hijo interno; para cambios de estilo a nivel
        de ventana (click-through, exclusión de capturas) hace falta el
        wrapper de verdad, que se obtiene subiendo con GetParent().
        """
        import win32gui
        child_hwnd = self.root.winfo_id()
        parent_hwnd = win32gui.GetParent(child_hwnd)
        return parent_hwnd if parent_hwnd else child_hwnd

    def _build_hud(self):
        # Canvas principal — cubre toda la pantalla
        self.canvas = tk.Canvas(
            self.root,
            width=self.screen_w,
            height=self.screen_h,
            bg="#0a0e1a",
            highlightthickness=0,
            cursor="crosshair"
        )
        self.canvas.pack(fill="both", expand=True)

        # Fondo semitransparente muy oscuro — la transparencia real viene de alpha de la ventana
        # Hacemos el canvas bg casi transparente visualmente con alpha de ventana baja

        # ── Barra de estado superior ──
        self._draw_top_bar()

        # ── Indicador de coordenadas del cursor ──
        self.coord_text = self.canvas.create_text(
            self.screen_w // 2.1, 15,
            text="", font=("Consolas", 20), fill="#00ffcc",
            anchor="center", tags="hud_static",
        )

        # ── Bind eventos ──
        self.canvas.bind("<Motion>", self._on_mouse_move)
        self.canvas.bind("<Button-1>", self._on_left_click)
        self.canvas.bind("<Button-3>", self._show_context_menu)

        # Transparencia — solo bordes del HUD, no fondo sólido
        self.root.attributes("-alpha", 0.82)

    def _draw_top_bar(self):
        """Barra superior con título y controles."""
        bar_h = 28
        self.canvas.create_rectangle(
            0, 0, self.screen_w, bar_h,
            fill="#0d1a2e", outline="#00ffcc", width=1,
            tags="hud_static"
        )
        # Loguito de la app
        self.canvas.create_text(
            14, bar_h // 2,
            text="◈ AIS HUD OVERLAY",
            font=("Consolas", 10, "bold"),
            fill="#00ffcc", anchor="w", tags="hud_static"
        )
        # Botón salir
        self._btn_quit = self.canvas.create_text(
            self.screen_w - 16, bar_h // 2,
            text="[ESC para salir]",
            font=("Consolas", 8), fill="#556677", anchor="e", tags="hud_static"
        )

    # ── MOVIMIENTO DEL RATÓN → COORDENADAS ──────
    def _on_mouse_move(self, event):
        if self.view_mode == "map":
            corners = self.config.get("map_corners")
            if corners:
                # Invertimos la posición sobre la imagen a la posición virtual
                # que tendría en la pantalla del simulador, y de ahí sacamos
                # lat/lon igual que en modo simulador (mismo formato).
                u, v = inverse_bilinear_uv(event.x, event.y, corners)
                u = min(max(u, 0.0), 1.0)
                v = min(max(v, 0.0), 1.0)
                sim_px = u * self.screen_w
                sim_py = v * self.screen_h
                lat, lon = pixel_to_geo(
                    sim_px, sim_py,
                    self.screen_w, self.screen_h,
                    self.config["geo_corners"]
                )
                lat_str = format_dms(lat, "N", "S")
                lon_str = format_dms(lon, "E", "W")
                self.canvas.itemconfig(
                    self.coord_text,
                    text=f"⊕  {lat_str}  |  {lon_str}"
                )
            else:
                # Aún sin calibrar las 4 esquinas: no hay forma de saber a
                # qué lat/lon corresponde cada punto de la imagen todavía.
                self.canvas.itemconfig(
                    self.coord_text,
                    text=f"🗺  Sin calibrar — X: {event.x}px  Y: {event.y}px"
                )
            return

        lat, lon = pixel_to_geo(
            event.x, event.y,
            self.screen_w, self.screen_h,
            self.config["geo_corners"]
        )
        lat_str = format_dms(lat, "N", "S")
        lon_str = format_dms(lon, "E", "W")
        self.canvas.itemconfig(
            self.coord_text,
            text=f"⊕  {lat_str}  |  {lon_str}"
        )

    # ── CLICK IZQUIERDO → SELECCIONAR BARCO ─────
    def _on_left_click(self, event):
        if self.calibrating_map:
            self._on_map_calibration_click(event.x, event.y)
            return
        clicked_ship = self._find_nearest_ship(event.x, event.y, threshold=20)
        if clicked_ship:
            self._open_ship_editor(clicked_ship)
        else:
            # Click en vacío → crear barco manual en esa posición
            # self._create_ship_at(event.x, event.y)
            pass

    def _find_nearest_ship(self, mx, my, threshold=20):
        """
        Compara contra la posición REALMENTE dibujada en pantalla
        (self.rendered_pos), no contra data['px']/data['py'] directamente.
        Así funciona tanto en modo simulador (en vivo) como en modo mapa,
        donde los barcos se dibujan en coordenadas mapeadas a la imagen.
        """
        best_id = None
        best_dist = threshold + 1
        for ship_id, (px, py) in self.rendered_pos.items():
            dist = math.hypot(mx - px, my - py)
            if dist < best_dist:
                best_dist = dist
                best_id = ship_id
        return best_id

    #Descomentar esta función para permitir crear barcos manualmente con click izquierdo en el overlay 
    #Tmbién hay que descomentar la llamada a esta función en _on_left_click y quitar el pass 
    #def _create_ship_at(self, px, py):
    #    lat, lon = pixel_to_geo(px, py, self.screen_w, self.screen_h, self.config["geo_corners"])
    #    ship_id = f"MANUAL_{int(time.time())}"
    #    self.ships[ship_id] = {
    #        "px": px, "py": py,
    #        "lat": lat, "lon": lon,
    #        "mmsi": "000000000",
    #        "name": "NUEVO BARCO",
    #        "organismo": "UNKNOWN",
    #        "estado": "UNKNOWN",
    #        "ubicacion": "UNKNOWN",
    #        "ship_type": "Unknown",
    #        "notes": "",
    #        "manual": True
    #    }
    #    self._redraw_ships()
    #    self._open_ship_editor(ship_id)

    # ── BARCOS ───────────────────────────────────
    def _open_ship_editor(self, ship_id):
        if ship_id not in self.ships:
            return
        ShipEditWindow(
            self.root, ship_id, self.ships[ship_id],
            on_save=self._on_ship_save,
            on_delete=self._on_ship_delete
        )

    def _on_ship_save(self, ship_id, updated):
        with self.lock:
            if ship_id not in self.ships:
                return
            self.ships[ship_id].update(updated)
            self.ships[ship_id]["meta_dirty"] = True   # pendiente de subir a Supabase
        self._redraw_ships()
        self._save_config()

    def _on_ship_delete(self, ship_id):
        with self.lock:
            if ship_id not in self.ships:
                return
            del self.ships[ship_id]    # la sincronización lo borrará también en remoto
        self._redraw_ships()
        self._save_config()

    def _redraw_ships(self):
        self.canvas.delete("ship_marker")
        self.ship_markers.clear()
        self.rendered_pos = {}

        use_map = (self.view_mode == "map")
        corners = self.config.get("map_corners") if use_map else None

        with self.lock:
            snapshot = {k: dict(v) for k, v in self.ships.items() if not v.get("lost")}

        for ship_id, data in snapshot.items():
            raw_px = data.get("px", 0)
            raw_py = data.get("py", 0)

            if use_map and corners:
                px, py = pixel_to_image_xy(raw_px, raw_py, self.screen_w, self.screen_h, corners)
            else:
                px, py = raw_px, raw_py

            self.rendered_pos[ship_id] = (px, py)

            name = data.get("name", "?")
            mmsi = data.get("mmsi", "?")
            is_manual = data.get("manual", False)

            color = data.get("color") or ("#ff88ff" if not is_manual else "#ffcc44") #Aquí el is_manual solo funciona descomentando la función _create_ship_at y la llamada a ella en _on_left_click
            selected = (ship_id == self.selected_ship)

            ids = []

            # Círculo de selección si está seleccionado
            if selected:
                ids.append(self.canvas.create_oval(
                    px - 18, py - 18, px + 18, py + 18,
                    outline="#00ffcc", width=1.5, dash=(4, 3),
                    tags="ship_marker"
                ))

            # Flecha AIS (triángulo orientado según rumbo)
            heading = data.get("heading_rad", 0.0)
            arrow = self._draw_ais_arrow(px, py, color, heading_rad=heading)
            ids.extend(arrow)

            # Etiqueta del nombre y del MMSI
            label_id = self.canvas.create_text(
                px + 14, py - 10,
                text=f"{name}\n{mmsi}",
                font=("Consolas", 16), fill=color,
                anchor="w", tags="ship_marker"
            )
            ids.append(label_id)

            # Línea de referencia (Esto a lo mejor lo quito)
            #ids.append(self.canvas.create_line(
            #   px, py, px + 14, py - 10,
            #   fill=color, width=1, tags="ship_marker"
            #)) 

            self.ship_markers[ship_id] = ids

    def _draw_ais_arrow(self, cx, cy, color, size=20, heading_rad=0.0):
        """
        Dibuja un triángulo de flecha AIS orientado según el rumbo del barco.
        heading_rad=0 → norte (punta arriba). Aumenta en sentido horario.
        """
        # Forma base del triángulo (apuntando hacia arriba = norte)
        raw_pts = [
            (0,            -size),           # punta
            (-size * 0.6,  size * 0.5),      # esquina trasera izquierda
            (0,            size * 0.15),     # entrante central trasero
            ( size * 0.6,  size * 0.5),      # esquina trasera derecha
        ]
        cos_a = math.cos(heading_rad)
        sin_a = math.sin(heading_rad)
        pts = []
        for rx, ry in raw_pts:
            # Rotación 2D alrededor del centro
            nx = rx * cos_a - ry * sin_a
            ny = rx * sin_a + ry * cos_a
            pts.extend([cx + nx, cy + ny])

        return [self.canvas.create_polygon(
            pts, fill=color, outline="#ffffff", width=0.5,
            tags="ship_marker"
        )]

    # ── HILO DE ESCANEO ──────────────────────────
    def _start_scan_thread(self):
        if not HAS_VISION:
            self.root.after(500, self._update_no_vision_status)
            return
        self.scan_thread = threading.Thread(target=self._scan_loop, daemon=True)
        self.scan_thread.start()
        self._poll_scan_results()

    def _update_no_vision_status(self):
        self.canvas.itemconfig(
            self.scan_status_text,
            text="⚠ Sin visión (instala opencv+mss mirar README.md)",
            fill="#ffaa00"
        )

    def _scan_loop(self):
        while self.scan_active:
            detections = self.detector.detect_ais_arrows()
            self._merge_detections(detections)
            time.sleep(self.config["scan_interval_ms"] / 1000.0)

    def _merge_detections(self, detections):
        with self.lock:
            self._merge_detections_locked(detections)

    def _merge_detections_locked(self, detections):
        """
        Fusiona detecciones nuevas con barcos existentes. 

        Básicamente hace que en cuanto detecta varios
        pixeles juntos de un color de flecha AIS pinte solo un barco en vez de 800.

        - Barcos manuales nunca se borran pero actualmente la función está comentada.
        - Barcos auto-detectados que no aparecen en STALENESS_SCANS escaneos se eliminan.
        - Barcos cercanos (< PROXIMITY_PX) se actualizan en vez de duplicarse.
        """
        PROXIMITY_PX = 30   # distancia máxima para considerar "mismo barco", que son 30 pixeles juntos
        STALENESS_SCANS = 5  # escaneos sin ver el barco antes de borrarlo

        now = time.time()

        # Incrementar contador de "no visto" en todos los barcos auto-detectados
        for ship_id, data in list(self.ships.items()):
            if not data.get("manual", False):
                data.setdefault("unseen_count", 0)
                data["unseen_count"] += 1

        # Procesar cada detección nueva
        for det in detections:
            px, py = det["px"], det["py"]

            # Buscar barco auto-detectado cercano existente
            nearest_id = None
            nearest_dist = PROXIMITY_PX + 1
            for ship_id, data in self.ships.items():
                if data.get("manual", False):
                    continue
                dist = math.hypot(px - data["px"], py - data["py"])
                if dist < nearest_dist:
                    nearest_dist = dist
                    nearest_id = ship_id

            lat, lon = pixel_to_geo(px, py, det["screen_w"], det["screen_h"],
                                    self.config["geo_corners"])

            if nearest_id:
                # Calcular heading a partir del desplazamiento (solo si hay movimiento real)
                old_px = self.ships[nearest_id]["px"]
                old_py = self.ships[nearest_id]["py"]
                dx = px - old_px
                dy = py - old_py
                if math.hypot(dx, dy) > 2:
                    # atan2(dx, -dy): norte = arriba en pantalla (y decrece)
                    self.ships[nearest_id]["heading_rad"] = math.atan2(dx, -dy)

                # Actualizar posición del barco existente
                self.ships[nearest_id]["px"] = px
                self.ships[nearest_id]["py"] = py
                self.ships[nearest_id]["lat"] = lat
                self.ships[nearest_id]["lon"] = lon
                self.ships[nearest_id]["unseen_count"] = 0
                self.ships[nearest_id]["lost"] = False
            else:
                # Crear barco nuevo 
                ship_id = str(self.next_ship_id) # El ID ahora empieza en 1 y va sumando 
                self.next_ship_id += 1
                self.ships[ship_id] = {
                    "px": px, "py": py,
                    "lat": lat, "lon": lon,
                    "organismo": "UNKNOWN",
                    "estado": "UNKNOWN",
                    "ubicacion": "UNKNOWN",
                    "mmsi": "000000000",
                    "name": "UNKNOWN",
                    "tipo": "Unknown",
                    "notes": "",
                    "manual": False,
                    "unseen_count": 0,
                }

        # Eliminar barcos auto-detectados que llevan demasiado sin verse
        # Sin nombre → se borra. Con nombre → se conserva marcado como "perdido"
        # (no se dibuja) y se reengancha si reaparece cerca de su última posición.
        stale_ids = []
        for sid, data in list(self.ships.items()):
            if data.get("manual", False) or data.get("unseen_count", 0) < STALENESS_SCANS:
                continue
            if data.get("name", "UNKNOWN") not in ("", "UNKNOWN"):
                data["lost"] = True
            else:
                stale_ids.append(sid)
        for sid in stale_ids:
            del self.ships[sid]

        if detections or stale_ids:
            self._save_config()

    def _poll_scan_results(self):
        """Actualiza el canvas desde el hilo principal."""
        self._redraw_ships()
        self.root.after(self.config["scan_interval_ms"], self._poll_scan_results)

    # ── MENÚ CONTEXTUAL ──────────────────────────
    def _enable_click_through(self):
        """
        Hace que el overlay sea invisible al ratón (los clics pasan a la
        ventana de debajo), igual que la opción 'Transparent to Mouse' de
        PureRef. Como el menú contextual ya no será accesible con clic
        derecho, usa Ctrl+Alt+T para volver a activar la interacción.
        """
        try:
            import win32gui, win32con
            hwnd = self._get_top_hwnd()
            styles = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            win32gui.SetWindowLong(
                hwnd, win32con.GWL_EXSTYLE,
                styles | win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT
            )
            self.click_through = True
            print("[Overlay] Click-through ACTIVADO. Pulsa Ctrl+Alt+T para desactivarlo.")
        except Exception as e:
            print(f"[Overlay] No se pudo activar click-through: {e}")
 
    def _disable_click_through(self):
        """Restaura la interacción normal del ratón con el overlay."""
        try:
            import win32gui, win32con
            hwnd = self._get_top_hwnd()
            styles = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            win32gui.SetWindowLong(
                hwnd, win32con.GWL_EXSTYLE,
                styles & ~win32con.WS_EX_TRANSPARENT
            )
            self.click_through = False
            print("[Overlay] Click-through DESACTIVADO.")
        except Exception as e:
            print(f"[Overlay] No se pudo desactivar click-through: {e}")
 
    def _poll_hotkey(self):
        """
        Sondea Ctrl+Alt+T cada 150ms con GetAsyncKeyState. Funciona aunque el
        overlay esté en modo click-through y no pueda recibir foco/eventos
        normales de teclado de Tkinter, porque consulta el estado global del
        teclado a nivel de sistema.
        """
        try:
            import ctypes
            VK_CONTROL, VK_MENU, VK_T = 0x11, 0x12, 0x54
            user32 = ctypes.windll.user32
            ctrl_down = user32.GetAsyncKeyState(VK_CONTROL) & 0x8000
            alt_down  = user32.GetAsyncKeyState(VK_MENU) & 0x8000
            t_down    = user32.GetAsyncKeyState(VK_T) & 0x8000
 
            if ctrl_down and alt_down and t_down:
                if self.click_through:
                    self._disable_click_through()
                else:
                    self._enable_click_through()
                # Pequeña espera para no disparar el toggle varias veces
                self.root.after(400, self._poll_hotkey)
                return
        except Exception:
            pass
 
        self.root.after(150, self._poll_hotkey)
 
    def _show_context_menu(self, event):
        menu = tk.Menu(self.root, tearoff=0, bg="#1a1f2e", fg="#00ffcc",
                       activebackground="#00aa66", activeforeground="white",
                       font=("Consolas", 16), relief="flat", bd=1)
        menu.add_command(label="⚙  Configurar área geográfica", command=self._open_geo_config)
        menu.add_separator()
        menu.add_command(label="🚢 Limpiar barcos auto-detectados", command=self._clear_auto_ships)
        menu.add_command(label="🗑  Limpiar TODOS los barcos", command=self._clear_all_ships)
        menu.add_separator()

        # Ajuste de transparencia
        alpha_menu = tk.Menu(menu, tearoff=0, bg="#1a1f2e", fg="#aabbcc",
                             font=("Consolas", 16))
        for alpha in [0.1, 0.25, 0.3, 0.4, 0.5, 0.60, 0.75, 0.80, 0.90, 1]: #Aquí se mete el valor que se quiera para cambiar la transparencia (valores de 0 a 1).
            alpha_menu.add_command(
                label=f"{int(alpha*100)}%",
                command=lambda a=alpha: self.root.attributes("-alpha", a)
            )
        menu.add_cascade(label="💧 Transparencia overlay", menu=alpha_menu)
        menu.add_separator()

        # Submenú de mapa, integrado en la misma ventana
        map_menu = tk.Menu(menu, tearoff=0, bg="#1a1f2e", fg="#aabbcc", font=("Consolas", 16))
        map_menu.add_command(label="📂 Cargar imagen de mapa...", command=self._choose_map_image)
        map_menu.add_command(label="🎯 Calibrar 4 esquinas del mapa", command=self._start_map_calibration)
        if self.view_mode == "map":
            map_menu.add_command(label="📡 Volver a modo simulador (en vivo)", command=self._switch_to_live_mode)
        else:
            map_menu.add_command(label="🗺  Ver modo mapa", command=self._switch_to_map_mode)
        menu.add_cascade(label="🗺  Mapa de fondo", menu=map_menu)

        menu.add_separator()
        menu.add_command(
            label="🖱  Transparente al ratón (click-through)",
            command=self._enable_click_through
        )
        menu.add_separator()
        menu.add_command(label="✕  Salir (ESC)", command=self._quit)
 
        menu.tk_popup(event.x_root, event.y_root)

    # ── MODO MAPA (integrado en la misma ventana) ─────
    def _choose_map_image(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="Selecciona la imagen de fondo",
            filetypes=[("Imágenes", "*.png *.jpg *.jpeg *.bmp"), ("Todos", "*.*")]
        )
        if not path:
            return
        if not HAS_PIL:
            messagebox.showerror(
                "Falta Pillow",
                "Necesitas instalar Pillow para usar imágenes de fondo:\n\npip install pillow"
            )
            return
        try:
            img = Image.open(path).resize((self.screen_w, self.screen_h))
            self.map_photo = ImageTk.PhotoImage(img)
            self.config["map_image_path"] = path
            self._save_config()
            self._switch_to_map_mode()
        except Exception as e:
            messagebox.showerror("Error", f"No se pudo cargar la imagen:\n{e}")

    def _switch_to_map_mode(self):
        if self.map_photo is None:
            path = self.config.get("map_image_path", "")
            if path and os.path.exists(path) and HAS_PIL:
                try:
                    img = Image.open(path).resize((self.screen_w, self.screen_h))
                    self.map_photo = ImageTk.PhotoImage(img)
                except Exception as e:
                    messagebox.showwarning("Sin imagen", f"No se pudo cargar la imagen guardada:\n{e}")
                    return
            else:
                messagebox.showwarning("Sin imagen", "Primero carga una imagen de mapa.")
                return
        self.view_mode = "map"
        self._render_map_background()
        self._redraw_ships()

    def _switch_to_live_mode(self):
        self.view_mode = "live"
        self.canvas.delete("map_bg")
        self._redraw_ships()

    def _render_map_background(self):
        self.canvas.delete("map_bg")
        if self.view_mode == "map" and self.map_photo is not None:
            img_id = self.canvas.create_image(0, 0, anchor="nw", image=self.map_photo, tags="map_bg")
            self.canvas.tag_lower(img_id)  # detrás de barcos y barra superior

    def _start_map_calibration(self):
        if self.view_mode != "map":
            messagebox.showinfo("Modo mapa", "Activa primero el modo mapa para calibrar sus esquinas.")
            return
        self.calibrating_map = True
        self.map_calib_points = []
        self.canvas.delete("map_calib_marker")
        self.canvas.itemconfig(
            self.coord_text,
            text="🎯 Calibrando: clic en NW → NE → SW → SE"
        )

    def _on_map_calibration_click(self, x, y):
        labels = ["NW", "NE", "SW", "SE"]
        self.map_calib_points.append((x, y))
        idx = len(self.map_calib_points)

        self.canvas.create_oval(
            x - 5, y - 5, x + 5, y + 5,
            outline="#ffcc44", width=2, tags="map_calib_marker"
        )
        self.canvas.create_text(
            x + 8, y - 8, text=labels[idx - 1], fill="#ffcc44",
            font=("Consolas", 16, "bold"), anchor="w", tags="map_calib_marker"
        )

        if idx < 4:
            self.canvas.itemconfig(
                self.coord_text,
                text=f"🎯 Calibrando: clic en {labels[idx]} ({idx+1}/4)"
            )
        else:
            corners = {}
            for label, (cx, cy) in zip(labels, self.map_calib_points):
                corners[label] = {"x": cx, "y": cy}
            self.config["map_corners"] = corners
            self._save_config()

            self.calibrating_map = False
            self.map_calib_points = []
            self.canvas.delete("map_calib_marker")
            self.canvas.itemconfig(self.coord_text, text="✓ Zona del mapa calibrada")
            self._redraw_ships()

    def _open_geo_config(self):
        GeoConfigWindow(self.root, self.config, on_save=self._save_config)

    def _clear_auto_ships(self):
        with self.lock:
            self.ships = {k: v for k, v in self.ships.items() if v.get("manual", False)}
        self._redraw_ships()
        self._save_config()

    def _clear_all_ships(self):
        self.ships.clear()
        self._redraw_ships()
        self._save_config()

    def _start_sync(self):
        """Sincronización opcional con Supabase (si existe supabase_config.json)."""
        cfg_path = os.path.join(os.path.dirname(__file__), "supabase_config.json")
        if SupabaseSync is None or not os.path.exists(cfg_path):
            return
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            self.sync = SupabaseSync(self, cfg)
            self.sync.start()
        except Exception as e:
            print(f"[sync] desactivada: {e}")

    def _quit(self):
        if self.sync:
            self.sync.stop()
        self.scan_active = False
        self._save_config()
        self.root.destroy()


# ──────────────────────────────────────────────
if __name__ == "__main__":
    AISOverlay()