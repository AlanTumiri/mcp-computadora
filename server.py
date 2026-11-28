#!/usr/bin/env python3
"""
Servidor MCP "computadora" - deja que un asistente de IA vea y controle tu PC
con Windows (pantalla, mouse, teclado). Funciona con cualquier cliente MCP
(Antigravity, OpenCode, Claude Desktop, Cursor...).

Novedades v2:
  - Cada accion devuelve sola una captura (menos idas y vueltas).
  - Capturas en JPEG (mucho mas livianas que PNG).
  - batch: varias acciones en una sola llamada.
  - zoom: acerca una region para leer letra chica.
  - wait_until_stable: espera a que la pantalla deje de cambiar.
  - list_controls / click_control: clic por nombre de control (UI Automation).
  - Borde fino de color alrededor de la pantalla mientras se controla
    (azul = actuando, rojo = en pausa). Se apaga solo.
  - Freno de emergencia: Ctrl+Alt+F12 pausa / reanuda todas las acciones.

Variables de entorno opcionales:
  CU_MAX_WIDTH     ancho maximo de la captura (def. 1366)
  CU_JPEG_QUALITY  calidad JPEG 30-95 (def. 70)
  CU_MONITOR       monitor a capturar (def. 1)
  CU_OVERLAY       "0" desactiva el borde indicador
  CU_READONLY      "1" = solo mirar, no actuar

Prueba rapida sin Gemini:  python server.py --selftest
"""

import ctypes
import io
import os
import subprocess
import sys
import threading
import time

# --- DPI awareness: antes de usar pyautogui/mss/tkinter -------------------
if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

import mss
import pyautogui
import pyperclip
from PIL import Image as PILImage, ImageChops, ImageStat

# El SDK de MCP cambio de nombre en 2.0 (FastMCP -> MCPServer).
try:
    from mcp.server.mcpserver import MCPServer as _MCPServer, Image
except ImportError:  # mcp < 2.0
    from mcp.server.fastmcp import FastMCP as _MCPServer, Image

try:
    import pygetwindow as gw
except Exception:
    gw = None

_MSS = getattr(mss, "MSS", None) or mss.mss  # mss.mss quedo obsoleto en versiones nuevas

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.03

MAX_WIDTH = int(os.environ.get("CU_MAX_WIDTH", "1366"))
JPEG_Q = max(30, min(95, int(os.environ.get("CU_JPEG_QUALITY", "70"))))
MONITOR = int(os.environ.get("CU_MONITOR", "1"))
READONLY = os.environ.get("CU_READONLY", "") == "1"
SETTLE = 0.35  # segundos de espera antes de la captura posterior a una accion

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SHOT_DIR = os.path.join(BASE_DIR, "capturas")
try:
    os.makedirs(SHOT_DIR, exist_ok=True)
except Exception:
    pass
SHOT_PATH = os.path.join(SHOT_DIR, "pantalla.jpg")

mcp = _MCPServer("computadora")

PAUSED = False
BLOQUEADO = (
    "BLOQUEADO: el servidor esta en modo solo-lectura (CU_READONLY=1). "
    "No se ejecuto ninguna accion. Para habilitar el control, quita esa "
    "variable del bloque env del mcp_config.json y reinicia Antigravity."
)
PAUSA = (
    "PAUSADO: el usuario freno el control con Ctrl+Alt+F12. No se ejecuto "
    "nada. Avisale al usuario y espera a que reanude con el mismo atajo; "
    "no insistas."
)

# Escala de la ultima captura: coords_imagen * _scale = coords_reales
_scale = None
_offset = (0, 0)


def _monitor():
    with _MSS() as sct:
        mons = sct.monitors
        idx = MONITOR if 0 < MONITOR < len(mons) else 1
        return dict(mons[idx])


def _compute_scale(real_w, mon):
    global _scale, _offset
    _scale = real_w / float(MAX_WIDTH) if real_w > MAX_WIDTH else 1.0
    _offset = (mon["left"], mon["top"])


def _ensure_scale():
    if _scale is None:
        mon = _monitor()
        _compute_scale(mon["width"], mon)


def _to_real(x, y):
    """Coordenadas del screenshot -> coordenadas reales de pantalla."""
    _ensure_scale()
    return (int(round(x * _scale)) + _offset[0],
            int(round(y * _scale)) + _offset[1])


def _to_shot(rx, ry):
    """Coordenadas reales de pantalla -> coordenadas del screenshot."""
    _ensure_scale()
    return (int(round((rx - _offset[0]) / _scale)),
            int(round((ry - _offset[1]) / _scale)))


# ------------------------------------------------------------ indicador


class Overlay:
    """Borde fino alrededor de la pantalla. No bloquea clics."""

    COLOR = "#3B82F6"        # azul: Gemini esta actuando
    COLOR_PAUSA = "#E5484D"  # rojo: en pausa
    IDLE = 2.5               # segundos sin actividad antes de apagarse

    def __init__(self):
        self.enabled = (os.environ.get("CU_OVERLAY", "1") != "0"
                        and sys.platform == "win32")
        self.last = 0.0
        self.suppress = False
        self.paused = False
        self.visible = False
        self.clickthrough = None
        self.error = ""
        if self.enabled:
            threading.Thread(target=self._run, daemon=True).start()

    def pulse(self):
        self.last = time.time()

    def hold(self):
        """Oculta el borde para que no salga en la captura."""
        self.suppress = True
        if self.enabled and (self.visible or time.time() - self.last < 0.5):
            time.sleep(0.2)

    def release(self):
        self.suppress = False

    def _make_clickthrough(self, root):
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        gwl_exstyle = -20
        style = user32.GetWindowLongW(hwnd, gwl_exstyle)
        # LAYERED | TRANSPARENT | TOOLWINDOW | NOACTIVATE
        user32.SetWindowLongW(hwnd, gwl_exstyle,
                              style | 0x80000 | 0x20 | 0x80 | 0x08000000)
        self.clickthrough = bool(
            user32.GetWindowLongW(hwnd, gwl_exstyle) & 0x20)

    def _run(self):
        try:
            import tkinter as tk
            mon = _monitor()
            w, h = mon["width"], mon["height"]
            root = tk.Tk()
            root.withdraw()
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            key = "#010203"
            root.configure(bg=key)
            root.attributes("-transparentcolor", key)
            root.geometry("%dx%d+%d+%d" % (w, h, mon["left"], mon["top"]))
            cv = tk.Canvas(root, width=w, height=h, bg=key,
                           highlightthickness=0, bd=0)
            cv.pack()
            rect = cv.create_rectangle(2, 2, w - 3, h - 3,
                                       outline=self.COLOR, width=4)
            root.update_idletasks()
            self._make_clickthrough(root)

            def tick():
                try:
                    activo = (time.time() - self.last) < self.IDLE
                    show = (not self.suppress) and (self.paused or activo)
                    cv.itemconfig(
                        rect,
                        outline=self.COLOR_PAUSA if self.paused else self.COLOR)
                    if show and not self.visible:
                        root.deiconify()
                        self.visible = True
                    elif not show and self.visible:
                        root.withdraw()
                        self.visible = False
                except Exception:
                    pass
                root.after(60, tick)

            root.after(60, tick)
            root.mainloop()
        except Exception as e:  # sin borde, pero el servidor sigue
            self.enabled = False
            self.error = repr(e)
            try:
                sys.stderr.write("overlay desactivado: %r\n" % (e,))
            except Exception:
                pass


overlay = Overlay()

_hotkey_ok = False


def _toggle_pause():
    global PAUSED
    PAUSED = not PAUSED
    overlay.paused = PAUSED
    overlay.pulse()


def _hotkey_loop():
    global _hotkey_ok
    try:
        import ctypes.wintypes as wt
        user32 = ctypes.windll.user32
        # MOD_ALT=1, MOD_CONTROL=2, MOD_NOREPEAT=0x4000, VK_F12=0x7B
        if not user32.RegisterHotKey(None, 1, 0x4003, 0x7B):
            return
        _hotkey_ok = True
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            if msg.message == 0x0312:  # WM_HOTKEY
                _toggle_pause()
    except Exception as e:
        try:
            sys.stderr.write("atajo no disponible: %r\n" % (e,))
        except Exception:
            pass


def _start_hotkey():
    if sys.platform == "win32":
        threading.Thread(target=_hotkey_loop, daemon=True).start()


def _begin(mutating=True):
    """Marca actividad y revisa pausa / solo-lectura. Devuelve texto si bloquea."""
    overlay.pulse()
    if PAUSED:
        return PAUSA
    if mutating and READONLY:
        return BLOQUEADO
    return None


# ------------------------------------------------------------ capturas


def _capture_raw(hide=True):
    mon = _monitor()
    if hide:
        overlay.hold()
    try:
        with _MSS() as sct:
            raw = sct.grab(mon)
            img = PILImage.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    finally:
        if hide:
            overlay.release()
    return img, mon


def _jpeg(img, quality=None):
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG",
                            quality=quality or JPEG_Q, optimize=True)
    return buf.getvalue()


def _shot():
    """Captura la pantalla, actualiza la escala y devuelve (texto, Image)."""
    img, mon = _capture_raw()
    real_w, real_h = img.size
    _compute_scale(real_w, mon)
    if real_w > MAX_WIDTH:
        img = img.resize((MAX_WIDTH, int(round(real_h / _scale))),
                         PILImage.LANCZOS)
    data = _jpeg(img)
    try:
        with open(SHOT_PATH, "wb") as f:
            f.write(data)
    except Exception:
        pass
    w, h = img.size
    info = ("Captura %dx%d (pantalla real %dx%d). Coordenadas validas: "
            "x 0-%d, y 0-%d." % (w, h, real_w, real_h, w, h))
    if PAUSED:
        info += " (PAUSADO)"
    return info, Image(data=data, format="jpeg")


def _after(msg, capture=True):
    overlay.pulse()
    if not capture:
        return msg
    time.sleep(SETTLE)
    info, img = _shot()
    overlay.pulse()
    return [msg + "\n" + info, img]


# ------------------------------------------------------------ acciones


def _do_click(x, y, button="left", clicks=1):
    if button not in ("left", "right", "middle"):
        raise ValueError("button debe ser left, right o middle")
    rx, ry = _to_real(x, y)
    pyautogui.moveTo(rx, ry, duration=0.12)
    pyautogui.click(x=rx, y=ry, clicks=clicks, interval=0.1, button=button)
    return "Clic %s x%d en (%d, %d)" % (button, clicks, x, y)


def _do_move(x, y):
    rx, ry = _to_real(x, y)
    pyautogui.moveTo(rx, ry, duration=0.12)
    return "Mouse en (%d, %d)" % (x, y)


def _do_drag(x1, y1, x2, y2, button="left"):
    ax, ay = _to_real(x1, y1)
    bx, by = _to_real(x2, y2)
    pyautogui.moveTo(ax, ay, duration=0.12)
    pyautogui.mouseDown(button=button)
    pyautogui.moveTo(bx, by, duration=0.35)
    pyautogui.mouseUp(button=button)
    return "Arrastre (%d,%d) -> (%d,%d)" % (x1, y1, x2, y2)


def _do_scroll(amount, x=-1, y=-1):
    if x >= 0 and y >= 0:
        rx, ry = _to_real(x, y)
        pyautogui.moveTo(rx, ry, duration=0.08)
    pyautogui.scroll(int(amount) * 120)
    return "Scroll %d" % amount


def _do_type(text):
    if not text:
        return "Texto vacio, nada que escribir"
    if any(ord(c) > 127 for c in text):
        try:
            previo = pyperclip.paste()
        except Exception:
            previo = None
        pyperclip.copy(text)
        time.sleep(0.08)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.15)
        if previo is not None:
            try:
                pyperclip.copy(previo)
            except Exception:
                pass
        return "Escritos %d caracteres (via portapapeles)" % len(text)
    pyautogui.write(text, interval=0.01)
    return "Escritos %d caracteres" % len(text)


def _do_keys(keys, repeat=1):
    partes = [k.strip().lower()
              for k in keys.replace(" ", "+").split("+") if k.strip()]
    if not partes:
        raise ValueError("No se indico ninguna tecla")
    partes = ["win" if p in ("super", "meta", "windows") else p
              for p in partes]
    n = max(1, int(repeat))
    for _ in range(n):
        if len(partes) == 1:
            pyautogui.press(partes[0])
        else:
            pyautogui.hotkey(*partes)
        time.sleep(0.04)
    return "Pulsado %s x%d" % ("+".join(partes), n)


def _do_focus(title):
    if gw is None:
        return "pygetwindow no disponible en este sistema"
    objetivo = title.lower()
    for w in gw.getAllWindows():
        if objetivo in (w.title or "").lower():
            try:
                if w.isMinimized:
                    w.restore()
                w.activate()
            except Exception:
                try:
                    w.minimize()
                    w.restore()
                except Exception as e:
                    return "Ventana encontrada pero no se pudo activar: %s" % e
            time.sleep(0.3)
            return "Ventana activada: %s" % w.title
    return "No hay ventana que contenga '%s'" % title


def _do_open(name):
    try:
        subprocess.Popen(["cmd", "/c", "start", "", name], shell=False)
        time.sleep(1.2)
        return "Lanzado: %s" % name
    except Exception as e:
        return "No se pudo abrir '%s': %s" % (name, e)


def _do_wait(seconds=1.0):
    s = max(0.0, min(float(seconds), 15.0))
    time.sleep(s)
    return "Esperado %.1f s" % s


def _run_step(step):
    do = str(step.get("do", "")).lower()
    if do == "click":
        return _do_click(int(step["x"]), int(step["y"]),
                         step.get("button", "left"), int(step.get("clicks", 1)))
    if do == "double_click":
        return _do_click(int(step["x"]), int(step["y"]), "left", 2)
    if do == "right_click":
        return _do_click(int(step["x"]), int(step["y"]), "right", 1)
    if do == "move":
        return _do_move(int(step["x"]), int(step["y"]))
    if do == "drag":
        return _do_drag(int(step["x1"]), int(step["y1"]),
                        int(step["x2"]), int(step["y2"]))
    if do == "scroll":
        return _do_scroll(int(step["amount"]),
                          int(step.get("x", -1)), int(step.get("y", -1)))
    if do == "type":
        return _do_type(str(step["text"]))
    if do == "keys":
        return _do_keys(str(step["keys"]), int(step.get("repeat", 1)))
    if do == "wait":
        return _do_wait(step.get("seconds", 1.0))
    if do == "focus":
        return _do_focus(str(step["title"]))
    if do == "open":
        return _do_open(str(step["name"]))
    raise ValueError("accion desconocida: %r" % do)


# ------------------------------------------------------------ herramientas


@mcp.tool()
def screenshot():
    """Captura la pantalla y la devuelve como imagen JPEG.

    Las demas acciones (click, type_text, press_keys, scroll, drag, batch...)
    YA devuelven una captura al terminar, asi que normalmente no hace falta
    llamar a esta herramienta entre acciones: solo para empezar o mirar.
    Las coordenadas que se pasan a click, move_mouse, drag, scroll y zoom
    van en el espacio de ESTA imagen (el servidor las convierte solo).
    """
    b = _begin(False)
    if b:
        return b
    info, img = _shot()
    overlay.pulse()
    return [info, img]


@mcp.tool()
def zoom(x1: int, y1: int, x2: int, y2: int):
    """Acerca una region de la pantalla para leer letra chica o botones.

    Args:
        x1, y1, x2, y2: esquinas de la region, en coordenadas del screenshot.
    Las coordenadas DENTRO del zoom no sirven para hacer clic: siempre se
    hace clic con las coordenadas del screenshot normal.
    """
    b = _begin(False)
    if b:
        return b
    ax, ay = _to_real(x1, y1)
    bx, by = _to_real(x2, y2)
    left, right = sorted((ax, bx))
    top, bottom = sorted((ay, by))
    if right - left < 4 or bottom - top < 4:
        return "Region demasiado chica"
    img, mon = _capture_raw()
    l = max(0, left - mon["left"])
    t = max(0, top - mon["top"])
    r = min(img.width, right - mon["left"])
    btm = min(img.height, bottom - mon["top"])
    if r - l < 4 or btm - t < 4:
        return "La region cae fuera de la pantalla"
    crop = img.crop((l, t, r, btm))
    f = min(4.0, 1100.0 / crop.width)
    crop = crop.resize((max(1, int(crop.width * f)),
                        max(1, int(crop.height * f))), PILImage.LANCZOS)
    overlay.pulse()
    info = ("Zoom de la region (%d,%d)-(%d,%d) del screenshot, x%.1f." %
            (x1, y1, x2, y2, f))
    return [info, Image(data=_jpeg(crop, 85), format="jpeg")]


@mcp.tool()
def screen_info() -> str:
    """Resolucion real, monitores disponibles, posicion del mouse y estado."""
    b = _begin(False)
    if b:
        return b
    with _MSS() as sct:
        mons = sct.monitors
        lineas = ["Monitores detectados: %d" % (len(mons) - 1)]
        for i, m in enumerate(mons):
            etq = "todos" if i == 0 else "monitor %d" % i
            lineas.append("  [%d] %s: %dx%d en (%d,%d)" % (
                i, etq, m["width"], m["height"], m["left"], m["top"]))
    x, y = pyautogui.position()
    lineas.append("Capturando: monitor %d" % MONITOR)
    lineas.append("Mouse real en: (%d, %d)" % (x, y))
    lineas.append("Ancho maximo de captura: %dpx (JPEG q%d)" % (MAX_WIDTH, JPEG_Q))
    lineas.append("Solo lectura: %s" % ("si" if READONLY else "no"))
    lineas.append("Freno Ctrl+Alt+F12: %s" % (
        "activo" if _hotkey_ok else "no registrado"))
    return "\n".join(lineas)


@mcp.tool()
def click(x: int, y: int, button: str = "left", clicks: int = 1,
          capture: bool = True):
    """Hace clic en un punto y devuelve una captura del resultado.

    Args:
        x, y: coordenadas del ultimo screenshot.
        button: "left", "right" o "middle".
        clicks: 1 = simple, 2 = doble clic.
        capture: False para no recibir captura (mas rapido).
    Para varias acciones seguidas usa 'batch'.
    """
    b = _begin()
    if b:
        return b
    return _after(_do_click(x, y, button, clicks), capture)


@mcp.tool()
def move_mouse(x: int, y: int) -> str:
    """Mueve el mouse (sin clic). Coordenadas del ultimo screenshot."""
    b = _begin()
    if b:
        return b
    msg = _do_move(x, y)
    overlay.pulse()
    return msg


@mcp.tool()
def drag(x1: int, y1: int, x2: int, y2: int, button: str = "left",
         capture: bool = True):
    """Arrastra de un punto a otro (seleccionar, mover, redimensionar)."""
    b = _begin()
    if b:
        return b
    return _after(_do_drag(x1, y1, x2, y2, button), capture)


@mcp.tool()
def scroll(amount: int, x: int = -1, y: int = -1, capture: bool = True):
    """Rueda del mouse: amount positivo sube, negativo baja (ej. -5).

    Si se dan x,y primero mueve el mouse a ese punto.
    """
    b = _begin()
    if b:
        return b
    return _after(_do_scroll(amount, x, y), capture)


@mcp.tool()
def type_text(text: str, capture: bool = True):
    """Escribe texto en la ventana activa (acentos y enie via portapapeles)."""
    b = _begin()
    if b:
        return b
    return _after(_do_type(text), capture)


@mcp.tool()
def press_keys(keys: str, repeat: int = 1, capture: bool = True):
    """Pulsa una tecla o combinacion: "enter", "ctrl+s", "alt+tab", "win+d"."""
    b = _begin()
    if b:
        return b
    return _after(_do_keys(keys, repeat), capture)


@mcp.tool()
def batch(actions: list[dict], capture: bool = True):
    """Ejecuta varias acciones seguidas y devuelve UNA captura al final.

    Es la forma mas rapida de trabajar: agrupa los pasos que no necesitan
    mirar la pantalla entre medio. Maximo 25 acciones. Se detiene en el
    primer error. Cada accion es un objeto con la clave "do":

      {"do":"click","x":100,"y":200}            (opcional "button","clicks")
      {"do":"double_click","x":100,"y":200}
      {"do":"right_click","x":100,"y":200}
      {"do":"move","x":100,"y":200}
      {"do":"drag","x1":10,"y1":10,"x2":200,"y2":200}
      {"do":"scroll","amount":-5}               (opcional "x","y")
      {"do":"type","text":"hola"}
      {"do":"keys","keys":"ctrl+s"}             (opcional "repeat")
      {"do":"wait","seconds":1}
      {"do":"focus","title":"ArcMap"}
      {"do":"open","name":"calc"}
    """
    b = _begin()
    if b:
        return b
    if not actions:
        return "Lista de acciones vacia"
    if len(actions) > 25:
        return "Maximo 25 acciones por llamada"
    log = []
    for i, step in enumerate(actions, 1):
        if PAUSED:
            log.append("PAUSADO por el usuario antes del paso %d" % i)
            break
        try:
            log.append("%d. %s" % (i, _run_step(step)))
        except Exception as e:
            log.append("%d. ERROR en %s: %s. Se detuvo el lote." % (i, step, e))
            break
        overlay.pulse()
        time.sleep(0.12)
    return _after("\n".join(log), capture)


@mcp.tool()
def wait_until_stable(timeout: float = 10.0, capture: bool = True):
    """Espera a que la pantalla deje de cambiar (cargas, menus, dialogos).

    Mejor que esperar tiempos fijos. Devuelve una captura al terminar.
    """
    b = _begin(False)
    if b:
        return b
    timeout = max(0.5, min(float(timeout), 30.0))
    t0 = time.time()
    prev = None
    stable_since = None
    estable = False
    while time.time() - t0 < timeout:
        img, _ = _capture_raw(hide=False)
        small = img.resize((160, 90)).convert("L")
        if prev is not None:
            diff = ImageStat.Stat(ImageChops.difference(prev, small)).mean[0]
            if diff < 0.4:
                if stable_since is None:
                    stable_since = time.time()
                elif time.time() - stable_since >= 0.6:
                    estable = True
                    break
            else:
                stable_since = None
        prev = small
        overlay.pulse()
        time.sleep(0.15)
    msg = ("Pantalla estable tras %.1f s" % (time.time() - t0) if estable
           else "La pantalla sigue cambiando tras %.1f s" % timeout)
    return _after(msg, capture)


@mcp.tool()
def get_clipboard() -> str:
    """Lee el texto del portapapeles de Windows."""
    b = _begin(False)
    if b:
        return b
    try:
        return pyperclip.paste() or "(portapapeles vacio)"
    except Exception as e:
        return "No se pudo leer el portapapeles: %s" % e


@mcp.tool()
def set_clipboard(text: str) -> str:
    """Pone texto en el portapapeles de Windows."""
    b = _begin()
    if b:
        return b
    pyperclip.copy(text)
    return "Portapapeles actualizado (%d caracteres)" % len(text)


@mcp.tool()
def list_windows() -> str:
    """Lista las ventanas abiertas con titulo, posicion y tamano."""
    b = _begin(False)
    if b:
        return b
    if gw is None:
        return "pygetwindow no disponible en este sistema"
    salida = []
    for w in gw.getAllWindows():
        t = (w.title or "").strip()
        if not t or w.width <= 0 or w.height <= 0:
            continue
        estado = "activa" if w.isActive else (
            "minimizada" if w.isMinimized else "")
        salida.append("- %s [%dx%d en (%d,%d)] %s" % (
            t, w.width, w.height, w.left, w.top, estado))
    return "\n".join(salida) if salida else "No se encontraron ventanas visibles"


@mcp.tool()
def focus_window(title: str, capture: bool = True):
    """Trae al frente la ventana cuyo titulo contenga el texto dado."""
    b = _begin()
    if b:
        return b
    return _after(_do_focus(title), capture)


@mcp.tool()
def open_app(name: str, capture: bool = True):
    """Abre un programa, archivo, carpeta o URL ("notepad", "calc", ruta...)."""
    b = _begin()
    if b:
        return b
    return _after(_do_open(name), capture)


@mcp.tool()
def wait(seconds: float = 1.0) -> str:
    """Espera unos segundos (maximo 15). Prefiere wait_until_stable."""
    b = _begin(False)
    if b:
        return b
    return _do_wait(seconds)


# ------------------------------------------- UI Automation (por nombre)

_UIA_TIPOS = ("Button", "MenuItem", "Edit", "ComboBox", "CheckBox",
              "RadioButton", "TabItem", "ListItem", "Hyperlink", "TreeItem",
              "SplitButton", "Menu")


def _uia_window(title):
    from pywinauto import Desktop
    objetivo = title.lower()
    for w in Desktop(backend="uia").windows():
        try:
            if objetivo in (w.window_text() or "").lower():
                return w
        except Exception:
            continue
    return None


def _uia_items(win, limite=400, tiempo=8.0):
    """Controles interactivos con nombre: (tipo, nombre, rect)."""
    t0 = time.time()
    out = []
    for c in win.iter_descendants():
        if time.time() - t0 > tiempo or len(out) >= limite:
            break
        try:
            nombre = (c.window_text() or "").strip()
            if not nombre:
                continue
            tipo = c.element_info.control_type
            if tipo not in _UIA_TIPOS:
                continue
            r = c.rectangle()
            if r.width() <= 0 or r.height() <= 0:
                continue
            out.append((tipo, nombre, r))
        except Exception:
            continue
    return out


@mcp.tool()
def list_controls(window_title: str, max_items: int = 60) -> str:
    """Lista botones, menus, campos y pestanas con nombre de una ventana.

    Devuelve el nombre y el centro de cada control en coordenadas del
    screenshot (sirven para 'click'). Requiere el paquete pywinauto; en
    programas antiguos puede devolver pocos controles.
    """
    b = _begin(False)
    if b:
        return b
    try:
        win = _uia_window(window_title)
    except ImportError:
        return "pywinauto no esta instalado; usa screenshot y click por coordenadas."
    except Exception as e:
        return "Error al leer ventanas: %s" % e
    if win is None:
        return "No hay ventana que contenga '%s'" % window_title
    try:
        items = _uia_items(win)
    except Exception as e:
        return "No se pudo leer la ventana: %s" % e
    if not items:
        return "La ventana no expone controles con nombre; usa screenshot y click."
    lineas = []
    for tipo, nombre, r in items[:max(1, int(max_items))]:
        cx, cy = _to_shot((r.left + r.right) // 2, (r.top + r.bottom) // 2)
        lineas.append("%s | %s | centro (%d, %d)" % (tipo, nombre[:60], cx, cy))
    return "\n".join(lineas)


@mcp.tool()
def click_control(window_title: str, name: str, control_type: str = "",
                  capture: bool = True):
    """Hace clic en un control por su nombre (sin buscar pixeles).

    Args:
        window_title: parte del titulo de la ventana.
        name: parte del nombre del control (ej. "Aceptar", "Join").
        control_type: opcional ("Button", "MenuItem", "Edit"...).
    """
    b = _begin()
    if b:
        return b
    try:
        win = _uia_window(window_title)
    except ImportError:
        return "pywinauto no esta instalado; usa screenshot y click por coordenadas."
    except Exception as e:
        return "Error al leer ventanas: %s" % e
    if win is None:
        return "No hay ventana que contenga '%s'" % window_title
    objetivo = name.lower()
    try:
        for tipo, nombre, r in _uia_items(win):
            if objetivo in nombre.lower() and (
                    not control_type or tipo.lower() == control_type.lower()):
                cx = (r.left + r.right) // 2
                cy = (r.top + r.bottom) // 2
                pyautogui.moveTo(cx, cy, duration=0.12)
                pyautogui.click(x=cx, y=cy)
                return _after("Clic en %s '%s'" % (tipo, nombre), capture)
    except Exception as e:
        return "No se pudo hacer clic en el control: %s" % e
    return "No se encontro un control '%s' en '%s'" % (name, window_title)


# ------------------------------------------------------------ autoprueba


def _cerca(px, color, tol=45):
    return all(abs(int(a) - int(b)) < tol for a, b in zip(px[:3], color))


def selftest():
    ok = True

    def paso(nombre, cond, extra=""):
        nonlocal ok
        print("  [%s] %s %s" % ("OK " if cond else "FALLA", nombre, extra))
        if not cond:
            ok = False

    print("Autoprueba de 'computadora' v2")
    _start_hotkey()
    time.sleep(0.5)
    mon = _monitor()
    paso("Pantalla detectada", True, "%dx%d" % (mon["width"], mon["height"]))
    if sys.platform == "win32":
        paso("Atajo Ctrl+Alt+F12 registrado", _hotkey_ok)

    azul = (59, 130, 246)
    rojo = (229, 72, 77)
    if overlay.enabled:
        print("  ... mira tu pantalla: borde AZUL, luego ROJO, luego se apaga")
        overlay.pulse()
        time.sleep(1.2)
        img, _ = _capture_raw(hide=False)
        px = img.getpixel((1, img.height // 2))
        paso("Borde azul se dibuja", overlay.visible and _cerca(px, azul))
        paso("Borde deja pasar los clics", bool(overlay.clickthrough))
        overlay.pulse()
        img, _ = _capture_raw(hide=True)
        px = img.getpixel((1, img.height // 2))
        paso("Borde no sale en las capturas", not _cerca(px, azul))
        overlay.paused = True
        time.sleep(1.5)
        img, _ = _capture_raw(hide=False)
        px = img.getpixel((1, img.height // 2))
        paso("Borde rojo en pausa", _cerca(px, rojo))
        overlay.paused = False
        time.sleep(overlay.IDLE + 0.8)
        paso("Borde se apaga solo", not overlay.visible)
    else:
        paso("Indicador de borde", False,
             "desactivado: %s" % (overlay.error or "CU_OVERLAY=0"))

    t0 = time.time()
    info, im = _shot()
    kb = len(im.data) / 1024.0
    paso("Captura JPEG", True, "%.0f KB en %.2f s" % (kb, time.time() - t0))
    w, h = mon["width"], mon["height"]
    z = zoom(5, 5, 200, 120)
    paso("Zoom", isinstance(z, list))
    r = wait_until_stable(3.0, False)
    paso("Espera de estabilidad", isinstance(r, str), "(%s)" % r)
    return 0 if ok else 1


def main():
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    _start_hotkey()
    mcp.run()


if __name__ == "__main__":
    main()
