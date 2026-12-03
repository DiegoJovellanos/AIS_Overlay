@echo off
title AIS HUD Overlay
echo.
echo     AIS HUD Overlay - Iniciando...    
echo.

REM Verificar Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python no encontrado. Instala Python 3.9 o superior.
    pause
    exit /b 1
)

REM Instalar dependencias si no están
echo [*] Verificando dependencias...
pip install opencv-python numpy mss --quiet

echo [*] Lanzando overlay...
echo     Usa clic derecho para el menu, ESC para salir.
echo.
python ais_overlay.py

pause
