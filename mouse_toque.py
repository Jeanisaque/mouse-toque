# -*- coding: utf-8 -*-
"""
Touch Cell — use o celular como mouse e teclado do PC.
Criado pelos irmãos Joel Andrade e Isaque Andrade.

Como usar:
  1. Rode este arquivo no PC (ou dê dois cliques em "Iniciar Touch Cell.bat").
  2. No celular, conectado ao MESMO Wi-Fi, abra o endereço que aparecer
     (ou leia o QR code que abre no navegador do PC).
  3. Pronto: a tela do celular vira touchpad.

Opções:
  --porta 9000        usa outra porta
  --novo-codigo       gera um novo código de acesso
  --sem-navegador     não abre a página do QR code no PC
  --teste             não mexe no mouse de verdade, só mostra as ações (para testes)
  --sem-atualizar     não procura versão nova ao abrir
"""

import base64
import hashlib
import json
import os
import random
import socket
import socketserver
import struct
import sys
import subprocess
import threading
import time
import urllib.request
import webbrowser

APP_NOME = "Touch Cell"
CREDITOS = "Criado pelos irmãos Joel Andrade e Isaque Andrade"
VERSAO = "1.29"
# De onde vêm as atualizações (repositório público no GitHub)
URL_ATUALIZACAO = os.environ.get(
    "MOUSE_TOQUE_URL", "https://raw.githubusercontent.com/Jeanisaque/mouse-toque/main/")
PORTA_PADRAO = 8765
PORTA_BUSCA = 8799      # UDP: o app do celular pergunta "tem Touch Cell aí?"
# Ponte no Cloudflare: o celular controla o PC mesmo em outra rede (4G, outro Wi-Fi)
PONTE = os.environ.get("TOUCHCELL_PONTE", "touchcell-ponte.hibi-sushi-cloudflare.workers.dev")
PASTA = os.path.dirname(os.path.abspath(__file__))
ARQ_CONFIG = os.path.join(PASTA, "mouse_toque_config.json")
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


# ---------------------------------------------------------------------------
# Elevacao automatica (admin)
# Sem admin, o mouse/teclado nao conseguem agir sobre janelas abertas como
# administrador (fica "morto" em parte da tela). Ao abrir sem admin, o app se
# reabre pedindo permissao uma vez. Use --sem-admin para rodar sem elevar.
# ---------------------------------------------------------------------------
def _tc_is_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


if (os.name == "nt" and "--sem-admin" not in sys.argv
        and os.environ.get("TOUCHCELL_ELEVADO") != "1" and not _tc_is_admin()):
    try:
        import ctypes
        os.environ["TOUCHCELL_ELEVADO"] = "1"
        _args = " ".join('"%s"' % a for a in sys.argv[1:])
        _r = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable,
            '"%s" %s' % (os.path.abspath(__file__), _args), PASTA, 1)
        if int(_r) > 32:          # elevacao aceita: a versao admin assume
            sys.exit(0)
        # se recusar o UAC (<=32), continua sem admin em vez de fechar
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Controle do mouse e do teclado
# ---------------------------------------------------------------------------

# Códigos de tecla do Windows (virtual keys)
VK = {
    "enter": 0x0D, "backspace": 0x08, "tab": 0x09, "esc": 0x1B, "space": 0x20,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "delete": 0x2E, "home": 0x24, "end": 0x23, "pgup": 0x21, "pgdn": 0x22,
    "ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B,
    "volup": 0xAF, "voldown": 0xAE, "mute": 0xAD,
    "playpause": 0xB3, "next": 0xB0, "prev": 0xB1,
    "f5": 0x74, "f11": 0x7A,
}
# Teclas "estendidas" precisam de uma marca especial no Windows
VK_ESTENDIDAS = {0x25, 0x26, 0x27, 0x28, 0x2E, 0x24, 0x23, 0x21, 0x22, 0x5B,
                 0xAF, 0xAE, 0xAD, 0xB3, 0xB0, 0xB1}


class ControleWindows:
    """Usa a API SendInput do próprio Windows — não precisa instalar nada."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                        ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t)]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                        ("wParamH", wintypes.WORD)]

        class _U(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        self.ct = ctypes
        self.MOUSEINPUT, self.KEYBDINPUT, self.INPUT = MOUSEINPUT, KEYBDINPUT, INPUT
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
        self.user32.SendInput.restype = wintypes.UINT
        self.nome = "Windows"

    def _enviar(self, entradas):
        arr = (self.INPUT * len(entradas))(*entradas)
        self.user32.SendInput(len(entradas), arr, self.ct.sizeof(self.INPUT))

    def _mouse(self, flags, dx=0, dy=0, dados=0):
        e = self.INPUT(type=0)
        e.mi = self.MOUSEINPUT(dx, dy, dados & 0xFFFFFFFF, flags, 0, 0)
        return e

    def _tecla(self, vk=0, scan=0, flags=0):
        e = self.INPUT(type=1)
        e.ki = self.KEYBDINPUT(vk, scan, flags, 0, 0)
        return e

    # --- mouse ---
    def mover(self, dx, dy):
        self._enviar([self._mouse(0x0001, dx, dy)])

    _BOTOES = {"l": (0x0002, 0x0004), "r": (0x0008, 0x0010), "m": (0x0020, 0x0040)}

    def apertar(self, b):
        self._enviar([self._mouse(self._BOTOES[b][0])])

    def soltar(self, b):
        self._enviar([self._mouse(self._BOTOES[b][1])])

    def clicar(self, b):
        d, u = self._BOTOES[b]
        self._enviar([self._mouse(d), self._mouse(u)])

    def rolar(self, y, x):
        if y:
            self._enviar([self._mouse(0x0800, dados=y)])   # roda vertical
        if x:
            self._enviar([self._mouse(0x1000, dados=x)])   # roda horizontal

    # --- teclado ---
    def _vk(self, codigo, soltar=False):
        flags = 0x0002 if soltar else 0
        if codigo in VK_ESTENDIDAS:
            flags |= 0x0001
        return self._tecla(vk=codigo, flags=flags)

    def tecla(self, combinacao):
        codigos = []
        for parte in combinacao.lower().split("+"):
            if parte in VK:
                codigos.append(VK[parte])
            elif len(parte) == 1 and parte.isalnum():
                codigos.append(ord(parte.upper()))
            else:
                return
        entradas = [self._vk(c) for c in codigos]
        entradas += [self._vk(c, soltar=True) for c in reversed(codigos)]
        self._enviar(entradas)

    def digitar(self, texto):
        entradas = []
        for ch in texto:
            if ch == "\n":
                entradas += [self._vk(VK["enter"]), self._vk(VK["enter"], True)]
                continue
            unidades = ch.encode("utf-16-le")
            for i in range(0, len(unidades), 2):
                u = int.from_bytes(unidades[i:i + 2], "little")
                entradas.append(self._tecla(scan=u, flags=0x0004))           # unicode
                entradas.append(self._tecla(scan=u, flags=0x0004 | 0x0002))  # soltar
        if entradas:
            self._enviar(entradas)


class ControlePynput:
    """Para Mac/Linux: precisa de 'pip install pynput'."""

    def __init__(self):
        from pynput.mouse import Controller as Mouse, Button
        from pynput.keyboard import Controller as Teclado, Key
        self.m, self.t, self.Key = Mouse(), Teclado(), Key
        self.B = {"l": Button.left, "r": Button.right, "m": Button.middle}
        self.resto_y = self.resto_x = 0
        self.nome = "pynput"
        self.mapa = {
            "enter": Key.enter, "backspace": Key.backspace, "tab": Key.tab, "esc": Key.esc,
            "space": Key.space, "left": Key.left, "up": Key.up, "right": Key.right,
            "down": Key.down, "delete": Key.delete, "home": Key.home, "end": Key.end,
            "pgup": Key.page_up, "pgdn": Key.page_down, "ctrl": Key.ctrl, "alt": Key.alt,
            "shift": Key.shift, "win": Key.cmd, "volup": Key.media_volume_up,
            "voldown": Key.media_volume_down, "mute": Key.media_volume_mute,
            "playpause": Key.media_play_pause, "next": Key.media_next,
            "prev": Key.media_previous, "f5": Key.f5, "f11": Key.f11,
        }

    def mover(self, dx, dy): self.m.move(dx, dy)
    def apertar(self, b): self.m.press(self.B[b])
    def soltar(self, b): self.m.release(self.B[b])
    def clicar(self, b): self.m.click(self.B[b])

    def rolar(self, y, x):
        self.resto_y += y
        self.resto_x += x
        py, px = int(self.resto_y / 120), int(self.resto_x / 120)
        self.resto_y -= py * 120
        self.resto_x -= px * 120
        if py or px:
            self.m.scroll(px, py)

    def tecla(self, combinacao):
        teclas = [self.mapa.get(p, p) for p in combinacao.lower().split("+")]
        for t in teclas:
            self.t.press(t)
        for t in reversed(teclas):
            self.t.release(t)

    def digitar(self, texto): self.t.type(texto)


class ControleTeste:
    """Não mexe em nada, só mostra no terminal (modo --teste)."""
    nome = "teste"

    def __init__(self): self.log = []
    def _r(self, *a):
        self.log.append(a)
        print("   [teste]", *a)
    def mover(self, dx, dy): self._r("mover", dx, dy)
    def apertar(self, b): self._r("apertar", b)
    def soltar(self, b): self._r("soltar", b)
    def clicar(self, b): self._r("clicar", b)
    def rolar(self, y, x): self._r("rolar", y, x)
    def tecla(self, c): self._r("tecla", c)
    def digitar(self, t): self._r("digitar", t)


def criar_controle(teste=False):
    if teste:
        return ControleTeste()
    if sys.platform == "win32":
        return ControleWindows()
    try:
        return ControlePynput()
    except Exception:
        print("Neste sistema é preciso instalar o pynput:  pip install pynput")
        sys.exit(1)


# ---------------------------------------------------------------------------
# Tradução das mensagens do celular em ações
# ---------------------------------------------------------------------------

def _num(v, limite):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return 0
    return max(-limite, min(limite, v))


class Executor:
    def __init__(self, controle):
        self.c = controle
        self.trava = threading.Lock()
        self.apertados = set()

    def tratar(self, msg):
        t = msg.get("t")
        b = msg.get("b") if msg.get("b") in ("l", "r", "m") else "l"
        with self.trava:
            if t == "m":
                dx, dy = _num(msg.get("x"), 3000), _num(msg.get("y"), 3000)
                if dx or dy:
                    self.c.mover(dx, dy)
            elif t == "c":
                self.c.clicar(b)
            elif t == "d":
                self.apertados.add(b)
                self.c.apertar(b)
            elif t == "u":
                self.apertados.discard(b)
                self.c.soltar(b)
            elif t == "s":
                y, x = _num(msg.get("y"), 6000), _num(msg.get("x"), 6000)
                if y or x:
                    self.c.rolar(y, x)
            elif t == "txt":
                s = str(msg.get("s", ""))[:500]
                if s:
                    self.c.digitar(s)
            elif t == "k":
                nome = str(msg.get("k", ""))[:40]
                for _ in range(max(1, min(_num(msg.get("n", 1), 200), 200))):
                    self.c.tecla(nome)

    def soltar_tudo(self):
        """Se o celular desconectar no meio de um arraste, solta o botão."""
        with self.trava:
            for b in list(self.apertados):
                try:
                    self.c.soltar(b)
                except Exception:
                    pass
            self.apertados.clear()


# ---------------------------------------------------------------------------
# Brilho da tela e suspender
# ---------------------------------------------------------------------------

def _powershell(comando, limite=10):
    flags = 0x08000000 if sys.platform == "win32" else 0   # sem janela piscando
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", comando],
                       capture_output=True, text=True, timeout=limite, creationflags=flags)
    return r.returncode, (r.stdout or "").strip()


def _brilho_ddc(valor=None):
    """Monitores externos (DDC/CI). Sem valor: lê (0-100). Com valor: ajusta e devolve True/False."""
    import ctypes
    from ctypes import wintypes

    class PHYSICAL_MONITOR(ctypes.Structure):
        _fields_ = [("hPhysicalMonitor", wintypes.HANDLE),
                    ("szPhysicalMonitorDescription", wintypes.WCHAR * 128)]

    user32, dxva2 = ctypes.windll.user32, ctypes.windll.dxva2
    DW = ctypes.POINTER(wintypes.DWORD)
    dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR.argtypes = [wintypes.HMONITOR, DW]
    dxva2.GetPhysicalMonitorsFromHMONITOR.argtypes = [wintypes.HMONITOR, wintypes.DWORD,
                                                       ctypes.POINTER(PHYSICAL_MONITOR)]
    dxva2.GetMonitorBrightness.argtypes = [wintypes.HANDLE, DW, DW, DW]
    dxva2.SetMonitorBrightness.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    dxva2.DestroyPhysicalMonitors.argtypes = [wintypes.DWORD, ctypes.POINTER(PHYSICAL_MONITOR)]

    monitores = []
    PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                              ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    def _cb(hmon, hdc, rect, lp):
        monitores.append(hmon)
        return True
    cb = PROC(_cb)
    user32.EnumDisplayMonitors(None, None, cb, 0)

    lido, ajustou = None, False
    for hmon in monitores:
        n = wintypes.DWORD()
        if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hmon, ctypes.byref(n)) or not n.value:
            continue
        lista = (PHYSICAL_MONITOR * n.value)()
        if not dxva2.GetPhysicalMonitorsFromHMONITOR(hmon, n.value, lista):
            continue
        try:
            for pm in lista:
                mn, at, mx = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
                if not dxva2.GetMonitorBrightness(pm.hPhysicalMonitor, ctypes.byref(mn),
                                                  ctypes.byref(at), ctypes.byref(mx)):
                    continue
                faixa = max(1, mx.value - mn.value)
                if valor is None:
                    if lido is None:
                        lido = round((at.value - mn.value) * 100 / faixa)
                elif dxva2.SetMonitorBrightness(pm.hPhysicalMonitor, mn.value + round(valor * faixa / 100)):
                    ajustou = True
        finally:
            dxva2.DestroyPhysicalMonitors(n.value, lista)
    return lido if valor is None else ajustou


class Energia:
    """Brilho da tela e suspensão (com timer)."""

    def __init__(self, teste=False):
        self.teste = teste
        self.trava = threading.Lock()
        self.timer = None
        self.fim = 0.0
        self.avisar = lambda msg: None      # o servidor troca por uma função que avisa os celulares
        self.brilho_teste = 50

    # ---- brilho ----
    def ler_brilho(self):
        if self.teste:
            return self.brilho_teste
        if sys.platform != "win32":
            return None
        try:   # notebook / tela embutida
            cod, saida = _powershell("(Get-WmiObject -Namespace root/wmi -Class WmiMonitorBrightness "
                                     "-ErrorAction Stop | Select-Object -First 1).CurrentBrightness")
            if cod == 0 and saida.isdigit():
                return int(saida)
        except Exception:
            pass
        try:   # monitor externo
            return _brilho_ddc()
        except Exception:
            return None

    def definir_brilho(self, valor):
        valor = max(0, min(100, int(valor)))
        if self.teste:
            print(f"   [teste] brilho {valor}")
            self.brilho_teste = valor
            return valor
        if sys.platform != "win32":
            return None
        try:
            cod, _ = _powershell("(Get-WmiObject -Namespace root/wmi -Class WmiMonitorBrightnessMethods "
                                 f"-ErrorAction Stop | Select-Object -First 1).WmiSetBrightness(1, {valor})")
            if cod == 0:
                return valor
        except Exception:
            pass
        try:
            if _brilho_ddc(valor):
                return valor
        except Exception:
            pass
        return None

    # ---- suspender ----
    def restante(self):
        with self.trava:
            return max(0, int(self.fim - time.time())) if self.fim else 0

    def agendar(self, minutos):
        with self.trava:
            if self.timer:
                self.timer.cancel()
            minutos = max(0, min(600, int(minutos)))
            espera = minutos * 60 if minutos else 1.5    # "agora": dá tempo de avisar o celular
            self.fim = time.time() + espera
            self.timer = threading.Timer(espera, self._disparar)
            self.timer.daemon = True
            self.timer.start()
        if minutos:
            print(f"  .. PC vai suspender em {minutos} min")
        else:
            print("  .. Suspendendo o PC")

    def cancelar(self):
        with self.trava:
            if self.timer:
                self.timer.cancel()
            self.timer, self.fim = None, 0.0
        print("  .. Suspensão cancelada")

    def _disparar(self):
        with self.trava:
            self.timer, self.fim = None, 0.0
        self.avisar({"t": "susp", "resta": 0})
        self.suspender_agora()

    def suspender_agora(self):
        if self.teste:
            print("   [teste] suspender")
            return
        try:
            if sys.platform == "win32":
                import ctypes
                ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
            elif sys.platform == "darwin":
                subprocess.run(["pmset", "sleepnow"])
            else:
                subprocess.run(["systemctl", "suspend"])
        except Exception as e:
            print("  !! Não consegui suspender:", e)


# ---------------------------------------------------------------------------
# Servidor (HTTP + WebSocket, só com a biblioteca padrão do Python)
# ---------------------------------------------------------------------------

class ConexaoWS:
    def __init__(self, sock, buffer=b""):
        self.sock, self.buf = sock, buffer
        self.trava_envio = threading.Lock()

    def _ler(self, n):
        while len(self.buf) < n:
            parte = self.sock.recv(65536)
            if not parte:
                raise ConnectionError
            self.buf += parte
        dados, self.buf = self.buf[:n], self.buf[n:]
        return dados

    def receber(self):
        b1, b2 = self._ler(2)
        op, mascarado, tam = b1 & 0x0F, b2 & 0x80, b2 & 0x7F
        if tam == 126:
            tam = struct.unpack(">H", self._ler(2))[0]
        elif tam == 127:
            tam = struct.unpack(">Q", self._ler(8))[0]
        if tam > 1_000_000:
            raise ConnectionError
        mascara = self._ler(4) if mascarado else b"\0\0\0\0"
        dados = self._ler(tam)
        if mascarado:
            dados = bytes(b ^ mascara[i % 4] for i, b in enumerate(dados))
        return op, dados

    def enviar(self, texto, op=0x1):
        dados = texto.encode("utf-8") if isinstance(texto, str) else texto
        n = len(dados)
        if n < 126:
            cab = bytes([0x80 | op, n])
        elif n < 65536:
            cab = bytes([0x80 | op, 126]) + struct.pack(">H", n)
        else:
            cab = bytes([0x80 | op, 127]) + struct.pack(">Q", n)
        with self.trava_envio:
            self.sock.sendall(cab + dados)


class ConexaoRemota:
    """Um celular que chega pela ponte: parece uma ConexaoWS para o resto do programa."""

    def __init__(self, ponte, cid):
        self.ponte, self.cid = ponte, cid
        self.fila = []
        self.tem = threading.Condition()
        self.fechada = False

    def entregar(self, texto):
        with self.tem:
            self.fila.append(texto)
            self.tem.notify()

    def fechar(self):
        with self.tem:
            self.fechada = True
            self.tem.notify()

    def receber(self):
        with self.tem:
            while not self.fila and not self.fechada:
                self.tem.wait()
            if not self.fila:
                raise ConnectionError
            return 0x1, self.fila.pop(0).encode("utf-8")

    def enviar(self, texto, op=0x1):
        if op != 0x1:
            return
        if isinstance(texto, bytes):
            texto = texto.decode("utf-8")
        self.ponte.enviar(json.dumps({"c": self.cid, "m": texto}))


class ClienteWS(ConexaoWS):
    """WebSocket do lado de quem conecta (o PC na ponte): os quadros saem mascarados."""

    def enviar(self, texto, op=0x1):
        dados = texto.encode("utf-8") if isinstance(texto, str) else texto
        n = len(dados)
        if n < 126:
            cab = bytes([0x80 | op, 0x80 | n])
        elif n < 65536:
            cab = bytes([0x80 | op, 0x80 | 126]) + struct.pack(">H", n)
        else:
            cab = bytes([0x80 | op, 0x80 | 127]) + struct.pack(">Q", n)
        mascara = os.urandom(4)
        corpo = bytes(b ^ mascara[i % 4] for i, b in enumerate(dados))
        with self.trava_envio:
            self.sock.sendall(cab + mascara + corpo)


class Ponte:
    """Mantém o PC ligado na ponte do Cloudflare e repassa os celulares de fora para o servidor."""

    def __init__(self, servidor):
        self.srv = servidor
        self.ws = None
        self.remotos = {}
        self.estado = "desligada"
        self.ligada = threading.Event()

    def enviar(self, texto):
        ws = self.ws
        if ws:
            try:
                ws.enviar(texto)
            except OSError:
                pass

    def ligar(self, sim=True):
        if sim:
            self.ligada.set()
        else:
            self.ligada.clear()
            ws, self.ws = self.ws, None
            if ws:
                try:
                    ws.sock.close()
                except OSError:
                    pass

    def rodar(self):
        espera = 2
        while True:
            self.ligada.wait()
            self.estado = "conectando"
            try:
                self._uma_vez()
                espera = 2
            except Exception as e:
                if self.ligada.is_set():
                    print("  .. ponte caiu:", e)
            for c in list(self.remotos.values()):
                c.fechar()
            self.remotos.clear()
            self.ws = None
            self.estado = "desligada" if not self.ligada.is_set() else "sem internet"
            time.sleep(espera)
            espera = min(espera * 2, 30)

    def _uma_vez(self):
        import ssl
        cfg = remoto_config()
        bruto = socket.create_connection((PONTE, 443), timeout=15)
        bruto.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock = ssl.create_default_context().wrap_socket(bruto, server_hostname=PONTE)
        chave = base64.b64encode(os.urandom(16)).decode()
        sock.sendall((f"GET /pc/{cfg['sala']}?chave={cfg['chave_pc']} HTTP/1.1\r\nHost: {PONTE}\r\n"
                      "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Key: {chave}\r\nSec-WebSocket-Version: 13\r\n"
                      f"User-Agent: TouchCell/{VERSAO}\r\n\r\n").encode())
        dados = b""
        while b"\r\n\r\n" not in dados:
            parte = sock.recv(4096)
            if not parte:
                raise ConnectionError("fechou")
            dados += parte
        cab, _, resto = dados.partition(b"\r\n\r\n")
        if b" 101 " not in cab.split(b"\r\n")[0]:
            raise ConnectionError(cab.split(b"\r\n")[0].decode("latin-1"))
        sock.settimeout(None)
        ws = ClienteWS(sock, resto)
        self.ws = ws
        self.estado = "conectada"
        print("  ✓ Ponte ligada: o celular controla o PC de qualquer rede.")
        # a página do controle que o celular abre pela ponte é a desta versão
        ws.enviar(json.dumps({"t": "pagina", "html": PAGINA_CELULAR.replace("{{VERSAO}}", VERSAO)}))

        def manter():
            while self.ws is ws:
                time.sleep(25)
                try:
                    ws.enviar("ping")
                except OSError:
                    break
        threading.Thread(target=manter, daemon=True).start()

        while True:
            op, dados = ws.receber()
            if op == 0x8:
                raise ConnectionError("ponte fechou")
            if op == 0x9:
                ws.enviar(dados, op=0xA)
                continue
            if op != 0x1 or dados == b"pong":
                continue
            try:
                m = json.loads(dados.decode("utf-8"))
            except ValueError:
                continue
            cid = m.get("c")
            if not cid:
                continue
            if m.get("abriu"):
                con = ConexaoRemota(self, cid)
                self.remotos[cid] = con
                threading.Thread(target=self.srv.sessao, args=(con, "fora de casa", True), daemon=True).start()
            elif m.get("fechou"):
                con = self.remotos.pop(cid, None)
                if con:
                    con.fechar()
            elif "m" in m:
                con = self.remotos.get(cid)
                if con:
                    con.entregar(m["m"])


def remoto_config():
    """Sala na ponte, chave do PC e chave dos celulares (criadas uma vez e guardadas)."""
    cfg = ler_config()
    mudou = False
    for campo, tam in (("sala", 16), ("chave_pc", 32), ("token", 24)):
        if len(str(cfg.get(campo, ""))) < tam * 2:
            cfg[campo] = os.urandom(tam).hex()
            mudou = True
    if mudou:
        salvar_config(cfg)
    return cfg


def url_remota():
    cfg = remoto_config()
    return f"https://{PONTE}/s/{cfg['sala']}/?k={cfg['token']}"


class Servidor(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, endereco, executor, codigo, url, energia):
        super().__init__(endereco, Atendente)
        self.executor, self.codigo, self.url = executor, codigo, url
        self.energia = energia
        self.porta = endereco[1]
        self.conectados = 0
        self.conexoes = set()
        self.ponte = None
        self.trava = threading.Lock()
        energia.avisar = self.avisar_todos

    def avisar_todos(self, msg):
        texto = json.dumps(msg)
        with self.trava:
            alvos = list(self.conexoes)
        for ws in alvos:
            try:
                ws.enviar(texto)
            except OSError:
                pass

    def tratar_energia(self, ws, msg):
        """Roda numa thread separada: brilho pode demorar um pouco."""
        t, en = msg.get("t"), self.energia
        try:
            if t == "brilho_ler":
                ws.enviar(json.dumps({"t": "brilho", "v": en.ler_brilho()}))
            elif t == "brilho":
                v = en.definir_brilho(_num(msg.get("v"), 100))
                self.avisar_todos({"t": "brilho", "v": v})
            elif t == "suspender":
                en.agendar(_num(msg.get("min"), 600))
                self.avisar_todos({"t": "susp", "resta": en.restante(), "agora": not msg.get("min")})
            elif t == "cancelar_susp":
                en.cancelar()
                self.avisar_todos({"t": "susp", "resta": 0})
            elif t == "encerrar":
                print("  Encerrado pelo celular.")
                threading.Timer(0.5, lambda: os._exit(0)).start()
        except Exception as e:
            print("  !! Erro em brilho/energia:", e)


class Atendente(socketserver.BaseRequestHandler):
    def handle(self):
        sock = self.request
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        dados = b""
        try:
            while b"\r\n\r\n" not in dados:
                parte = sock.recv(4096)
                if not parte or len(dados) > 65536:
                    return
                dados += parte
        except OSError:
            return
        cab, _, resto = dados.partition(b"\r\n\r\n")
        linhas = cab.decode("latin-1").split("\r\n")
        partes = linhas[0].split(" ")
        if len(partes) < 2:
            return
        rota = partes[1].split("?")[0]
        cabecalhos = {}
        for l in linhas[1:]:
            if ":" in l:
                k, v = l.split(":", 1)
                cabecalhos[k.strip().lower()] = v.strip()
        local = self.client_address[0] in ("127.0.0.1", "::1")

        if rota == "/ws" and cabecalhos.get("upgrade", "").lower() == "websocket":
            self.websocket(sock, cabecalhos, resto)
        elif rota == "/":
            self.responder(200, "text/html; charset=utf-8", PAGINA_CELULAR.replace("{{VERSAO}}", VERSAO))
        elif rota == "/info":
            # usado pelo app Touch Cell do celular para achar o PC na rede
            self.responder(200, "application/json", json.dumps(
                {"app": "touchcell", "tipo": "pc", "nome": nome_pc(), "versao": VERSAO,
                 "porta": self.server.porta}))
        elif rota == "/pc" and local:
            pagina = (PAGINA_PC.replace("{{URL}}", self.server.url)
                      .replace("{{CODIGO}}", self.server.codigo)
                      .replace("{{VERSAO}}", VERSAO)
                      .replace("{{DATA}}", data_da_versao())
                      .replace("{{AVISO}}", ATUALIZACAO["aviso"].replace("<", "&lt;")))
            self.responder(200, "text/html; charset=utf-8", pagina)
        elif rota == "/status" and local:
            self.responder(200, "application/json",
                           json.dumps({"conectados": self.server.conectados,
                                       "ip": ip_local(), "porta": self.server.porta}))
        elif rota == "/firewall" and local:
            self.responder(200, "application/json", json.dumps({"ok": firewall_liberado()}))
        elif rota == "/firewall/liberar" and local:
            ok = liberar_firewall(self.server.porta)
            if ok:
                print("  ✓ Touch Cell liberado no Firewall do Windows.")
            self.responder(200, "application/json", json.dumps({"ok": ok}))
        elif rota == "/nome" and local:
            from urllib.parse import urlsplit, parse_qs
            novo = parse_qs(urlsplit(partes[1]).query).get("v", [None])[0]
            if novo is not None:
                c = ler_config(); c["nome"] = novo.strip()[:40]; salvar_config(c)
                # celulares já conectados guardam o nome novo
                if c.get("remoto", True):
                    self.server.avisar_todos({"t": "remoto", "url": url_remota(), "nome": nome_pc()})
            self.responder(200, "application/json", json.dumps({"nome": nome_pc()}))
        elif rota == "/remoto" and local:
            p = self.server.ponte
            self.responder(200, "application/json", json.dumps(
                {"ativo": ler_config().get("remoto", True), "estado": p.estado if p else "desligada",
                 "url": url_remota()}))
        elif rota in ("/remoto/ligar", "/remoto/desligar") and local:
            ligar = rota == "/remoto/ligar"
            c = ler_config(); c["remoto"] = ligar; salvar_config(c)
            if self.server.ponte:
                self.server.ponte.ligar(ligar)
            self.responder(200, "application/json", json.dumps({"ativo": ligar}))
        elif rota == "/inicio" and local:
            self.responder(200, "application/json", json.dumps({"ok": inicio_automatico()}))
        elif rota in ("/inicio/ligar", "/inicio/desligar") and local:
            ligar = rota.endswith("ligar") and not rota.endswith("desligar")
            ok = ligar_inicio(ligar)
            c = ler_config(); c["inicio_recusado"] = not ligar; salvar_config(c)
            self.responder(200, "application/json", json.dumps({"ok": ok, "ativo": inicio_automatico()}))
        elif rota == "/sair" and local:
            # sem a janela preta, é por aqui que o Touch Cell é fechado
            self.responder(200, "application/json", json.dumps({"ok": True}))
            threading.Timer(0.3, lambda: os._exit(0)).start()
        else:
            self.responder(404, "text/plain; charset=utf-8", "Não encontrado")

    def responder(self, cod, tipo, corpo):
        corpo = corpo.encode("utf-8")
        status = {200: "OK", 404: "Not Found"}[cod]
        cab = (f"HTTP/1.1 {cod} {status}\r\nContent-Type: {tipo}\r\n"
               f"Content-Length: {len(corpo)}\r\nCache-Control: no-store\r\n"
               f"Connection: close\r\n\r\n").encode()
        try:
            self.request.sendall(cab + corpo)
        except OSError:
            pass

    def websocket(self, sock, cabecalhos, resto):
        chave = cabecalhos.get("sec-websocket-key", "")
        aceite = base64.b64encode(hashlib.sha1((chave + WS_GUID).encode()).digest()).decode()
        sock.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                      "Connection: Upgrade\r\n"
                      f"Sec-WebSocket-Accept: {aceite}\r\n\r\n").encode())
        self.server.sessao(ConexaoWS(sock, resto), self.client_address[0], False)


class _Sessao:
    def sessao(self, ws, ip, remoto):
        """Conversa com um celular, venha ele do Wi-Fi ou da ponte (remoto).
        Entra com o código de 4 números ou com a chave longa do QR "Fora de casa"."""
        srv = self
        autorizado = False
        try:
            while True:
                op, dados = ws.receber()
                if op == 0x8:          # fechar
                    break
                if op == 0x9:          # ping
                    ws.enviar(dados, op=0xA)
                    continue
                if op != 0x1:
                    continue
                try:
                    msg = json.loads(dados.decode("utf-8"))
                except ValueError:
                    continue
                if not autorizado:
                    k = str(msg.get("k", ""))
                    token = remoto_config()["token"]
                    valido = k == srv.codigo or k == token
                    if msg.get("t") == "auth" and valido:
                        autorizado = True
                        with srv.trava:
                            srv.conectados += 1
                        with srv.trava:
                            srv.conexoes.add(ws)
                        ws.enviar(json.dumps({"t": "ok", "pc": nome_pc(),
                                              "susp": srv.energia.restante()}))
                        if ler_config().get("remoto", True):
                            # o app do celular guarda isto para usar fora de casa
                            ws.enviar(json.dumps({"t": "remoto", "url": url_remota(), "nome": nome_pc()}))
                        print(f"  >> Celular conectado ({ip})")
                    else:
                        ws.enviar(json.dumps({"t": "erro"}))
                        print(f"  !! Tentativa com código errado ({ip})")
                        break
                    continue
                if msg.get("t") == "ping":
                    ws.enviar('{"t":"pong"}')
                    continue
                if msg.get("t") in ("brilho_ler", "brilho", "suspender", "cancelar_susp", "encerrar"):
                    threading.Thread(target=srv.tratar_energia, args=(ws, msg), daemon=True).start()
                    continue
                try:
                    srv.executor.tratar(msg)
                except Exception as e:
                    print("  !! Erro ao executar ação:", e)
        except (ConnectionError, OSError):
            pass
        finally:
            if remoto and not ws.fechada:
                ws.ponte.enviar(json.dumps({"c": ws.cid, "fechar": True}))
            if autorizado:
                srv.executor.soltar_tudo()
                with srv.trava:
                    srv.conectados -= 1
                    srv.conexoes.discard(ws)
                print(f"  << Celular desconectado ({ip})")


Servidor.sessao = _Sessao.sessao


# ---------------------------------------------------------------------------
# Início
# ---------------------------------------------------------------------------

def ip_local():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def ler_config():
    try:
        with open(ARQ_CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def salvar_config(cfg):
    try:
        with open(ARQ_CONFIG, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
    except OSError:
        pass


def nome_pc():
    """Nome que aparece no celular (dá pra trocar na página do PC)."""
    return (str(ler_config().get("nome", "")).strip() or socket.gethostname())[:40]


def carregar_codigo(novo=False):
    cfg = ler_config()
    codigo = str(cfg.get("codigo", ""))
    if novo or not (codigo.isdigit() and len(codigo) == 4):
        codigo = f"{random.SystemRandom().randint(0, 9999):04d}"
        cfg["codigo"] = codigo
        salvar_config(cfg)
    return codigo


# ---------------------------------------------------------------------------
# Firewall do Windows e busca pelo celular
# ---------------------------------------------------------------------------

def _nome_regra():
    # um nome por Python (o portátil e o instalado são programas diferentes pro Firewall)
    h = hashlib.sha1(os.path.normcase(sys.executable).encode("utf-8")).hexdigest()[:6]
    return f"Touch Cell {h}"


def firewall_liberado():
    """True se a regra do Touch Cell já existe. None se não for Windows."""
    if sys.platform != "win32":
        return None
    try:
        r = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule",
                            "name=" + _nome_regra()], capture_output=True, timeout=8,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except Exception:
        return False


def _script_firewall(porta):
    exe = sys.executable.replace("'", "''")
    nome = _nome_regra()
    return "\n".join([
        "$ErrorActionPreference = 'SilentlyContinue'",
        f"Get-NetFirewallApplicationFilter -Program '{exe}' | Get-NetFirewallRule | Where-Object Direction -eq Inbound | Remove-NetFirewallRule",
        f"Remove-NetFirewallRule -Name '{nome}*'",
        f"New-NetFirewallRule -Name '{nome} a' -DisplayName '{nome}' -Direction Inbound -Action Allow -Program '{exe}' -Profile Any",
        f"New-NetFirewallRule -Name '{nome} t' -DisplayName '{nome}' -Direction Inbound -Action Allow -Protocol TCP -LocalPort {porta}-{porta + 9} -Profile Any",
        f"New-NetFirewallRule -Name '{nome} u' -DisplayName '{nome}' -Direction Inbound -Action Allow -Protocol UDP -LocalPort {PORTA_BUSCA} -Profile Any",
    ])


def liberar_firewall(porta):
    """Libera o Touch Cell em todas as redes (incl. Wi-Fi 'Pública').
    Já como administrador: cria as regras direto, em silêncio e na hora — mais
    confiável que abrir outro processo (no arranque pela tarefa agendada o
    'runas' às vezes não concluía e a regra não ficava). Sem admin: pede UAC 1x."""
    if sys.platform != "win32":
        return False
    script = _script_firewall(porta)
    cod = base64.b64encode(script.encode("utf-16-le")).decode()
    if _tc_is_admin():
        try:
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                            "-EncodedCommand", cod], capture_output=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            pass
        return bool(firewall_liberado())
    import ctypes
    r = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", "powershell.exe",
        f"-NoProfile -WindowStyle Hidden -EncodedCommand {cod}", None, 0)
    if r <= 32:          # o usuário clicou em "Não" no aviso do Windows
        return False
    for _ in range(20):  # espera a regra aparecer
        time.sleep(0.5)
        if firewall_liberado():
            return True
    return False


def vigia_firewall(porta, parar):
    """Quando é admin, confere a cada ~2,5 min se a regra do Firewall continua lá e
    recria sozinho se alguém/algo tirou. É o que impede o celular de 'perder' o PC
    na LAN e cair pro 'fora de casa' sem motivo."""
    if sys.platform != "win32":
        return
    while not parar.is_set():
        parar.wait(150)
        if parar.is_set():
            break
        try:
            if _tc_is_admin() and firewall_liberado() is False:
                liberar_firewall(porta)
        except Exception:
            pass


TAREFA_INICIO = "Touch Cell"


def _schtasks(*args):
    return subprocess.run(["schtasks", *args], capture_output=True, timeout=15,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def inicio_automatico():
    """True se o Touch Cell abre sozinho quando o Windows liga. None se não for Windows."""
    if sys.platform != "win32":
        return None
    try:
        return _schtasks("/Query", "/TN", TAREFA_INICIO).returncode == 0
    except Exception:
        return False


def ligar_inicio(ligar=True):
    """Tarefa do Windows: ao entrar no Windows, abre o Touch Cell escondido e já como
    administrador (sem perguntar toda vez). Precisa estar rodando como administrador."""
    if sys.platform != "win32":
        return False
    try:
        if not ligar:
            _schtasks("/Delete", "/TN", TAREFA_INICIO, "/F")
            return True
        exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.exists(exe):
            exe = sys.executable
        # pelo PowerShell para poder rodar na bateria e sem limite de tempo (o schtasks não deixa)
        q = lambda s: "'" + s.replace("'", "''") + "'"
        args = subprocess.list2cmdline([os.path.abspath(__file__), "--inicio"])
        script = "; ".join([
            f"$a = New-ScheduledTaskAction -Execute {q(exe)} -Argument {q(args)} -WorkingDirectory {q(PASTA)}",
            "$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME",
            "$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Highest",
            "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
            "-ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -Priority 4",
            f"Register-ScheduledTask -TaskName {q(TAREFA_INICIO)} -Action $a -Trigger $t -Principal $p "
            "-Settings $s -Force | Out-Null",
        ])
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0 and inicio_automatico()
    except Exception:
        return False


def ja_aberto(porta):
    """Se o Touch Cell já está rodando neste PC (escondido), devolve a porta dele."""
    for p in range(porta, porta + 10):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{p}/info", timeout=0.5) as r:
                if json.loads(r.read().decode("utf-8")).get("tipo") == "pc":
                    return p
        except Exception:
            continue
    return None


def abrir_como_admin(argv):
    """Em alguns PCs o Windows só deixa mexer o mouse se o Touch Cell for administrador.
    Pede a permissão (UAC) e reabre. True se a cópia de administrador foi aberta."""
    if sys.platform != "win32":
        return False
    import ctypes
    try:
        if ctypes.windll.shell32.IsUserAnAdmin():
            return False
    except Exception:
        return False
    print("  Pedindo permissão de administrador (clique em SIM na janela do Windows)...")
    params = subprocess.list2cmdline([os.path.abspath(__file__), "--sem-atualizar"] + argv)
    # pythonw: a cópia de administrador roda sem janela preta (fecha-se pela página do PC)
    exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(exe):
        exe = sys.executable
    r = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, PASTA, 1)
    if r <= 32:          # clicou em "Não": segue sem, pode não mexer o mouse em alguns PCs
        print("  Sem permissão de administrador: em alguns PCs o mouse pode não se mexer.\n")
        return False
    # fecha esta janela preta também
    janela = ctypes.windll.kernel32.GetConsoleWindow()
    if janela:
        ctypes.windll.user32.PostMessageW(janela, 0x0010, 0, 0)   # WM_CLOSE
    return True


def responder_busca(porta, parar):
    """Responde ao app do celular que pergunta 'tem Touch Cell aí?' pela rede (UDP)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("0.0.0.0", PORTA_BUSCA))
    except OSError:
        return
    s.settimeout(1)
    while not parar.is_set():
        try:
            dados, de = s.recvfrom(512)
        except socket.timeout:
            continue
        except OSError:
            break
        if dados.startswith(b"touchcell?"):
            resposta = json.dumps({"app": "touchcell", "tipo": "pc", "nome": nome_pc(),
                                   "versao": VERSAO, "porta": porta}).encode()
            try:
                s.sendto(resposta, de)
            except OSError:
                pass
    s.close()


# ---------------------------------------------------------------------------
# Atualização automática
# ---------------------------------------------------------------------------

def _versao_tupla(v):
    try:
        return tuple(int(x) for x in str(v).strip().split("."))
    except ValueError:
        return (0,)


def _baixar(nome, limite=4):
    url = URL_ATUALIZACAO + nome + "?t=" + str(int(time.time()))
    req = urllib.request.Request(url, headers={"User-Agent": "TouchCell/" + VERSAO,
                                               "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=limite) as r:
        return r.read()


ATUALIZACAO = {"aviso": ""}   # o que aconteceu ao procurar atualização (mostrado na página do PC)


def data_da_versao():
    """Quando esta versão começou a rodar neste PC (atualizada sozinha ou baixada)."""
    cfg = ler_config()
    if cfg.get("versao") != VERSAO or not cfg.get("versao_data"):
        cfg["versao"] = VERSAO
        cfg["versao_data"] = time.strftime("%d/%m/%Y às %H:%M")
        salvar_config(cfg)
    return cfg["versao_data"]


def verificar_atualizacao(argv):
    """Procura versão nova no GitHub e, se houver, instala sozinho e reinicia."""
    print("  Procurando atualizações...", end=" ", flush=True)
    try:
        info = json.loads(_baixar("versao.json", limite=8).decode("utf-8"))
        nova = str(info.get("versao", "0"))
    except Exception as e:
        print("sem conexão, seguindo com a versão atual.")
        ATUALIZACAO["aviso"] = f"Não consegui procurar atualização (sem internet?: {e})"
        return False
    if _versao_tupla(nova) <= _versao_tupla(VERSAO):
        print(f"você já tem a versão mais nova ({VERSAO}).")
        ATUALIZACAO["aviso"] = "✓ É a versão mais nova"
        return False

    print()
    print(f"  >>> Atualizando da versão {VERSAO} para a {nova}...")
    for linha in info.get("novidades", []):
        print(f"      - {linha}")

    try:
        codigo = _baixar("mouse_toque.py", limite=20)
        texto = codigo.decode("utf-8")
        if "APP_NOME" not in texto:
            raise ValueError("arquivo inesperado")
        compile(texto, "mouse_toque.py", "exec")   # confere se não veio corrompido
    except Exception as e:
        print(f"  Não consegui baixar a atualização ({e}). Seguindo com a atual.\n")
        ATUALIZACAO["aviso"] = f"A versão {nova} existe, mas não consegui baixar ({e})"
        return False

    atual = os.path.abspath(__file__)
    backup = os.path.join(PASTA, "mouse_toque_anterior.py")
    try:
        with open(atual, "rb") as f:
            antigo = f.read()
        with open(backup, "wb") as f:
            f.write(antigo)
        with open(atual, "wb") as f:
            f.write(codigo)
    except OSError as e:
        print(f"  Não consegui salvar a atualização ({e}). Seguindo com a atual.\n")
        ATUALIZACAO["aviso"] = (f"A versão {nova} existe, mas a pasta do Touch Cell não deixa salvar ({e}). "
                                "Tire a pasta de Arquivos de Programas ou abra como administrador.")
        return False

    print(f"  Atualizado para a versão {nova}! Reiniciando...\n")
    resultado = subprocess.call([sys.executable, atual, "--sem-atualizar", "--atualizou"] + argv)
    sys.exit(resultado)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--sem-atualizar" not in argv and "--teste" not in argv:
        verificar_atualizacao(argv)
    teste = "--teste" in argv
    if sys.platform == "win32":
        # aberto pelo Agendador do Windows o programa começa com prioridade baixa e a seta trava:
        # sobe para "acima do normal" (é leve, só repassa os toques)
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            k32.SetPriorityClass.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
            k32.SetPriorityClass(k32.GetCurrentProcess(), 0x8000)
        except Exception:
            pass
    cfg = ler_config()
    if "--atualizou" in argv:
        ATUALIZACAO["aviso"] = "✓ Acabou de se atualizar sozinho"
    if ATUALIZACAO["aviso"]:          # guarda para a janela de administrador mostrar também
        cfg["aviso_atualizacao"] = ATUALIZACAO["aviso"]; salvar_config(cfg)
    else:
        ATUALIZACAO["aviso"] = cfg.get("aviso_atualizacao", "")
    porta = PORTA_PADRAO
    if "--porta" in argv:
        try:
            porta = int(argv[argv.index("--porta") + 1])
        except (IndexError, ValueError):
            pass
    aberto = None if teste else ja_aberto(porta)
    if aberto:           # já está rodando: só mostra a página de novo
        print("  O Touch Cell já está aberto. Mostrando a página dele...")
        webbrowser.open(f"http://127.0.0.1:{aberto}/pc")
        try:
            import ctypes
            janela = ctypes.windll.kernel32.GetConsoleWindow()
            if janela:
                ctypes.windll.user32.PostMessageW(janela, 0x0010, 0, 0)
        except Exception:
            pass
        sys.exit(0)
    if not teste and abrir_como_admin([a for a in argv if a not in ("--sem-atualizar", "--atualizou")]):
        sys.exit(0)

    codigo = carregar_codigo("--novo-codigo" in argv)
    executor = Executor(criar_controle(teste))
    energia = Energia(teste)
    ip = ip_local()

    servidor = None
    for p in range(porta, porta + 10):
        try:
            url = f"http://{ip}:{p}/?k={codigo}"
            servidor = Servidor(("0.0.0.0", p), executor, codigo, url, energia)
            porta = p
            break
        except OSError:
            continue
    if servidor is None:
        print("Não consegui abrir nenhuma porta. Feche outros programas e tente de novo.")
        sys.exit(1)

    linha = "=" * 58
    print(linha)
    print(f"  {APP_NOME} v{VERSAO}")
    print(f"  {CREDITOS}")
    print(linha)
    print()
    print("  No celular (mesmo Wi-Fi), abra no navegador:")
    print()
    print(f"      {url}")
    print()
    print(f"  Código de acesso: {codigo}")
    print()
    print("  No app Touch Cell do celular, o PC aparece sozinho.")
    print()
    print("  Para encerrar, feche esta janela ou aperte Ctrl+C.")
    print(linha)

    parar = threading.Event()
    threading.Thread(target=responder_busca, args=(porta, parar), daemon=True).start()

    # fora de casa: liga na ponte (dá pra desligar na página do PC)
    servidor.ponte = Ponte(servidor)
    threading.Thread(target=servidor.ponte.rodar, daemon=True).start()
    if ler_config().get("remoto", True) and "--sem-ponte" not in argv:
        servidor.ponte.ligar()

    if not teste and _tc_is_admin():
        # Admin (via tarefa agendada ou UAC): garante a regra agora, em silêncio, e
        # deixa o vigia recriando se sumir. É o que acaba com o "perde o PC na LAN".
        def liberar_silencioso():
            if firewall_liberado() is False and liberar_firewall(porta):
                c = ler_config(); c["firewall_recusado"] = False; salvar_config(c)
        threading.Thread(target=liberar_silencioso, daemon=True).start()
        threading.Thread(target=vigia_firewall, args=(porta, parar), daemon=True).start()
    elif not teste and firewall_liberado() is False and not ler_config().get("firewall_recusado"):
        def pedir():
            print("\n  Liberando o Touch Cell no Firewall do Windows...")
            print("  Clique em SIM na janela do Windows que vai aparecer.")
            if liberar_firewall(porta):
                print("  ✓ Pronto! O celular já consegue achar o PC em qualquer Wi-Fi.\n")
            else:
                print("  Não foi liberado. Dá pra fazer depois pelo botão na página do PC.\n")
                c = ler_config(); c["firewall_recusado"] = True; salvar_config(c)
        threading.Thread(target=pedir, daemon=True).start()

    # abre sozinho com o Windows (pode desligar pela página do PC)
    if not teste:
        cfg = ler_config()
        ativo = inicio_automatico()
        if (ativo is False and not cfg.get("inicio_recusado")) or (ativo and cfg.get("tarefa_v") != 2):
            def registrar():
                # v2: a tarefa da 1.21 rodava com prioridade baixa e a seta travava
                if ligar_inicio():
                    c = ler_config(); c["tarefa_v"] = 2; salvar_config(c)
            threading.Thread(target=registrar, daemon=True).start()

    # ao ligar o PC ele já fica pronto escondido, sem abrir a página
    if "--sem-navegador" not in argv and "--inicio" not in argv:
        threading.Timer(0.8, lambda: webbrowser.open(f"http://127.0.0.1:{porta}/pc")).start()

    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\n  Encerrado. Até mais!")
    finally:
        parar.set()
        servidor.server_close()


# ---------------------------------------------------------------------------
# Página do celular (o touchpad)
# ---------------------------------------------------------------------------

PAGINA_CELULAR = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no, viewport-fit=cover, interactive-widget=resizes-content">
<meta name="theme-color" content="#0f1115">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<title>Touch Cell</title>
<style>
:root{--bg:#0f1115;--pad:#171a21;--pad2:#1f232c;--borda:#2b303b;--txt:#e9ebf1;--sub:#8b93a4;--acc:#4f8cff;--ok:#2ecc71;--err:#ff5a5a;--warn:#f5b041}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;height:100%;background:var(--bg);color:var(--txt);font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;overscroll-behavior:none;-webkit-user-select:none;user-select:none;-webkit-touch-callout:none}
body{display:flex;flex-direction:column;height:100vh;height:100dvh;padding:env(safe-area-inset-top) 12px calc(env(safe-area-inset-bottom) + 6px);overflow:hidden}
header{display:flex;align-items:center;gap:10px;padding:10px 2px 8px}
header h1{font-size:17px;margin:0;font-weight:650;flex:1;letter-spacing:.2px}
.status{display:flex;align-items:center;gap:6px;font-size:12.5px;color:var(--sub);max-width:45%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.dot{width:9px;height:9px;border-radius:50%;background:var(--warn);flex:none}
.dot.ok{background:var(--ok)}.dot.off{background:var(--err)}
.icone{background:none;border:0;color:var(--txt);font-size:21px;padding:2px 4px;line-height:1}
#sincronizar{font-size:23px;padding:2px 8px}
#sincronizar.girando{animation:girar .7s linear}
@keyframes girar{to{transform:rotate(360deg)}}
#pad{flex:1;min-height:140px;background:var(--pad);border:1px solid var(--borda);border-radius:18px;position:relative;touch-action:none;overflow:hidden}
#pad.ativo{border-color:#3a4252}
#pad.com-foto #dica{color:#fff;text-shadow:0 1px 4px rgba(0,0,0,.95)}
#pad.com-foto #dica b{color:#fff}
.cartao{max-height:92vh;max-height:92dvh;overflow-y:auto}
#fundo{position:absolute;inset:0;background-size:cover;background-position:center;pointer-events:none;display:none}
.mini{background:var(--pad2);border:1px solid var(--borda);border-radius:10px;padding:7px 12px;font-size:13.5px;color:var(--txt)}
.mini.perigo{color:var(--err)}
.acoes{display:flex;gap:8px}
#msg-foto{color:var(--sub);font-size:12.5px;padding:0 0 6px}
.brilho-ctl{display:flex;align-items:center;gap:10px;padding:4px 0 8px}
.brilho-ctl input{flex:1;accent-color:var(--acc);height:28px}
.mini.passo{width:44px;height:44px;padding:0;font-size:20px}
#msg-brilho{color:var(--sub);font-size:12.5px;line-height:1.45;min-height:4px;padding-bottom:6px}
.subtitulo{margin:14px 0 4px;font-size:15px}
.dica-susp{margin:0 0 10px;color:var(--sub);font-size:12.5px;line-height:1.45}
.susp-grade{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}
.susp-grade .mini{height:44px;padding:0}
.mini.confirmar{background:var(--err);border-color:var(--err);color:#fff}
#susp-status{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:12px;padding:10px 12px;border-radius:12px;background:#2a2412;border:1px solid #5c4a17;font-size:14px}
#susp-status[hidden]{display:none}
#tv-desligar,#tv-turbo{display:none;padding-top:4px}
body.modo-tv #tv-desligar,body.modo-tv #tv-turbo{display:block}
.turbo-grande{width:100%;height:48px;margin:2px 0 6px;font-size:15px}
.turbo-anim{grid-template-columns:repeat(3,minmax(0,1fr))}
.tanim.sel,.tprot.sel{background:var(--acc);border-color:var(--acc);color:#fff}
.turbo-prot{grid-template-columns:repeat(2,minmax(0,1fr))}
#tv-turbo.sem-adb .tprot{opacity:.45;pointer-events:none}
#turbo-apps .linha{gap:10px}
#turbo-apps .linha span{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#turbo-apps .linha.off span{color:var(--sub);text-decoration:line-through}
#turbo-apps .mini{min-width:92px;height:40px}
#tv-turbo.sem-adb .turbo-grande,#tv-turbo.sem-adb .tanim,#tv-turbo.sem-adb #turbo-apps .mini{opacity:.45;pointer-events:none}
.tvd-outro{display:flex;align-items:center;gap:8px;margin-top:10px;font-size:14px;color:var(--sub)}
.tvd-outro label{flex:1}
.tvd-outro input{width:76px;height:44px;border-radius:10px;border:1px solid var(--borda);background:var(--pad);color:var(--txt);font-size:16px;text-align:center;-webkit-user-select:text;user-select:text}
.tvd-outro .mini{height:44px}
#tvd-status{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:12px;padding:10px 12px;border-radius:12px;background:#2a2412;border:1px solid #5c4a17;font-size:14px}
#tvd-status[hidden]{display:none}
#susp-mini{color:var(--warn);font-size:12px}
body.modo-tv #btn-energia,body.modo-tv [data-pc],body.modo-tv [data-tvx],body.modo-tv .botoes{display:none}
#tv-ctl{display:none}
#controle{display:none;flex:1;min-height:0;flex-direction:column;gap:10px;overflow-y:auto;padding-bottom:4px}
#btn-modo{display:none}
body.modo-tv #btn-modo{display:block}
body.modo-tv:not(.modo-mouse) #pad,body.modo-tv:not(.modo-mouse) #tv-ctl{display:none}
body.modo-tv:not(.modo-mouse) #controle{display:flex}
body.digitando #controle{display:none}
.ctl-topo{display:grid;grid-template-columns:3fr 1fr;gap:8px}
#tv-power{display:flex;align-items:center;justify-content:center;gap:8px;width:100%;height:42px;border-radius:14px;border:1px solid #5c2a2a;background:#2a1717;color:#ff8a80;font-size:15px;font-weight:600;flex:none}
#tv-power.confirmar{background:var(--err);border-color:var(--err);color:#fff}
.turbo-tela{margin-top:14px}
.ctl-topo .tv-btn{height:48px;display:flex;align-items:center;justify-content:center;gap:8px;font-size:16px}
.ctl-mic{background:#1d2a44 !important;border-color:#2f4570 !important}
.dpad{width:min(78vw,300px);aspect-ratio:1/1;margin:2px auto;border-radius:50%;background:#2a2f3a;border:1px solid #363c49;display:grid;grid-template-columns:1fr 1.5fr 1fr;grid-template-rows:1fr 1.5fr 1fr;flex:none}
.dpad .dp{height:auto;background:transparent;border:0;border-radius:50%;font-size:22px;color:#c9cfdb}
.dpad .cima{grid-area:1/2}.dpad .esq{grid-area:2/1}.dpad .dir{grid-area:2/3}.dpad .baixo{grid-area:3/2}
.dpad .ok{grid-area:2/2;margin:2%;background:#14171d;border:1px solid #363c49;color:#fff;font-size:26px;font-weight:800}
.dpad .dp.ativo{background:transparent;color:var(--acc)}
.dpad .ok.ativo{background:var(--acc);color:#fff}
.apps{display:flex;flex-wrap:wrap;gap:8px}
.ctl-espaco{flex:1;min-height:0}
.app-btn{flex:1 1 auto;height:40px;padding:0 12px;background:#f1f2f4;color:#14171d;border:0;border-radius:999px;font-size:13.5px;font-weight:700}
.app-btn:active{background:var(--acc);color:#fff}
.apps.com-icones{display:grid;grid-template-columns:repeat(3,minmax(0,1fr))}
.apps.com-icones .app-btn{height:auto;aspect-ratio:16/9;border-radius:12px;padding:0 6px}
.app-btn.icone{height:auto;aspect-ratio:16/9;padding:0;overflow:hidden;border-radius:12px;background:#000}
.app-btn.icone img{width:100%;height:100%;object-fit:cover;display:block}
body.modo-tv #tv-ctl{display:flex;flex-direction:column;gap:8px;margin-top:8px}
body.modo-tv.digitando #tv-ctl{display:none}
.tv-linha1{display:grid;grid-template-columns:1.4fr 1fr 1fr;gap:8px}
.tv-entrada{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px;font-size:14px !important}
.tv-linha2{display:grid;grid-template-columns:3fr 1fr;gap:8px}
.tv-btn{height:56px;background:var(--pad2);border:1px solid var(--borda);border-radius:14px;font-size:15px;touch-action:none}
.tv-linha1 .tv-btn{height:72px;font-size:17px;font-weight:600}
.tv-voltar{background:#1d2a44;border-color:#2f4570;font-size:20px !important}
.vol-grupo{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));border:1px solid var(--borda);border-radius:14px;overflow:hidden}
.vol-grupo .tv-btn{border:0;border-radius:0;border-right:1px solid var(--borda)}
.vol-grupo .tv-btn:last-child{border-right:0}
.tv-btn.ativo{background:var(--acc);border-color:var(--acc);color:#fff}
.tv-linha2>.tv-btn{font-size:22px}
#aviso{position:fixed;left:50%;bottom:calc(env(safe-area-inset-bottom) + 90px);transform:translateX(-50%);background:#2a2f3a;color:var(--txt);border:1px solid var(--borda);padding:10px 16px;border-radius:12px;font-size:14px;z-index:20;max-width:90vw;text-align:center;opacity:0;transition:opacity .3s;pointer-events:none}
#aviso.mostrar{opacity:1}
#dica{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:7px;color:var(--sub);font-size:13px;text-align:center;pointer-events:none;transition:opacity .8s;padding:20px;line-height:1.45}
#dica b{color:var(--txt);font-size:15px;font-weight:600;margin-bottom:4px}
#dica.some{opacity:0}
.botoes{display:grid;grid-template-columns:1fr .5fr 1fr;gap:8px;margin-top:8px}
button{font:inherit;color:var(--txt)}
.botoes button,.teclas button,.barra button{background:var(--pad2);border:1px solid var(--borda);border-radius:14px;touch-action:none}
.botoes button{height:60px;font-size:14px;color:var(--sub)}
.botoes button.ativo,.teclas button.ativo,.barra button.ativo{background:var(--acc);border-color:var(--acc);color:#fff}
.barra{display:flex;gap:8px;margin-top:8px}
.barra button{flex:1;height:42px;font-size:14px}
#teclado{display:none;margin-top:8px}
#teclado.aberto{display:block}
#digitar{width:100%;height:46px;border-radius:12px;border:1px solid var(--borda);background:var(--pad);color:var(--txt);font-size:16px;padding:0 14px;outline:none;-webkit-user-select:text;user-select:text}
#digitar:focus{border-color:var(--acc)}
.teclas{display:grid;grid-template-columns:repeat(5,1fr);gap:6px;margin-top:8px}
.teclas button{height:40px;font-size:13px;padding:0}
footer{text-align:center;font-size:11px;color:var(--sub);padding:7px 0 0;opacity:.85}
.folha{position:fixed;inset:0;background:rgba(5,7,10,.72);display:none;align-items:flex-end;justify-content:center;z-index:10}
.folha.aberta{display:flex}
.cartao{background:#181b22;border:1px solid var(--borda);border-radius:20px 20px 0 0;width:100%;max-width:520px;padding:20px 18px calc(env(safe-area-inset-bottom) + 20px)}
.cartao h2{margin:0 0 14px;font-size:17px}
.linha{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 0;border-bottom:1px solid #22262f;font-size:14.5px}
.linha:last-of-type{border-bottom:0}
.linha input[type=range]{width:46%;accent-color:var(--acc)}
.linha input[type=checkbox]{width:22px;height:22px;accent-color:var(--acc)}
.valor{color:var(--sub);font-size:12.5px;min-width:30px;text-align:right}
.ok-btn{width:100%;height:48px;border-radius:14px;border:0;background:var(--acc);color:#fff;font-size:15px;font-weight:600;margin-top:14px}
.creditos{margin-top:14px;text-align:center;color:var(--sub);font-size:12.5px;line-height:1.5}
#cod-input{width:100%;height:56px;font-size:28px;text-align:center;letter-spacing:12px;border-radius:14px;border:1px solid var(--borda);background:var(--pad);color:var(--txt);outline:none;-webkit-user-select:text;user-select:text}
#cod-msg{color:var(--sub);font-size:13.5px;margin:0 0 12px;line-height:1.45}
#cod-msg.erro{color:var(--err)}
body.digitando header,body.digitando footer,body.digitando .botoes{display:none}
body.digitando #pad{min-height:56px}
body.digitando #dica{display:none}
body.digitando .barra{margin-top:6px}
body.digitando .barra button{height:34px;font-size:13px}
body.digitando #teclado{margin-top:6px}
body.digitando #digitar{height:40px}
body.digitando .teclas{gap:5px;margin-top:6px}
body.digitando .teclas button{height:34px;font-size:12.5px}
</style>
</head>
<body>
<header>
  <h1>Touch Cell</h1>
  <div class="status"><span class="dot" id="dot"></span><span id="status-txt">Conectando…</span></div>
  <button class="icone" id="sincronizar" aria-label="Sincronizar">⟳</button>
  <button class="icone" id="abrir-config" aria-label="Ajustes">⚙︎</button>
</header>

<div id="controle">
  <button id="tv-power" aria-label="Desligar a TV"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M12 3v9"></path><path d="M6.3 6.3a8 8 0 1 0 11.4 0"></path></svg><span id="tv-power-txt">Desligar a TV</span></button>
  <div class="apps">
    <button class="app-btn" data-app="YouTube">YouTube</button>
    <button class="app-btn" data-app="Netflix">Netflix</button>
    <button class="app-btn" data-app="Prime Video">Prime Video</button>
    <button class="app-btn" data-app="Globoplay">Globoplay</button>
    <button class="app-btn" data-app="Disney">Disney+</button>
  </div>
  <div class="ctl-topo">
    <button class="tv-btn ctl-mic" data-acao="mic"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"></rect><path d="M5 11a7 7 0 0 0 14 0"></path><path d="M12 18v3"></path></svg> Falar</button>
    <button class="tv-btn" data-acao="config" aria-label="Configurações da TV">⚙︎</button>
  </div>
  <div class="ctl-espaco"></div>
  <div class="tv-linha2">
    <div class="vol-grupo" role="group" aria-label="Volume">
      <button class="tv-btn" data-acao="voldown" data-repete aria-label="Diminuir volume">Vol −</button>
      <button class="tv-btn" data-acao="mute">Mudo</button>
      <button class="tv-btn" data-acao="volup" data-repete aria-label="Aumentar volume">Vol +</button>
    </div>
    <button class="tv-btn" data-acao="playpause" aria-label="Tocar ou pausar">⏯︎</button>
  </div>
  <div class="tv-linha1">
    <button class="tv-btn tv-voltar" data-acao="esc">← Voltar</button>
    <button class="tv-btn" data-acao="win">⌂ Início</button>
    <button class="tv-btn tv-entrada" data-acao="entrada" aria-label="Entrada (HDMI)"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 4h5a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-5"></path><path d="M3 12h11"></path><path d="M10 8l4 4-4 4"></path></svg><span>Entrada</span></button>
  </div>
  <div class="dpad">
    <button class="tv-btn dp cima" data-acao="up" data-repete aria-label="Para cima">▲</button>
    <button class="tv-btn dp esq" data-acao="left" data-repete aria-label="Para a esquerda">◀</button>
    <button class="tv-btn dp ok" data-acao="ok">OK</button>
    <button class="tv-btn dp dir" data-acao="right" data-repete aria-label="Para a direita">▶</button>
    <button class="tv-btn dp baixo" data-acao="down" data-repete aria-label="Para baixo">▼</button>
  </div>
</div>

<div id="pad">
  <div id="fundo"></div>
  <div id="dica">
    <b>Deslize para mover o mouse</b>
    Toque = clique &nbsp;•&nbsp; 2 dedos tocando = clique direito<br>
    2 dedos deslizando = rolar<br>
    Toque duplo e segure = arrastar
  </div>
</div>

<div class="botoes">
  <button data-b="l">Esquerdo</button>
  <button data-b="m">Meio</button>
  <button data-b="r">Direito</button>
</div>

<div id="tv-ctl">
  <div class="tv-linha1">
    <button class="tv-btn tv-voltar" data-acao="esc">← Voltar</button>
    <button class="tv-btn" data-acao="win">⌂ Início</button>
    <button class="tv-btn tv-entrada" data-acao="entrada" aria-label="Entrada (HDMI)"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 4h5a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-5"></path><path d="M3 12h11"></path><path d="M10 8l4 4-4 4"></path></svg><span>Entrada</span></button>
  </div>
  <div class="tv-linha2">
    <div class="vol-grupo" role="group" aria-label="Volume">
      <button class="tv-btn" data-acao="voldown" data-repete aria-label="Diminuir volume">Vol −</button>
      <button class="tv-btn" data-acao="mute">Mudo</button>
      <button class="tv-btn" data-acao="volup" data-repete aria-label="Aumentar volume">Vol +</button>
    </div>
    <button class="tv-btn" data-acao="playpause" aria-label="Tocar ou pausar">⏯︎</button>
  </div>
</div>

<div class="barra">
  <button id="btn-teclado">⌨︎ Teclado</button>
  <button id="btn-modo">Modo mouse</button>
  <button id="btn-energia">☀︎ Brilho e energia <span id="susp-mini"></span></button>
</div>

<div id="teclado">
  <input id="digitar" type="text" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false" enterkeyhint="send" placeholder="Toque aqui e digite no PC">
  <div class="teclas">
    <button data-k="esc" data-tvx>Esc</button>
    <button data-k="tab" data-pc>Tab</button>
    <button data-k="up" data-pc>↑</button>
    <button data-k="backspace">⌫</button>
    <button data-k="enter">Enter</button>
    <button data-k="ctrl+c" data-pc>Copiar</button>
    <button data-k="left" data-pc>←</button>
    <button data-k="down" data-pc>↓</button>
    <button data-k="right" data-pc>→</button>
    <button data-k="ctrl+v" data-pc>Colar</button>
    <button data-k="ctrl+z" data-pc>Desfazer</button>
    <button data-k="alt+tab" data-pc>Alt+Tab</button>
    <button data-k="win" data-tvx>Iniciar</button>
    <button data-k="delete" data-pc>Del</button>
    <button data-k="f11" data-pc>Tela cheia</button>
    <button data-k="voldown" data-tvx>Vol −</button>
    <button data-k="mute" data-tvx>Mudo</button>
    <button data-k="volup" data-tvx>Vol +</button>
    <button data-k="playpause">⏯︎</button>
    <button data-k="next">⏭︎</button>
  </div>
</div>

<footer>Criado pelos irmãos Joel Andrade e Isaque Andrade</footer>
<div id="aviso" role="status"></div>

<div class="folha" id="config">
  <div class="cartao">
    <h2>Ajustes</h2>
    <div class="linha"><span>Velocidade do mouse</span><input type="range" id="c-sens" min="0.5" max="4" step="0.1"><span class="valor" id="v-sens"></span></div>
    <div class="linha"><span>Aceleração</span><input type="checkbox" id="c-acel"></div>
    <div class="linha"><span>Velocidade da rolagem</span><input type="range" id="c-rol" min="0.5" max="8" step="0.5"><span class="valor" id="v-rol"></span></div>
    <div class="linha"><span>Inverter rolagem</span><input type="checkbox" id="c-inv"></div>
    <div class="linha"><span>Tocar para clicar</span><input type="checkbox" id="c-toque"></div>
    <div class="linha"><span>Vibrar ao clicar</span><input type="checkbox" id="c-vib"></div>
    <div class="linha"><span>Foto de fundo</span><span class="acoes"><button class="mini" id="foto-escolher">Escolher</button><button class="mini perigo" id="foto-remover">Remover</button></span></div>
    <div id="msg-foto"></div>
    <div class="linha"><span>Transparência da foto</span><input type="range" id="c-transp" min="0" max="95" step="5"><span class="valor" id="v-transp"></span></div>
    <input type="file" id="foto-arquivo" accept="image/*" hidden>
    <div id="tv-desligar">
      <h3 class="subtitulo">Desligar a TV</h3>
      <div class="susp-grade">
        <button class="mini tvd" data-min="0" id="tvd-agora">Agora</button>
        <button class="mini tvd" data-min="30">30 min</button>
        <button class="mini tvd" data-min="60">1 hora</button>
        <button class="mini tvd" data-min="120">2 horas</button>
      </div>
      <div class="tvd-outro">
        <label for="tvd-min">Outro tempo (minutos)</label>
        <input id="tvd-min" type="number" inputmode="numeric" min="1" max="600" placeholder="45">
        <button class="mini" id="tvd-ok">Programar</button>
      </div>
      <div id="tvd-status" hidden>
        <span id="tvd-texto"></span>
        <button class="mini perigo" id="tvd-cancelar">Cancelar</button>
      </div>
    </div>
    <div id="tv-turbo">
      <h3 class="subtitulo">⚡ Turbo TV</h3>
      <p class="dica-susp" id="turbo-mem">Memória: …</p>
      <p class="dica-susp turbo-sem-adb" id="turbo-sem-adb" hidden>Precisa do <b>Controle completo</b> ativo na TV.</p>
      <button class="mini turbo-grande" id="turbo-limpar">🧹 Limpar memória agora</button>
      <div class="linha"><span>Animações</span></div>
      <div class="susp-grade turbo-anim">
        <button class="mini tanim" data-v="1">Normal</button>
        <button class="mini tanim" data-v="0.5">Rápidas</button>
        <button class="mini tanim" data-v="0">Desligadas</button>
      </div>
      <div class="linha"><span>Papel de parede e Modo ambiente</span></div>
      <div class="susp-grade turbo-anim turbo-prot">
        <button class="mini tprot" data-on="1">Ligado</button>
        <button class="mini tprot" data-on="0">Desligado</button>
      </div>
      <p class="dica-susp">Desligado, a TV não sai mais do vídeo pausado pra mostrar fotos (proteção de tela e Modo ambiente).</p>
      <h3 class="subtitulo">Apps da TV</h3>
      <p class="dica-susp">Desative os apps que você não usa: eles param de rodar escondidos e a TV fica mais leve. Dá pra reativar quando quiser.</p>
      <div id="turbo-apps"></div>
      <h3 class="subtitulo turbo-tela">💡 Imagem sumiu?</h3>
      <p class="dica-susp">Se a tela ficar preta mas o som continuar, reinicia a TV inteira (volta em cerca de 1 minuto).</p>
      <button class="mini turbo-grande" id="tv-tela">🔄 Reiniciar a TV</button>
    </div>
    <div id="app-atualizar" hidden>
      <h3 class="subtitulo">Atualização do app</h3>
      <p class="dica-susp" id="app-versao"></p>
      <p class="dica-susp">O app envia relatórios de erro (modelo do aparelho, versões e o erro, sem dados pessoais) para corrigir problemas.</p>
      <button class="mini turbo-grande" id="app-procurar">🔍 Procurar atualização</button>
    </div>
    <button class="ok-btn" id="fechar-config">Pronto</button>
    <div class="creditos">Touch Cell {{VERSAO}}<br>Criado pelos irmãos <b>Joel Andrade</b> e <b>Isaque Andrade</b></div>
  </div>
</div>

<div class="folha" id="energia">
  <div class="cartao">
    <h2>Brilho e energia</h2>
    <div class="linha"><span>Brilho da tela</span><span class="valor" id="v-brilho">…</span></div>
    <div class="brilho-ctl">
      <button class="mini passo" id="brilho-menos" aria-label="Diminuir brilho">−</button>
      <input type="range" id="e-brilho" min="0" max="100" step="5" value="50" aria-label="Brilho da tela">
      <button class="mini passo" id="brilho-mais" aria-label="Aumentar brilho">+</button>
    </div>
    <div id="msg-brilho"></div>
    <h3 class="subtitulo">Suspender o PC</h3>
    <p class="dica-susp">O PC entra em repouso e acorda ao mexer no mouse ou no teclado dele.</p>
    <div class="susp-grade">
      <button class="mini susp" data-min="0" id="susp-agora">Agora</button>
      <button class="mini susp" data-min="15">15 min</button>
      <button class="mini susp" data-min="30">30 min</button>
      <button class="mini susp" data-min="60">1 hora</button>
    </div>
    <div id="susp-status" hidden>
      <span id="susp-texto"></span>
      <button class="mini perigo" id="susp-cancelar">Cancelar</button>
    </div>
    <h3 class="subtitulo">Encerrar o Touch Cell no PC</h3>
    <p class="dica-susp">Fecha o programa no PC. Para usar de novo, abra o Touch Cell no PC.</p>
    <button class="mini perigo" id="encerrar-pc" style="width:100%">Encerrar</button>
    <button class="ok-btn" id="fechar-energia">Pronto</button>
  </div>
</div>

<div class="folha" id="codigo">
  <div class="cartao">
    <h2>Código de acesso</h2>
    <p id="cod-msg">Digite o código de 4 números que aparece na tela do PC.</p>
    <input id="cod-input" type="tel" inputmode="numeric" maxlength="4" autocomplete="off">
    <button class="ok-btn" id="cod-ok">Conectar</button>
  </div>
</div>

<script>
(function(){
"use strict";

// ---------- armazenamento (opcional; funciona mesmo se falhar) ----------
function ler(k, padrao){ try{ const v = localStorage.getItem("mt_"+k); return v===null ? padrao : JSON.parse(v); }catch(e){ return padrao; } }
function gravar(k, v){ try{ localStorage.setItem("mt_"+k, JSON.stringify(v)); }catch(e){} }

const cfg = Object.assign({sens:1.6, acel:true, rol:3, inv:false, toque:true, vib:true, transp:40}, ler("cfg", {}));

// ---------- código de acesso ----------
const params = new URLSearchParams(location.search);
let codigo = params.get("k") || ler("codigo", "");
if (params.get("k")) gravar("codigo", codigo);

// ---------- conexão ----------
const dot = document.getElementById("dot"), statusTxt = document.getElementById("status-txt");
let ws = null, pronto = false, bloqueado = false, timerReconexao = null, ultimaResposta = 0;

function status(tipo, texto){ dot.className = "dot " + tipo; statusTxt.textContent = texto; }

// ---------- leitor de erros (só dentro do app do celular novo) ----------
const ultimoRelato = {}; let caiuEm = 0;
function relatar(tipo, texto){
  try{
    if (!(window.TouchCellApp && TouchCellApp.relatar)) return;
    const agora = Date.now(); if (agora - (ultimoRelato[tipo] || 0) < 15000) return;   // cada tipo no máximo 1 a cada 15 s
    ultimoRelato[tipo] = agora;
    TouchCellApp.relatar(tipo, String(texto).slice(0, 3000) + " · modo=" + (document.body.classList.contains("modo-tv") ? "tv" : "pc"));
  }catch(_){}
}
window.addEventListener("error", function(e){ relatar("js", (e.message || "") + " @" + (e.lineno || "?") + ":" + (e.colno || "?")); });

function conectar(){
  if (bloqueado) return;
  if (!codigo){ pedirCodigo(); return; }
  clearTimeout(timerReconexao);
  if (ws && ws.readyState === 0) return;   // já está tentando
  status("", "Conectando…");
  let este;
  // no Wi-Fi: ws://IP/ws · fora de casa (pela ponte): wss://ponte/s/<sala>/ws
  const enderecoWS = (location.protocol === "https:" ? "wss://" : "ws://") + location.host +
                     location.pathname.replace(/\/[^\/]*$/, "") + "/ws";
  try { este = new WebSocket(enderecoWS); } catch(e){ agendar(); return; }
  ws = este;
  setTimeout(function(){ if (este === ws && este.readyState === 0) reconectar(); }, 5000);  // demorou demais
  este.onopen = function(){ if (este === ws) este.send(JSON.stringify({t:"auth", k:codigo})); };
  este.onmessage = function(e){
    if (este !== ws) return;
    let m; try{ m = JSON.parse(e.data); }catch(_){ return; }
    ultimaResposta = Date.now();
    if (m.t === "ok"){ pronto = true; if (caiuEm){ relatar("conexao-voltou", "ficou fora " + Math.round((Date.now() - caiuEm)/1000) + " s"); caiuEm = 0; } status("ok", m.pc ? "Conectado a " + m.pc : "Conectado"); if (window.mtSusp) window.mtSusp(m.susp || 0); if (window.mtModo) window.mtModo(!!m.tv); }
    else if (m.t === "aviso"){ if (window.mtAviso) window.mtAviso(m.s); }
    else if (m.t === "remoto"){ try{ if (window.TouchCellApp && TouchCellApp.salvarRemoto) TouchCellApp.salvarRemoto(m.nome || "", m.url || ""); }catch(_){} }
    else if (m.t === "brilho"){ if (window.mtBrilho) window.mtBrilho(m.v); }
    else if (m.t === "turbo"){ if (window.mtTurbo) window.mtTurbo(m); }
    else if (m.t === "susp"){ if (window.mtSusp) window.mtSusp(m.resta || 0, m.agora); }
    else if (m.t === "erro"){ pronto = false; bloqueado = true; gravar("codigo", ""); codigo = ""; pedirCodigo("Código incorreto. Confira na tela do PC."); }
  };
  este.onclose = function(e){
    if (este !== ws) return;
    if (pronto && !caiuEm){ caiuEm = Date.now(); relatar("conexao-caiu", "código " + (e && e.code) + " " + ((e && e.reason) || "")); }
    pronto = false;
    if (!bloqueado){ status("off", "Desconectado — tentando de novo…"); agendar(); }
  };
  este.onerror = function(){ try{ este.close(); }catch(_){} };
}
function agendar(){ clearTimeout(timerReconexao); timerReconexao = setTimeout(conectar, 1500); }

// Fecha a conexão atual (mesmo que pareça aberta) e abre uma nova
function reconectar(){
  const velho = ws; ws = null; pronto = false;
  if (velho){ velho.onclose = velho.onerror = velho.onmessage = velho.onopen = null; try{ velho.close(); }catch(e){} }
  conectar();
}

function enviar(o){
  if (pronto && ws && ws.readyState === 1) ws.send(JSON.stringify(o));
  else if (!bloqueado && (!ws || ws.readyState > 1)) conectar();
}

// Ao voltar para a página, sempre reconecta: o celular costuma derrubar
// a conexão em segundo plano sem avisar.
document.addEventListener("visibilitychange", function(){ if (!document.hidden) reconectar(); });
window.addEventListener("pageshow", function(e){ if (e.persisted) reconectar(); });
window.addEventListener("online", reconectar);

// Batimento: se o PC parar de responder, reconecta sozinho
setInterval(function(){
  if (document.hidden || !pronto || !ws || ws.readyState !== 1) return;
  if (Date.now() - ultimaResposta > 7000){ status("off", "Sem resposta — reconectando…"); reconectar(); return; }
  try{ ws.send('{"t":"ping"}'); }catch(e){ reconectar(); }
}, 2500);

function vibrar(ms){ if (cfg.vib && navigator.vibrate) try{ navigator.vibrate(ms); }catch(e){} }

// ---------- envio agrupado (uma mensagem por quadro de tela) ----------
let mx=0, my=0, rx=0, ry=0, sx=0, sy=0, srx=0, sry=0, agendado=false, ultimoDespacho=0;
// fora de casa (pela ponte, https) a internet é mais lenta: manda no máximo ~30 por segundo e
// espera a anterior sair antes de mandar outra, somando o movimento (sem fila, sem a seta atrasar)
const PELA_PONTE = location.protocol === "https:";
function agendarEnvio(){
  if (agendado) return;
  agendado = true;
  if (PELA_PONTE) setTimeout(despachar, Math.max(0, 33 - (Date.now() - ultimoDespacho)));
  else requestAnimationFrame(despachar);
}
function despachar(){
  agendado = false;
  if (PELA_PONTE){
    const espera = 33 - (Date.now() - ultimoDespacho);
    if (espera > 0 || (ws && ws.bufferedAmount > 1024)){
      agendado = true; setTimeout(despachar, Math.max(espera, 8)); return;
    }
    ultimoDespacho = Date.now();
  }
  let x = mx + rx, y = my + ry; mx = my = 0;
  const ix = Math.trunc(x), iy = Math.trunc(y); rx = x - ix; ry = y - iy;
  if (ix || iy) enviar({t:"m", x:ix, y:iy});
  let a = sx + srx, b = sy + sry; sx = sy = 0;
  const ia = Math.trunc(a), ib = Math.trunc(b); srx = a - ia; sry = b - ib;
  if (ia || ib) enviar({t:"s", x:ia, y:ib});
}

// ---------- touchpad ----------
const pad = document.getElementById("pad"), dica = document.getElementById("dica");
let gesto = null, ultimaPos = null, ultimoT = 0, dedosAntes = 0, ultimoToqueEsq = 0;

function media(lista){
  let x = 0, y = 0;
  for (let i = 0; i < lista.length; i++){ x += lista[i].clientX; y += lista[i].clientY; }
  return {x: x / lista.length, y: y / lista.length};
}

pad.addEventListener("touchstart", function(e){
  e.preventDefault();
  const agora = performance.now(), n = e.touches.length;
  if (!gesto){
    gesto = {inicio:agora, maxDedos:n, moveu:0, arrastando:false,
             podeArrastar: n === 1 && (agora - ultimoToqueEsq) < 300};
    dica.classList.add("some");
    pad.classList.add("ativo");
  } else {
    gesto.maxDedos = Math.max(gesto.maxDedos, n);
  }
  ultimaPos = media(e.touches); ultimoT = agora; dedosAntes = n;
}, {passive:false});

pad.addEventListener("touchmove", function(e){
  e.preventDefault();
  if (!gesto) return;
  const agora = performance.now(), n = e.touches.length, p = media(e.touches);
  if (n !== dedosAntes){ ultimaPos = p; dedosAntes = n; ultimoT = agora; return; }
  const dx = p.x - ultimaPos.x, dy = p.y - ultimaPos.y, dt = Math.max(1, agora - ultimoT);
  ultimaPos = p; ultimoT = agora;
  const dist = Math.hypot(dx, dy);
  gesto.moveu += dist;
  if (n === 1 && gesto.maxDedos === 1){
    if (gesto.podeArrastar && !gesto.arrastando && gesto.moveu > 6){
      gesto.arrastando = true; enviar({t:"d", b:"l"}); vibrar(15);
    }
    const vel = dist / dt;
    const f = cfg.sens * (cfg.acel ? Math.min(1 + vel * 0.9, 4) : 1);
    mx += dx * f; my += dy * f; agendarEnvio();
  } else if (n === 2){
    const k = cfg.rol * (cfg.inv ? -1 : 1);
    sy += dy * k; sx += -dx * k; agendarEnvio();
  }
}, {passive:false});

function fimDoToque(e){
  e.preventDefault();
  if (!gesto) return;
  if (e.touches.length > 0){ ultimaPos = media(e.touches); dedosAntes = e.touches.length; return; }
  const agora = performance.now(), dur = agora - gesto.inicio;
  let foiToqueEsq = false;
  if (gesto.arrastando){
    enviar({t:"u", b:"l"});
  } else if (e.type !== "touchcancel" && cfg.toque && gesto.moveu < 12 && dur < 300){
    const b = gesto.maxDedos === 1 ? "l" : (gesto.maxDedos === 2 ? "r" : "m");
    enviar({t:"c", b:b}); vibrar(10);
    foiToqueEsq = (b === "l");
  }
  ultimoToqueEsq = foiToqueEsq ? agora : 0;
  gesto = null;
  pad.classList.remove("ativo");
}
pad.addEventListener("touchend", fimDoToque, {passive:false});
pad.addEventListener("touchcancel", fimDoToque, {passive:false});

// ---------- botões do mouse (segurar = manter apertado) ----------
document.querySelectorAll(".botoes button").forEach(function(btn){
  const b = btn.dataset.b;
  let apertado = false;
  function soltar(){ if (apertado){ apertado = false; btn.classList.remove("ativo"); enviar({t:"u", b:b}); } }
  btn.addEventListener("pointerdown", function(e){ e.preventDefault(); apertado = true; btn.classList.add("ativo"); enviar({t:"d", b:b}); vibrar(10); });
  btn.addEventListener("pointerup", soltar);
  btn.addEventListener("pointercancel", soltar);
  btn.addEventListener("lostpointercapture", soltar);
  btn.addEventListener("contextmenu", function(e){ e.preventDefault(); });
});

// ---------- teclado ----------
const painel = document.getElementById("teclado"), btnTeclado = document.getElementById("btn-teclado");
const campo = document.getElementById("digitar");
const SENTINELA = "\u200B";   // caractere invisível para detectar o apagar com o campo vazio
let anterior = SENTINELA;
campo.value = SENTINELA;

btnTeclado.addEventListener("click", function(){
  const abrir = !painel.classList.contains("aberto");
  painel.classList.toggle("aberto", abrir);
  btnTeclado.classList.toggle("ativo", abrir);
  if (abrir) setTimeout(function(){ campo.focus(); }, 50); else campo.blur();
});

// ---------- ajuste da tela quando o teclado do celular abre ----------
let alturaCheia = 0, larguraBase = 0;
function ajustarTela(){
  const vv = window.visualViewport;
  if (window.innerWidth !== larguraBase){ larguraBase = window.innerWidth; alturaCheia = 0; }  // girou a tela
  const h = vv ? vv.height : window.innerHeight;
  alturaCheia = Math.max(alturaCheia, h, window.innerHeight);
  const tecladoAberto = document.activeElement === campo && h < alturaCheia * 0.8;
  document.body.classList.toggle("digitando", tecladoAberto);
  document.body.style.height = h + "px";
  window.scrollTo(0, 0);
}
if (window.visualViewport){
  window.visualViewport.addEventListener("resize", ajustarTela);
  window.visualViewport.addEventListener("scroll", ajustarTela);
}
window.addEventListener("resize", ajustarTela);
window.addEventListener("orientationchange", function(){ setTimeout(ajustarTela, 300); });
campo.addEventListener("focus", function(){ setTimeout(ajustarTela, 100); setTimeout(ajustarTela, 400); });
campo.addEventListener("blur", function(){ setTimeout(ajustarTela, 100); });
ajustarTela();

function reiniciarCampo(){ campo.value = SENTINELA; anterior = SENTINELA; }

campo.addEventListener("input", function(){
  const novo = campo.value;
  let p = 0;
  while (p < anterior.length && p < novo.length && anterior[p] === novo[p]) p++;
  const apagar = anterior.length - p, inserir = novo.slice(p).replace(/\u200B/g, "");
  if (apagar > 0) enviar({t:"k", k:"backspace", n:apagar});
  if (inserir) enviar({t:"txt", s:inserir});
  anterior = novo;
  if (!novo.startsWith(SENTINELA)) reiniciarCampo();
});
campo.addEventListener("keydown", function(e){
  if (e.key === "Enter"){ e.preventDefault(); enviar({t:"k", k:"enter"}); reiniciarCampo(); }
});

document.querySelectorAll(".teclas button").forEach(function(btn){
  btn.addEventListener("pointerdown", function(e){
    e.preventDefault();
    btn.classList.add("ativo"); vibrar(8);
    enviar({t:"k", k:btn.dataset.k});
  });
  const tirar = function(){ btn.classList.remove("ativo"); };
  btn.addEventListener("pointerup", tirar);
  btn.addEventListener("pointercancel", tirar);
  btn.addEventListener("pointerleave", tirar);
});

// ---------- ajustes ----------
const folhaCfg = document.getElementById("config");
const el = function(id){ return document.getElementById(id); };
function mostrarValores(){ el("v-sens").textContent = cfg.sens.toFixed(1) + "×"; el("v-rol").textContent = cfg.rol.toFixed(1) + "×"; el("v-transp").textContent = cfg.transp + "%"; }
el("c-sens").value = cfg.sens; el("c-acel").checked = cfg.acel; el("c-rol").value = cfg.rol;
el("c-inv").checked = cfg.inv; el("c-toque").checked = cfg.toque; el("c-vib").checked = cfg.vib; el("c-transp").value = cfg.transp;
mostrarValores();
function salvarCfg(){
  cfg.sens = parseFloat(el("c-sens").value); cfg.acel = el("c-acel").checked;
  cfg.rol = parseFloat(el("c-rol").value); cfg.inv = el("c-inv").checked;
  cfg.toque = el("c-toque").checked; cfg.vib = el("c-vib").checked;
  cfg.transp = parseInt(el("c-transp").value, 10) || 0;
  mostrarValores(); gravar("cfg", cfg); aplicarFundo();
}
["c-sens","c-acel","c-rol","c-inv","c-toque","c-vib","c-transp"].forEach(function(id){ el(id).addEventListener("input", salvarCfg); el(id).addEventListener("change", salvarCfg); });
el("abrir-config").addEventListener("click", function(){
  folhaCfg.classList.add("aberta");
  if (document.body.classList.contains("modo-tv")) enviar({t:"turbo_ler"});
});
el("fechar-config").addEventListener("click", function(){ folhaCfg.classList.remove("aberta"); });
folhaCfg.addEventListener("click", function(e){ if (e.target === folhaCfg) folhaCfg.classList.remove("aberta"); });

// ---------- foto de fundo do touchpad ----------
const fundo = el("fundo"), msgFoto = el("msg-foto");
let fotoAtual = ler("foto", "");
function aplicarFundo(){
  if (fotoAtual){
    fundo.style.backgroundImage = 'url("' + fotoAtual + '")';
    fundo.style.opacity = String(1 - cfg.transp / 100);
    fundo.style.display = "block";
    pad.classList.add("com-foto");
  } else {
    fundo.style.backgroundImage = ""; fundo.style.display = "none";
    pad.classList.remove("com-foto");
  }
  el("foto-remover").style.display = fotoAtual ? "" : "none";
}
function salvarFoto(dados){
  try{ localStorage.setItem("mt_foto", JSON.stringify(dados)); return true; }catch(e){ return false; }
}
function reduzirFoto(img, lado, qualidade){
  const esc = Math.min(1, lado / Math.max(img.naturalWidth, img.naturalHeight));
  const c = document.createElement("canvas");
  c.width = Math.round(img.naturalWidth * esc); c.height = Math.round(img.naturalHeight * esc);
  c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
  return c.toDataURL("image/jpeg", qualidade);
}
el("foto-escolher").addEventListener("click", function(){ el("foto-arquivo").click(); });
el("foto-arquivo").addEventListener("change", function(){
  const arq = this.files && this.files[0]; this.value = "";
  if (!arq) return;
  msgFoto.textContent = "Carregando foto…";
  const url = URL.createObjectURL(arq), img = new Image();
  img.onload = function(){
    URL.revokeObjectURL(url);
    let dados = reduzirFoto(img, 1280, 0.82);
    let ok = salvarFoto(dados);
    if (!ok){ dados = reduzirFoto(img, 800, 0.65); ok = salvarFoto(dados); }
    fotoAtual = dados; aplicarFundo();
    msgFoto.textContent = ok ? "" : "A foto aparece agora, mas o navegador não deixou guardar para a próxima vez.";
  };
  img.onerror = function(){ URL.revokeObjectURL(url); msgFoto.textContent = "Não consegui abrir essa imagem."; };
  img.src = url;
});
el("foto-remover").addEventListener("click", function(){
  fotoAtual = ""; try{ localStorage.removeItem("mt_foto"); }catch(e){}
  msgFoto.textContent = ""; aplicarFundo();
});
aplicarFundo();

// ---------- brilho e energia ----------
const folhaEn = el("energia"), slBrilho = el("e-brilho"), vBrilho = el("v-brilho"), msgBrilho = el("msg-brilho");
let timerBrilho = null;
function mandarBrilho(v){
  v = Math.max(0, Math.min(100, Math.round(v)));
  slBrilho.value = v; vBrilho.textContent = v + "%";
  clearTimeout(timerBrilho);
  timerBrilho = setTimeout(function(){ enviar({t:"brilho", v:v}); }, 250);
}
window.mtBrilho = function(v){
  if (v === null || v === undefined){
    vBrilho.textContent = "—";
    msgBrilho.textContent = "Este monitor não deixa o computador mudar o brilho. Em monitor de mesa, ative a opção DDC/CI no menu do próprio monitor.";
    return;
  }
  msgBrilho.textContent = "";
  slBrilho.value = v; vBrilho.textContent = v + "%";
};
slBrilho.addEventListener("input", function(){ mandarBrilho(parseInt(slBrilho.value, 10)); });
el("brilho-menos").addEventListener("click", function(){ vibrar(8); mandarBrilho(parseInt(slBrilho.value, 10) - 10); });
el("brilho-mais").addEventListener("click", function(){ vibrar(8); mandarBrilho(parseInt(slBrilho.value, 10) + 10); });
el("btn-energia").addEventListener("click", function(){
  folhaEn.classList.add("aberta");
  msgBrilho.textContent = "";
  vBrilho.textContent = "…";
  enviar({t:"brilho_ler"});
});
el("fechar-energia").addEventListener("click", function(){ folhaEn.classList.remove("aberta"); });
folhaEn.addEventListener("click", function(e){ if (e.target === folhaEn) folhaEn.classList.remove("aberta"); });

// suspender (com confirmação no "Agora" e timer nos outros)
let fimSusp = 0, confirmaAte = 0;
const btnAgora = el("susp-agora");
function mmss(seg){ const m = Math.floor(seg / 60), s2 = seg % 60; return (m >= 60 ? Math.floor(m/60) + "h" + String(m%60).padStart(2,"0") : m) + ":" + String(s2).padStart(2,"0"); }
function mostrarSusp(){
  const resta = fimSusp ? Math.max(0, Math.round((fimSusp - Date.now()) / 1000)) : 0;
  const caixa = el("susp-status");
  const tvCaixa = el("tvd-status");
  if (resta > 0){
    tvCaixa.hidden = false;
    el("tvd-texto").textContent = resta <= 3 ? "Desligando a TV…" : "A TV vai desligar em " + mmss(resta);
  } else tvCaixa.hidden = true;
  if (resta > 0){
    caixa.hidden = false;
    el("susp-texto").textContent = resta <= 3 ? "Suspendendo o PC…" : "O PC vai suspender em " + mmss(resta);
    el("susp-mini").textContent = resta <= 3 ? "· suspendendo" : "· " + mmss(resta);
  } else {
    caixa.hidden = true; el("susp-mini").textContent = ""; fimSusp = 0;
  }
}
window.mtSusp = function(resta){ fimSusp = resta > 0 ? Date.now() + resta * 1000 : 0; mostrarSusp(); };
setInterval(function(){ if (fimSusp) mostrarSusp(); if (confirmaAte && Date.now() > confirmaAte){ confirmaAte = 0; btnAgora.textContent = "Agora"; btnAgora.classList.remove("confirmar"); } }, 1000);
document.querySelectorAll(".susp").forEach(function(btn){
  btn.addEventListener("click", function(){
    const min = parseInt(btn.dataset.min, 10);
    if (min === 0 && !confirmaAte){
      confirmaAte = Date.now() + 3500;
      btnAgora.textContent = "Confirmar"; btnAgora.classList.add("confirmar"); vibrar(20);
      return;
    }
    confirmaAte = 0; btnAgora.textContent = "Agora"; btnAgora.classList.remove("confirmar");
    vibrar(15);
    enviar({t:"suspender", min:min});
  });
});
el("susp-cancelar").addEventListener("click", function(){ vibrar(10); enviar({t:"cancelar_susp"}); });

// encerrar o programa do PC (toque duas vezes para confirmar)
let encerrarAte = 0;
el("encerrar-pc").addEventListener("click", function(){
  const b = el("encerrar-pc");
  if (Date.now() > encerrarAte){
    encerrarAte = Date.now() + 3500; b.textContent = "Toque de novo para encerrar"; vibrar(20);
    setTimeout(function(){ if (Date.now() > encerrarAte) b.textContent = "Encerrar"; }, 3600);
    return;
  }
  encerrarAte = 0; b.textContent = "Encerrar"; vibrar(15);
  enviar({t:"encerrar"});
  window.mtAviso("Touch Cell encerrado no PC");
});

// desligar a TV (nos ajustes, só no modo TV)
let tvdConfirma = 0;
const tvdAgora = el("tvd-agora");
function tvdResetar(){ tvdConfirma = 0; tvdAgora.textContent = "Agora"; tvdAgora.classList.remove("confirmar"); }
document.querySelectorAll(".tvd").forEach(function(btn){
  btn.addEventListener("click", function(){
    const min = parseInt(btn.dataset.min, 10);
    if (min === 0 && !tvdConfirma){
      tvdConfirma = Date.now();
      tvdAgora.textContent = "Confirmar"; tvdAgora.classList.add("confirmar"); vibrar(20);
      setTimeout(function(){ if (tvdConfirma && Date.now() - tvdConfirma > 3400) tvdResetar(); }, 3500);
      return;
    }
    tvdResetar(); vibrar(15);
    enviar({t:"suspender", min:min});
    window.mtAviso(min === 0 ? "Desligando a TV…" : "A TV vai desligar em " + (min >= 60 && min % 60 === 0 ? (min/60) + (min === 60 ? " hora" : " horas") : min + " min"));
  });
});
el("tvd-ok").addEventListener("click", function(){
  const min = parseInt(el("tvd-min").value, 10);
  if (!(min >= 1 && min <= 600)){ window.mtAviso("Digite de 1 a 600 minutos"); return; }
  vibrar(15); el("tvd-min").blur();
  enviar({t:"suspender", min:min});
  window.mtAviso("A TV vai desligar em " + min + " min");
});
el("tvd-cancelar").addEventListener("click", function(){ vibrar(10); enviar({t:"cancelar_susp"}); window.mtAviso("Desligamento cancelado"); });

// ---------- Turbo TV (nos ajustes, só no modo TV) ----------
window.mtTurbo = function(m){
  el("tv-turbo").classList.toggle("sem-adb", !m.adb);
  el("turbo-sem-adb").hidden = !!m.adb;
  el("turbo-mem").textContent = "Memória: " + (m.mem || "…");
  document.querySelectorAll(".tanim").forEach(function(b){
    b.classList.toggle("sel", m.anim !== undefined && Math.abs(parseFloat(b.dataset.v) - m.anim) < 0.01);
  });
  document.querySelectorAll(".tprot").forEach(function(b){
    b.classList.toggle("sel", m.protecao !== undefined && (b.dataset.on === "1") === !!m.protecao);
  });
  const caixa = el("turbo-apps"); caixa.innerHTML = "";
  (m.apps || []).forEach(function(a){
    const linha = document.createElement("div"); linha.className = "linha" + (a.on ? "" : " off");
    const nome = document.createElement("span"); nome.textContent = a.n;
    const btn = document.createElement("button");
    btn.className = "mini" + (a.on ? " perigo" : ""); btn.textContent = a.on ? "Desativar" : "Reativar";
    btn.addEventListener("click", function(){
      vibrar(15); btn.disabled = true; btn.textContent = "…";
      enviar({t:"turbo_app", p:a.p, on:!a.on});
    });
    linha.appendChild(nome); linha.appendChild(btn); caixa.appendChild(linha);
  });
};
document.querySelectorAll(".tanim").forEach(function(b){
  b.addEventListener("click", function(){
    vibrar(15); enviar({t:"turbo_anim", v:parseFloat(b.dataset.v)});
    window.mtAviso(b.dataset.v === "1" ? "Animações normais" : b.dataset.v === "0" ? "Animações desligadas: a TV fica mais ágil" : "Animações rápidas");
  });
});
document.querySelectorAll(".tprot").forEach(function(b){
  b.addEventListener("click", function(){
    const on = b.dataset.on === "1";
    vibrar(15); enviar({t:"turbo_protecao", on:on});
    window.mtAviso(on ? "Papel de parede ligado" : "Papel de parede desligado: o vídeo pausado fica na tela");
  });
});
el("tv-tela").addEventListener("click", function(){ vibrar(15); enviar({t:"k", k:"tela"}); });
// "Procurar atualização": só aparece dentro do app do celular (versões que têm o botão)
if (window.TouchCellApp && TouchCellApp.procurarAtualizacao){
  el("app-atualizar").hidden = false;
  try { el("app-versao").textContent = "Versão do app no celular: " + TouchCellApp.versaoApp(); } catch(e){}
  el("app-procurar").addEventListener("click", function(){ vibrar(15); TouchCellApp.procurarAtualizacao(); });
}
// desligar a TV pela tela principal (toque duas vezes pra confirmar)
let powerConfirma = 0;
const tvPower = el("tv-power");
tvPower.addEventListener("click", function(){
  if (!powerConfirma){
    powerConfirma = Date.now(); vibrar(20);
    el("tv-power-txt").textContent = "Toque de novo para desligar"; tvPower.classList.add("confirmar");
    setTimeout(function(){ if (powerConfirma && Date.now() - powerConfirma > 3400){ powerConfirma = 0; el("tv-power-txt").textContent = "Desligar a TV"; tvPower.classList.remove("confirmar"); } }, 3500);
    return;
  }
  powerConfirma = 0; el("tv-power-txt").textContent = "Desligar a TV"; tvPower.classList.remove("confirmar");
  vibrar(15); enviar({t:"suspender", min:0}); window.mtAviso("Desligando a TV…");
});
el("turbo-limpar").addEventListener("click", function(){
  vibrar(15); window.mtAviso("Limpando a memória da TV…"); enviar({t:"turbo_limpar"});
});

// ---------- controles da TV (Voltar, Início, volume) ----------
document.querySelectorAll(".tv-btn").forEach(function(btn){
  let repetir = null;
  function parar(){ btn.classList.remove("ativo"); clearInterval(repetir); repetir = null; }
  btn.addEventListener("pointerdown", function(e){
    e.preventDefault();
    btn.classList.add("ativo"); vibrar(12);
    enviar({t:"k", k:btn.dataset.acao});
    if (btn.hasAttribute("data-repete")) {
      clearInterval(repetir);
      repetir = setInterval(function(){ enviar({t:"k", k:btn.dataset.acao}); }, 220);
    }
  });
  btn.addEventListener("pointerup", parar);
  btn.addEventListener("pointercancel", parar);
  btn.addEventListener("pointerleave", parar);
  btn.addEventListener("contextmenu", function(e){ e.preventDefault(); });
});

// ---------- atalhos de apps, microfone e modo mouse ----------
document.querySelectorAll(".app-btn").forEach(function(btn){
  btn.addEventListener("click", function(){ vibrar(12); enviar({t:"app", n:btn.dataset.app}); });
});
// ganchos para o app Touch Cell do celular (microfone e botões de volume do celular)
window.mtTecla = function(k){ enviar({t:"k", k:k}); };
window.mtTextoFalado = function(t){
  if (!t) return;
  enviar({t:"txt", s:t});
  setTimeout(function(){ enviar({t:"k", k:"enter"}); }, 400);
};
document.querySelector('[data-acao="mic"]').addEventListener("click", function(){
  if (window.TouchCellApp && window.TouchCellApp.ouvir){ window.TouchCellApp.ouvir(); return; }
  // a TV abre a busca; o celular abre o teclado para ditar pelo microfone do teclado
  setTimeout(function(){
    if (!painel.classList.contains("aberto")) btnTeclado.click();
    else campo.focus();
    window.mtAviso("Toque no microfone do teclado do celular e fale");
  }, 350);
});
function aplicarModoMouse(){
  document.body.classList.toggle("modo-mouse", !!cfg.mouseTv);
  if (document.body.classList.contains("modo-tv")) enviar({t:"modo", mouse:!!cfg.mouseTv});
  el("btn-modo").textContent = cfg.mouseTv ? "Modo controle" : "Modo mouse";
}
el("btn-modo").addEventListener("click", function(){
  cfg.mouseTv = !cfg.mouseTv; gravar("cfg", cfg); aplicarModoMouse(); vibrar(10);
});
aplicarModoMouse();

// ---------- modo TV e avisos ----------
let timerAviso = null;
window.mtAviso = function(txt){
  const a = el("aviso"); a.textContent = txt; a.classList.add("mostrar");
  // textos longos ficam mais tempo na tela
  clearTimeout(timerAviso); timerAviso = setTimeout(function(){ a.classList.remove("mostrar"); }, Math.min(9000, 2600 + String(txt).length * 45));
};
// botão voltar do app do celular: fecha a janela aberta (Ajustes, Brilho…) em vez de sair
window.mtVoltar = function(){
  const aberta = document.querySelector(".folha.aberta");
  if (!aberta) return false;
  aberta.classList.remove("aberta");
  return true;
};
const dicaOriginal = el("dica").innerHTML;
// na TV, os botões de apps usam os ícones dos apps instalados na própria TV
function carregarIcones(){
  const box = document.querySelector(".apps");
  if (box.dataset.carregado) return;
  box.dataset.carregado = "1";
  let algum = false;
  document.querySelectorAll(".app-btn").forEach(function(btn){
    const img = new Image();
    img.alt = btn.textContent;
    img.onload = function(){
      btn.textContent = ""; btn.appendChild(img); btn.classList.add("icone");
      btn.setAttribute("aria-label", img.alt);
      if (!algum){ algum = true; box.classList.add("com-icones"); }
    };
    img.src = "/icone?n=" + encodeURIComponent(btn.dataset.app);
  });
}
window.mtModo = function(tv){
  if (tv) carregarIcones();
  if (tv) enviar({t:"modo", mouse:!!cfg.mouseTv});
  document.body.classList.toggle("modo-tv", tv);
  document.querySelector('[data-k="esc"]').textContent = tv ? "Voltar" : "Esc";
  document.querySelector('[data-k="win"]').textContent = tv ? "Início" : "Iniciar";
  document.querySelector('[data-b="r"]').textContent = tv ? "Voltar" : "Direito";
  document.querySelector('[data-b="m"]').textContent = tv ? "Início" : "Meio";
  el("dica").innerHTML = tv
    ? "<b>Deslize para mover a setinha da TV</b>Toque = clique &nbsp;•&nbsp; 2 dedos tocando = Voltar<br>2 dedos deslizando = rolar"
    : dicaOriginal;
};

// ---------- tela do código ----------
const folhaCod = el("codigo"), codInput = el("cod-input"), codMsg = el("cod-msg");
function pedirCodigo(msg){
  status("off", "Aguardando código");
  codMsg.textContent = msg || "Digite o código de 4 números que aparece na tela do PC.";
  codMsg.classList.toggle("erro", !!msg);
  codInput.value = "";
  folhaCod.classList.add("aberta");
  setTimeout(function(){ codInput.focus(); }, 60);
}
function confirmarCodigo(){
  const v = codInput.value.replace(/\D/g, "");
  if (v.length !== 4){ codMsg.textContent = "O código tem 4 números."; codMsg.classList.add("erro"); return; }
  codigo = v; gravar("codigo", v); bloqueado = false;
  folhaCod.classList.remove("aberta"); codInput.blur();
  if (ws){ try{ ws.onclose = null; ws.close(); }catch(e){} }
  conectar();
}
el("cod-ok").addEventListener("click", confirmarCodigo);
codInput.addEventListener("keydown", function(e){ if (e.key === "Enter") confirmarCodigo(); });

// ---------- botão de sincronizar ----------
const btnSinc = el("sincronizar");
btnSinc.addEventListener("click", function(){
  btnSinc.classList.remove("girando"); void btnSinc.offsetWidth; btnSinc.classList.add("girando");
  vibrar(15);
  bloqueado = false;
  reconectar();
});
document.getElementById("status-txt").parentNode.addEventListener("click", function(){ btnSinc.click(); });

// evita zoom por gesto no iOS
document.addEventListener("gesturestart", function(e){ e.preventDefault(); });

conectar();
})();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Página do PC (QR code para abrir no celular)
# ---------------------------------------------------------------------------

PAGINA_PC = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Touch Cell</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js"></script>
<style>
:root{--bg:#0f1115;--card:#171a21;--borda:#2b303b;--txt:#e9ebf1;--sub:#8b93a4;--acc:#4f8cff;--ok:#2ecc71}
body{margin:0;min-height:100vh;background:var(--bg);color:var(--txt);font-family:system-ui,"Segoe UI",Roboto,sans-serif;display:flex;align-items:center;justify-content:center;padding:24px;box-sizing:border-box}
.card{background:var(--card);border:1px solid var(--borda);border-radius:22px;padding:36px 40px;max-width:460px;width:100%;text-align:center}
h1{margin:0 0 6px;font-size:26px}
.sub{color:var(--sub);margin:0 0 26px;font-size:15px}
#qr{display:inline-block;background:#fff;padding:14px;border-radius:14px;min-height:20px}
#qr img,#qr canvas{display:block}
.url{margin-top:20px;font-family:ui-monospace,Consolas,monospace;font-size:15px;background:#0f1115;border:1px solid var(--borda);border-radius:10px;padding:10px 12px;word-break:break-all;user-select:all}
.codigo{margin-top:16px;color:var(--sub);font-size:15px}
.codigo b{color:var(--txt);font-size:22px;letter-spacing:6px;margin-left:6px}
.estado{margin-top:22px;display:inline-flex;align-items:center;gap:8px;font-size:15px;color:var(--sub)}
.dot{width:10px;height:10px;border-radius:50%;background:#f5b041}
.estado.ok{color:var(--ok)}.estado.ok .dot{background:var(--ok)}
.passos{text-align:left;color:var(--sub);font-size:14px;line-height:1.7;margin:26px 0 0;padding-left:20px}
.fw{margin-top:22px;padding:14px 16px;border-radius:14px;border:1px solid var(--borda);background:#0f1115;font-size:14.5px;color:var(--sub);text-align:left;display:none}
.fw.ok{display:block;border-color:#1f5c3a;color:var(--ok)}
.fw.nao{display:block;border-color:#6b4f1d}
.fw b{color:var(--txt)}
.fw button{margin-top:10px;width:100%;padding:12px;border:0;border-radius:10px;background:var(--acc);color:#fff;font-size:15.5px;font-weight:600;cursor:pointer}
.fw button:disabled{opacity:.6;cursor:wait}
.versao{margin-top:22px;color:var(--sub);font-size:13.5px;line-height:1.6}
.versao b{color:var(--txt)}
.versao span{font-size:12.5px}
.bloco{margin-top:20px;padding:14px 16px;border-radius:14px;border:1px solid var(--borda);background:#0f1115;text-align:left}
.bloco>label{display:block;font-size:14px;color:var(--sub);margin-bottom:8px}
.bloco label.chave{display:flex;align-items:center;gap:10px;color:var(--txt);font-size:15px;margin:0;cursor:pointer}
.bloco label.chave input{width:20px;height:20px;accent-color:var(--acc)}
.nome-linha{display:flex;gap:8px}
.nome-linha input{flex:1;min-width:0;padding:10px 12px;border-radius:10px;border:1px solid var(--borda);background:var(--card);color:var(--txt);font-size:15px}
.nome-linha button{padding:10px 16px;border:0;border-radius:10px;background:var(--acc);color:#fff;font-weight:600;cursor:pointer}
.nota{font-size:13px;color:var(--sub);margin-top:8px;min-height:1em}
.nota.ok{color:var(--ok)}
#fora{text-align:center}
#qr-fora{display:inline-block;background:#fff;padding:12px;border-radius:12px;margin-top:6px}
#qr-fora img,#qr-fora canvas{display:block}
.inicio{display:flex;align-items:center;justify-content:center;gap:10px;margin-top:18px;font-size:15px;color:var(--txt);cursor:pointer}
.inicio[hidden]{display:none}
.inicio input{width:20px;height:20px;accent-color:var(--acc);cursor:pointer}
.sair{margin-top:16px;padding:10px 18px;border:1px solid var(--borda);border-radius:10px;background:transparent;color:var(--sub);font-size:14px;cursor:pointer}
.sair:hover{color:var(--txt);border-color:#4a5161}
.creditos{margin-top:18px;padding-top:18px;border-top:1px solid var(--borda);color:var(--sub);font-size:13.5px}
.creditos b{color:var(--txt)}
</style>
</head>
<body>
<div class="card">
  <h1>Touch Cell</h1>
  <p class="sub">Aponte a câmera do celular para o código</p>
  <div id="qr"></div>
  <div class="url" id="url">{{URL}}</div>
  <div class="codigo">Código de acesso:<b>{{CODIGO}}</b></div>
  <div class="estado" id="estado"><span class="dot"></span><span id="estado-txt">Esperando o celular…</span></div>
  <div class="bloco">
    <label for="nome">Nome deste PC (aparece no celular)</label>
    <div class="nome-linha"><input id="nome" maxlength="40" autocomplete="off"><button id="nome-ok">Salvar</button></div>
    <div class="nota" id="nome-msg"></div>
  </div>
  <div class="bloco">
    <label class="chave"><input type="checkbox" id="remoto"> Usar fora de casa (4G ou outro Wi-Fi)</label>
    <div class="nota" id="remoto-msg"></div>
    <div id="fora" hidden>
      <p class="nota">Leia este QR com a câmera do celular, de qualquer rede. Ele abre o controle (no app Touch Cell ou no navegador) e fica salvo.</p>
      <div id="qr-fora"></div>
    </div>
  </div>
  <div class="fw" id="fw"></div>
  <ol class="passos">
    <li>Deixe o celular no <b>mesmo Wi-Fi</b> do PC.</li>
    <li>No app <b>Touch Cell PC</b> do celular, o PC aparece sozinho. Sem o app, leia o QR code.</li>
    <li>Dica: use "Adicionar à tela inicial" para abrir como app.</li>
  </ol>
  <div class="versao">Versão <b>{{VERSAO}}</b> · atualizada em {{DATA}}<br><span>{{AVISO}}</span></div>
  <label class="inicio" id="inicio-box" hidden><input type="checkbox" id="inicio"> Abrir sozinho quando o PC ligar</label>
  <button class="sair" id="sair">Fechar o Touch Cell</button>
  <div class="creditos">Criado pelos irmãos <b>Joel Andrade</b> e <b>Isaque Andrade</b></div>
</div>
<script>
let urlAtual = "";
function desenharQR(url){
  if (url === urlAtual) return;
  urlAtual = url;
  document.getElementById("url").textContent = url;
  const qr = document.getElementById("qr"); qr.innerHTML = "";
  try { new QRCode(qr, {text:url, width:220, height:220, correctLevel:QRCode.CorrectLevel.M}); }
  catch(e){ qr.style.display = "none"; }
}
desenharQR("{{URL}}");

const fw = document.getElementById("fw");
function mostrarFirewall(ok){
  if (ok === null){ fw.className = "fw"; return; }
  if (ok){
    fw.className = "fw ok";
    fw.innerHTML = "✓ Liberado no Firewall do Windows. Funciona em qualquer Wi-Fi.";
  } else {
    fw.className = "fw nao";
    fw.innerHTML = "<b>O celular não acha o PC?</b> O Firewall do Windows pode estar bloqueando, principalmente depois de trocar de Wi-Fi." +
      "<button id='fw-btn'>Liberar no Firewall</button>";
    document.getElementById("fw-btn").onclick = liberar;
  }
}
async function liberar(){
  const b = document.getElementById("fw-btn");
  b.disabled = true; b.textContent = "Clique em SIM na janela do Windows…";
  try{
    const d = await (await fetch("/firewall/liberar", {cache:"no-store"})).json();
    if (d.ok) mostrarFirewall(true);
    else { b.disabled = false; b.textContent = "Não liberou. Tentar de novo"; }
  }catch(e){ b.disabled = false; b.textContent = "Liberar no Firewall"; }
}
async function verFirewall(){
  try{ mostrarFirewall((await (await fetch("/firewall", {cache:"no-store"})).json()).ok); }catch(e){}
}
verFirewall(); setInterval(verFirewall, 15000);

async function verificar(){
  try{
    const r = await fetch("/status", {cache:"no-store"}); const d = await r.json();
    if (d.ip && d.ip !== "127.0.0.1") desenharQR("http://" + d.ip + ":" + d.porta + "/?k={{CODIGO}}");
    const ok = d.conectados > 0;
    document.getElementById("estado").classList.toggle("ok", ok);
    document.getElementById("estado-txt").textContent = ok ? "Celular conectado!" : "Esperando o celular…";
  }catch(e){ document.getElementById("estado-txt").textContent = "Programa encerrado"; }
}
verificar(); setInterval(verificar, 2000);

// nome do PC
const campoNome = document.getElementById("nome"), msgNome = document.getElementById("nome-msg");
fetch("/nome", {cache:"no-store"}).then(r => r.json()).then(d => { campoNome.value = d.nome; }).catch(function(){});
async function salvarNome(){
  try{
    const d = await (await fetch("/nome?v=" + encodeURIComponent(campoNome.value), {cache:"no-store"})).json();
    campoNome.value = d.nome; msgNome.className = "nota ok"; msgNome.textContent = "✓ Salvo. O celular mostra \"" + d.nome + "\".";
  }catch(e){ msgNome.className = "nota"; msgNome.textContent = "Não consegui salvar."; }
}
document.getElementById("nome-ok").onclick = salvarNome;
campoNome.addEventListener("keydown", function(e){ if (e.key === "Enter") salvarNome(); });

// fora de casa (ponte)
const caixaRemoto = document.getElementById("remoto"), msgRemoto = document.getElementById("remoto-msg");
const TEXTO_PONTE = {
  conectada: ["nota ok", "✓ Ligado. Conecte o celular uma vez aqui no Wi-Fi; depois ele funciona em qualquer rede."],
  conectando: ["nota", "Ligando…"],
  "sem internet": ["nota", "Sem internet agora. Tenta de novo sozinho."],
  desligada: ["nota", "Desligado: o celular só controla este PC no mesmo Wi-Fi."]
};
async function verRemoto(){
  try{
    const d = await (await fetch("/remoto", {cache:"no-store"})).json();
    caixaRemoto.checked = d.ativo;
    const t = TEXTO_PONTE[d.ativo ? d.estado : "desligada"] || TEXTO_PONTE.conectando;
    msgRemoto.className = t[0]; msgRemoto.textContent = d.ativo && d.estado === "conectada" ? "✓ Ligado." : t[1];
    const fora = document.getElementById("fora");
    fora.hidden = !(d.ativo && d.url);
    if (d.ativo && d.url && fora.dataset.url !== d.url){
      fora.dataset.url = d.url;
      const q = document.getElementById("qr-fora"); q.innerHTML = "";
      try { new QRCode(q, {text:d.url, width:200, height:200, correctLevel:QRCode.CorrectLevel.M}); } catch(e){}
    }
  }catch(e){}
}
caixaRemoto.onchange = async function(){
  try{ await fetch(caixaRemoto.checked ? "/remoto/ligar" : "/remoto/desligar", {cache:"no-store"}); }catch(e){}
  verRemoto();
};
verRemoto(); setInterval(verRemoto, 3000);

const caixaInicio = document.getElementById("inicio");
async function verInicio(){
  try{
    const d = await (await fetch("/inicio", {cache:"no-store"})).json();
    if (d.ok === null) return;
    caixaInicio.checked = d.ok; document.getElementById("inicio-box").hidden = false;
  }catch(e){}
}
caixaInicio.onchange = async function(){
  caixaInicio.disabled = true;
  try{
    const d = await (await fetch(caixaInicio.checked ? "/inicio/ligar" : "/inicio/desligar", {cache:"no-store"})).json();
    caixaInicio.checked = !!d.ativo;
  }catch(e){}
  caixaInicio.disabled = false;
};
verInicio(); setTimeout(verInicio, 3000);

document.getElementById("sair").onclick = async function(){
  if (!confirm("Fechar o Touch Cell? O celular vai parar de controlar o PC.")) return;
  try{ await fetch("/sair", {cache:"no-store"}); }catch(e){}
  document.body.innerHTML = "<div class='card'><h1>Touch Cell fechado</h1><p class='sub'>Pode fechar esta aba.</p></div>";
};
</script>
</body>
</html>
"""


if __name__ == "__main__":
    main()
