# ◈ AIS HUD Overlay

Overlay de escritorio para Windows que simula una capa AIS. Funciona como un HUD semitransparente siempre encima (always-on-top).

---

## Instalación rápida (IMPORTANTE hacer instalación parte de la manual también)

1. Instala **Python 3.9+** desde https://python.org (marca "Add to PATH")
2. Coloca esta carpeta en cualquier directorio
3. Haz doble clic en **`iniciar_ais_hud.bat`**

O manualmente:
```
winget install -e --id Python.Python.3.12 --> Esta es para instalar python si el equipo no lo tiene
py -m ensurepip --upgrade ---> Este es para instalar "pip" por si aca no viene incluido.
pip install opencv-python numpy mss
NECESARIO --> pip install pillow
NECESARIO TAMBIÉN PARA CAPTURAR LA VENTANA --> pip install pywin32
```

---

## Uso

| Acción | Resultado |
|--------|-----------|
| Mover el ratón | Muestra coordenadas lat/lon en tiempo real en la barra superior |
| Clic izquierdo en flecha AIS | Abre editor de barco (MMSI, nombre, tipo) |
| Clic izquierdo en vacío | Crea un barco manual en esa posición (ESTA FUNCIÓN NO ESTÁ DISPONIBLE PORQUE ESTÁ COMENTADA)|
| Clic derecho | Menú contextual (configuración, transparencia, cargar imagen, salir) |
| ESC | Cierra el overlay |

---

## Configurar el área geográfica

Clic derecho → **"Configurar área geográfica"**

Introduce las coordenadas reales de las **4 esquinas de tu pantalla**:

```
NW ──────────── NE
│                │
│   Área visible │
│                │
SW ──────────── SE
```

Ejemplo para la Bahía de Vizkaia:
- NW: 43.40°N, 3.10°W
- NE: 43.40°N, 2.80°W
- SW: 43.25°N, 3.10°W
- SE: 43.25°N, 2.80°W

---

## Detección automática de flechas AIS

La aplicación captura la pantalla cada 1.5 segundos y detecta objetos del
**color amarillo/dorado**, pintándoles una flecha encima de color configurable.

Si las flechas de tu simulador tienen un color diferente, ajústalo en:
Clic derecho → Configurar área → sección "Color AIS (HSV Hue)"

Para convertir un color RGB a HSV Hue (escala 0–180 de OpenCV):
- Magenta puro (#FF00FF) → Hue ≈ 150
- Rosa (#FF88FF) → Hue ≈ 150–155
- Cian (#00FFCC) → Hue ≈ 85–90

---

## Archivos

| Archivo | Descripción |
|---------|-------------|
| `ais_overlay.py` | Aplicación principal |
| `ais_config.json` | Configuración y barcos guardados (se genera automáticamente) |
| `requirements.txt` | Dependencias Python |
| `iniciar_ais_hud.bat` | Lanzador Windows |

---

## Modo sin visión por computador

Si no instalas `opencv-python` y `mss`, la aplicación funciona igualmente
pero sin detección automática. Puedes colocar barcos manualmente con clic izquierdo.

---

## Notas técnicas

- La ventana usa `overrideredirect(True)` para eliminar los bordes del sistema operativo.
- La transparencia se controla con `attributes("-alpha", 0.82)`.
- Las coordenadas se calculan con **interpolación bilineal** de las 4 esquinas,
  lo que permite compensar mapas ligeramente distorsionados o rotados.
- Los datos de barcos se persisten en `ais_config.json` entre sesiones, se pueden borrar pero
  tiene que ser manualmente entrando al script, al menos de momento.
