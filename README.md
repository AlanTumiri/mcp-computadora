# mcp-computadora

Servidor MCP que deja a un asistente de IA **ver y controlar tu PC con Windows**: captura la pantalla, mueve el mouse, hace clic, escribe y usa atajos de teclado. Funciona con cualquier cliente que soporte MCP (Antigravity, OpenCode, Claude Desktop, Cursor...).

> English: an MCP server that lets an AI assistant see and control a Windows PC (screenshots, mouse, keyboard). Windows 10/11 only, Python 3.10+. Install with `python install.py`. See the sections below (in Spanish) for tools, safety and configuration.

## Requisitos

- Windows 10 u 11
- Python 3.10 o más nuevo
- Un cliente MCP y un **modelo con visión** (que acepte imágenes). Sin visión, el modelo no puede "ver" las capturas.

## Instalación

```powershell
git clone https://github.com/AlanTumiri/mcp-computadora.git
cd mcp-computadora
python install.py
```

El instalador:
1. instala las dependencias (`requirements.txt` y, opcional, `pywinauto`),
2. corre una autoprueba (verás un borde azul y luego rojo en la pantalla),
3. registra el servidor en los clientes que detecte y crea un `.bak` de cada archivo que edite.

Después **reinicia tu cliente MCP**. Opciones: `--client opencode` (repetible), `--manual` (solo imprime la configuración), `--uninstall`, `--no-deps`, `--skip-selftest`.

Clientes soportados por el instalador: `antigravity`, `opencode`, `claude-desktop`, `cursor`. Probado en la práctica con Antigravity y OpenCode; los otros usan el formato estándar pero no se han probado.

### Configuración manual

Cliente estándar (`mcpServers`):

```json
{
  "mcpServers": {
    "computadora": {
      "command": "C:\\ruta\\a\\python.exe",
      "args": ["C:\\ruta\\a\\mcp-computadora\\server.py"]
    }
  }
}
```

OpenCode (`opencode.json`):

```json
{
  "mcp": {
    "computadora": {
      "type": "local",
      "command": ["C:\\ruta\\a\\python.exe", "C:\\ruta\\a\\mcp-computadora\\server.py"],
      "enabled": true
    }
  }
}
```

## Herramientas (19)

| Grupo | Herramientas |
|---|---|
| Ver | `screenshot`, `zoom`, `screen_info`, `wait_until_stable` |
| Mouse | `click`, `move_mouse`, `drag`, `scroll` |
| Teclado | `type_text` (admite acentos y ñ), `press_keys` |
| Varias acciones en una llamada | `batch` (hasta 25 pasos) |
| Portapapeles | `get_clipboard`, `set_clipboard` |
| Ventanas y apps | `list_windows`, `focus_window`, `open_app`, `wait` |
| Clic por nombre (UI Automation, necesita `pywinauto`) | `list_controls`, `click_control` |

Cada acción devuelve sola una captura en JPEG, para que el modelo no tenga que pedirla aparte.

## Seguridad: léelo antes de usarlo

Este servidor da a una IA el mismo control que tú tienes sobre tu PC. Úsalo con cuidado.

- **Freno de emergencia:** `Ctrl+Alt+F12` pausa y reanuda todas las acciones (el borde se pone rojo en pausa).
- **Indicador:** mientras la IA actúa se dibuja un borde azul fino alrededor de la pantalla; se apaga solo al quedar inactiva.
- **Modo solo lectura:** `CU_READONLY=1` permite mirar la pantalla pero bloquea clics y teclado.
- **Inyección de instrucciones:** si la IA lee una página, correo o documento con texto malicioso, podría intentar obedecerlo. No la dejes sola con sesiones abiertas de banco, correo o cuentas importantes, y revisa lo que pide permiso para hacer.
- Pide a tu cliente que te pregunte antes de cada herramienta, al menos al principio.
- El software se entrega "tal cual", sin garantía (ver `LICENSE`). Eres responsable de lo que la IA haga en tu equipo.

## Variables de entorno (opcionales)

| Variable | Qué hace | Por defecto |
|---|---|---|
| `CU_MAX_WIDTH` | ancho máximo de la captura | 1366 |
| `CU_JPEG_QUALITY` | calidad JPEG (30-95) | 70 |
| `CU_MONITOR` | monitor a capturar | 1 |
| `CU_OVERLAY` | `0` desactiva el borde indicador | activo |
| `CU_READONLY` | `1` = solo mirar | desactivado |

Se pasan en el bloque de configuración del cliente (`"env": {...}`; en OpenCode, `"environment": {...}`).

## Prueba sin cliente

```powershell
python server.py --selftest
```

Comprueba el atajo de pausa, el borde, la captura JPEG, el zoom y la espera de estabilidad. No hace clics reales.

## Limitaciones

- Solo Windows. Con varios monitores captura uno (`CU_MONITOR`).
- No controla ventanas de administrador (UAC, Administrador de tareas) si el cliente no corre como administrador.
- Para usar un solo cliente a la vez: si dos controlan el mouse al mismo tiempo se estorban.

## Licencia

MIT. Ver `LICENSE`.
