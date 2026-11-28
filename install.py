# -*- coding: utf-8 -*-
"""
Instalador de mcp-computadora (Windows).

Uso:
    python install.py                    instala y registra en los clientes que detecte
    python install.py --client opencode  registra solo en ese cliente (se puede repetir)
    python install.py --manual           solo imprime el bloque de configuracion
    python install.py --uninstall        quita la entrada de los clientes
    python install.py --no-deps          no instala dependencias con pip
    python install.py --skip-selftest    no corre la autoprueba

Clientes: antigravity, opencode, claude-desktop, cursor
No modifica un archivo de configuracion que no pueda leer: en ese caso
imprime el bloque para que lo pegues a mano. Antes de editar crea un .bak.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

NOMBRE = "computadora"
AQUI = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(AQUI, "server.py")
REQ = os.path.join(AQUI, "requirements.txt")
HOME = os.path.expanduser("~")
APPDATA = os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming")


def _estandar():
    return {"command": sys.executable, "args": [SERVER]}


def _opencode():
    return {"type": "local", "command": [sys.executable, SERVER], "enabled": True}


# nombre -> (archivo de config, carpeta que indica que el cliente esta instalado,
#            clave raiz del JSON, funcion que arma la entrada)
CLIENTES = {
    "antigravity": (os.path.join(HOME, ".gemini", "config", "mcp_config.json"),
                    os.path.join(HOME, ".gemini"), "mcpServers", _estandar),
    "opencode": (os.path.join(HOME, ".config", "opencode", "opencode.json"),
                 os.path.join(HOME, ".config", "opencode"), "mcp", _opencode),
    "claude-desktop": (os.path.join(APPDATA, "Claude", "claude_desktop_config.json"),
                       os.path.join(APPDATA, "Claude"), "mcpServers", _estandar),
    "cursor": (os.path.join(HOME, ".cursor", "mcp.json"),
               os.path.join(HOME, ".cursor"), "mcpServers", _estandar),
}


def titulo(t):
    print("\n" + "=" * 64 + "\n " + t + "\n" + "=" * 64)


def bloque(nombre):
    _, _, raiz, f = CLIENTES[nombre]
    return json.dumps({raiz: {NOMBRE: f()}}, indent=2)


def leer(ruta):
    """Devuelve (dict, texto_original) o lanza ValueError si no se puede leer."""
    if not os.path.isfile(ruta):
        return {}, None
    with open(ruta, "r", encoding="utf-8") as f:
        txt = f.read()
    if not txt.strip():
        return {}, txt
    try:
        datos = json.loads(txt)
    except Exception as e:
        raise ValueError("no es JSON valido (%s)" % e)
    if not isinstance(datos, dict):
        raise ValueError("el archivo no contiene un objeto JSON")
    return datos, txt


def escribir(nombre, quitar=False):
    ruta, _, raiz, f = CLIENTES[nombre]
    try:
        datos, original = leer(ruta)
    except ValueError as e:
        print("  [%s] No toque %s: %s" % (nombre, ruta, e))
        if not quitar:
            print("  Pega esto a mano en ese archivo:\n" + bloque(nombre))
        return False
    seccion = datos.get(raiz)
    if not isinstance(seccion, dict):
        seccion = {}
    if quitar:
        if NOMBRE not in seccion:
            print("  [%s] no tenia '%s'" % (nombre, NOMBRE))
            return True
        del seccion[NOMBRE]
    else:
        seccion[NOMBRE] = f()
    datos[raiz] = seccion
    try:
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        if original is not None and not os.path.isfile(ruta + ".bak"):
            shutil.copyfile(ruta, ruta + ".bak")
        with open(ruta, "w", encoding="utf-8") as fh:
            json.dump(datos, fh, indent=2, ensure_ascii=False)
    except OSError as e:
        print("  [%s] No pude escribir %s: %s" % (nombre, ruta, e))
        return False
    print("  [%s] %s: %s" % (nombre, "quitado de" if quitar else "registrado en", ruta))
    return True


def pip_instalar():
    cmd = [sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check"]
    r = subprocess.run(cmd + ["-r", REQ])
    if r.returncode != 0:
        r = subprocess.run(cmd + ["--user", "-r", REQ])
    ok = r.returncode == 0
    # pywinauto es opcional: habilita list_controls / click_control
    opc = subprocess.run(cmd + ["pywinauto"]).returncode == 0
    return ok, opc


def main():
    ap = argparse.ArgumentParser(description="Instala mcp-computadora")
    ap.add_argument("--client", action="append", choices=sorted(CLIENTES),
                    help="cliente donde registrar (repetible). Por defecto: detecta")
    ap.add_argument("--manual", action="store_true", help="solo imprimir la configuracion")
    ap.add_argument("--uninstall", action="store_true", help="quitar la entrada")
    ap.add_argument("--no-deps", action="store_true")
    ap.add_argument("--skip-selftest", action="store_true")
    a = ap.parse_args()

    if sys.platform != "win32":
        print("mcp-computadora solo funciona en Windows 10/11.")
        return 1
    if sys.version_info < (3, 10):
        print("Hace falta Python 3.10 o mas nuevo (tienes %d.%d)." % sys.version_info[:2])
        return 1

    if a.manual:
        for n in (a.client or sorted(CLIENTES)):
            print("\n# %s -> %s\n%s" % (n, CLIENTES[n][0], bloque(n)))
        return 0

    if a.uninstall:
        titulo("Desinstalando")
        for n in (a.client or sorted(CLIENTES)):
            if os.path.isfile(CLIENTES[n][0]):
                escribir(n, quitar=True)
        print("\n  Reinicia el cliente. Puedes borrar esta carpeta si quieres.")
        return 0

    deps_ok = True
    if not a.no_deps:
        titulo("1/3  Dependencias")
        deps_ok, opc_ok = pip_instalar()
        print("  Principales: " + ("OK" if deps_ok else "FALLARON"))
        print("  pywinauto (clic por nombre): " + ("OK" if opc_ok else "no instalado (opcional)"))

    prueba_ok = True
    if not a.skip_selftest and deps_ok:
        titulo("2/3  Autoprueba (veras un borde azul y luego rojo en la pantalla)")
        prueba_ok = subprocess.run([sys.executable, SERVER, "--selftest"]).returncode == 0

    titulo("3/3  Registrando en tus clientes")
    destinos = a.client or [n for n, c in CLIENTES.items() if os.path.isdir(c[1])]
    hechos = []
    if not destinos:
        print("  No detecte ningun cliente MCP conocido. Usa --client <nombre> o pega esto en el tuyo:")
        print(bloque("antigravity"))
    for n in destinos:
        if escribir(n):
            hechos.append(n)

    titulo("RESULTADO")
    print("  Dependencias: " + ("OK" if deps_ok else "FALLARON"))
    print("  Autoprueba:   " + ("OK" if prueba_ok else "CON FALLAS (ver arriba)"))
    print("  Registrado en: " + (", ".join(hechos) if hechos else "(ninguno)"))
    print("\n  Reinicia el cliente para que cargue el servidor.")
    print("  Freno de emergencia: Ctrl+Alt+F12 (pausa / reanuda).")
    return 0 if (deps_ok and prueba_ok) else 1


if __name__ == "__main__":
    sys.exit(main())
