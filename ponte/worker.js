// Ponte do Touch Cell: deixa o celular controlar o PC mesmo em redes diferentes.
// O PC fica conectado aqui (saindo da casa dele, sem abrir porta no roteador) e os
// celulares falam com ele por aqui. A ponte só repassa mensagens; quem confere a chave
// do celular é o próprio PC.
//
//   /pc/<sala>?chave=...   WebSocket do PC (a chave dele é gravada no 1º acesso)
//   /s/<sala>/             página do controle (o PC manda a versão dele ao conectar)
//   /s/<sala>/ws           WebSocket do celular

//   /erros                 relatórios de erro dos apps (TV e celular): POST grava,
//                          GET só com a chave secreta (ERROS_CHAVE) lê
const SALA_OK = /^[0-9a-f]{16,64}$/;

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    const p = url.pathname.split("/").filter(Boolean);
    if (p[0] === "erros" && p.length === 1) {
      return env.ERROS.get(env.ERROS.idFromName("todos"), { locationHint: "sam" }).fetch(req);
    }
    if ((p[0] === "pc" || p[0] === "s") && p[1] && SALA_OK.test(p[1])) {
      if (p[0] === "s" && p.length === 2 && !url.pathname.endsWith("/")) {
        return Response.redirect(url.origin + url.pathname + "/" + url.search, 301);
      }
      // sala perto do Brasil (vale na criação): menos atraso na seta
      return env.SALAS.get(env.SALAS.idFromName(p[1]), { locationHint: "sam" }).fetch(req);
    }
    return new Response("Touch Cell", { status: 404 });
  },
};

async function sha256(t) {
  const h = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(t));
  return [...new Uint8Array(h)].map(b => b.toString(16).padStart(2, "0")).join("");
}

const PC_FORA = `<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Touch Cell</title>
<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:#0f1115;color:#e9ebf1;font-family:system-ui,sans-serif;text-align:center;padding:24px}
p{color:#a9b0bf}</style></head><body><div><h2>O PC está desligado ou sem internet</h2>
<p>Ligue o PC com o Touch Cell aberto e tente de novo.</p></div>
<script>setTimeout(function(){ location.reload(); }, 5000);</script></body></html>`;

// ---------------------------------------------------------------- relatórios de erro
// Sem IP, sem dados pessoais: só aparelho, versões e o texto do erro/diagnóstico.
const LIMITE_TEXTO = 12000;     // por relatório
const LIMITE_HORA = 60;         // relatórios por aparelho por hora
const GUARDAR = 3000;           // últimos N no total

function texto(v, max) { return typeof v === "string" ? v.slice(0, max) : ""; }

export class Erros {
  constructor(ctx, env) {
    this.ctx = ctx; this.env = env;
    this.sql = ctx.storage.sql;
    this.sql.exec(`CREATE TABLE IF NOT EXISTS r (
      n INTEGER PRIMARY KEY AUTOINCREMENT, quando INTEGER, app TEXT, versao TEXT,
      aparelho TEXT, android TEXT, id TEXT, tipo TEXT, texto TEXT)`);
  }

  async fetch(req) {
    const url = new URL(req.url);
    const json = (o, s = 200) => new Response(JSON.stringify(o), {
      status: s, headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" } });

    if (req.method === "POST") {
      const corpo = await req.text();
      if (corpo.length > 64000) return json({ ok: false, erro: "grande" }, 413);
      let lista; try { lista = JSON.parse(corpo); } catch (e) { return json({ ok: false }, 400); }
      if (!Array.isArray(lista)) lista = [lista];
      let gravados = 0;
      for (const r of lista.slice(0, 20)) {
        const id = texto(r.id, 40).replace(/[^0-9a-zA-Z-]/g, "");
        if (!id) continue;
        const hora = Date.now() - 3600_000;
        const n = this.sql.exec("SELECT COUNT(*) AS c FROM r WHERE id = ? AND quando > ?", id, hora).one().c;
        if (n >= LIMITE_HORA) break;
        this.sql.exec("INSERT INTO r (quando, app, versao, aparelho, android, id, tipo, texto) VALUES (?,?,?,?,?,?,?,?)",
          Number(r.quando) > 0 ? Math.min(Number(r.quando), Date.now()) : Date.now(),
          texto(r.app, 20), texto(r.versao, 30), texto(r.aparelho, 80), texto(r.android, 20),
          id, texto(r.tipo, 30), texto(r.texto, LIMITE_TEXTO));
        gravados++;
      }
      this.sql.exec("DELETE FROM r WHERE n <= (SELECT MAX(n) FROM r) - ?", GUARDAR);
      return json({ ok: true, gravados });
    }

    if (req.method === "GET") {
      const k = url.searchParams.get("k") || "";
      const certa = (this.env.ERROS_CHAVE || "").trim();
      if (certa.length < 32 || k.trim() !== certa) return json({ ok: false }, 403);
      const lim = Math.min(Number(url.searchParams.get("n")) || 200, 1000);
      const app = url.searchParams.get("app");
      const linhas = app
        ? this.sql.exec("SELECT * FROM r WHERE app = ? ORDER BY n DESC LIMIT ?", app, lim).toArray()
        : this.sql.exec("SELECT * FROM r ORDER BY n DESC LIMIT ?", lim).toArray();
      return json({ ok: true, total: this.sql.exec("SELECT COUNT(*) AS c FROM r").one().c, r: linhas });
    }
    return json({ ok: false }, 405);
  }
}

export class Sala {
  constructor(ctx, env) {
    this.ctx = ctx;
    // o PC manda "ping" de tempos em tempos; a resposta sai sem acordar a sala
    ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair("ping", "pong"));
  }

  pc() { return this.ctx.getWebSockets("pc")[0] || null; }

  async fetch(req) {
    const url = new URL(req.url);
    const p = url.pathname.split("/").filter(Boolean);
    const ws = req.headers.get("Upgrade") === "websocket";

    if (p[0] === "pc" && ws) {
      const chave = url.searchParams.get("chave") || "";
      if (chave.length < 32) return new Response("chave", { status: 403 });
      const h = await sha256(chave);
      const gravada = await this.ctx.storage.get("chave");
      if (gravada && gravada !== h) return new Response("chave", { status: 403 });
      if (!gravada) await this.ctx.storage.put("chave", h);
      for (const velho of this.ctx.getWebSockets("pc")) { try { velho.close(4001, "outro PC"); } catch (e) {} }
      const [cli, srv] = Object.values(new WebSocketPair());
      this.ctx.acceptWebSocket(srv, ["pc"]);
      srv.serializeAttachment({ pc: true });
      // celulares que já estavam esperando: avisa o PC
      for (const c of this.ctx.getWebSockets("cel")) srv.send(JSON.stringify({ c: c.deserializeAttachment().id, abriu: true }));
      return new Response(null, { status: 101, webSocket: cli });
    }

    if (p[0] === "s" && p[2] === "ws" && ws) {
      const [cli, srv] = Object.values(new WebSocketPair());
      const id = crypto.randomUUID().slice(0, 8);
      this.ctx.acceptWebSocket(srv, ["cel"]);
      srv.serializeAttachment({ id });
      const pc = this.pc();
      if (pc) pc.send(JSON.stringify({ c: id, abriu: true }));
      else srv.send(JSON.stringify({ t: "aviso", s: "O PC está desligado ou sem internet" }));
      return new Response(null, { status: 101, webSocket: cli });
    }

    if (p[0] === "s" && p.length === 2) {
      const html = this.pc() ? await this.ctx.storage.get("pagina") : null;
      return new Response(html || PC_FORA, {
        headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" },
      });
    }
    return new Response("não encontrado", { status: 404 });
  }

  async webSocketMessage(ws, msg) {
    if (typeof msg !== "string") return;
    const a = ws.deserializeAttachment() || {};
    if (a.pc) {
      let m; try { m = JSON.parse(msg); } catch (e) { return; }
      if (m.t === "pagina" && typeof m.html === "string" && m.html.length < 1_500_000) {
        await this.ctx.storage.put("pagina", m.html);
        return;
      }
      if (m.c) {
        for (const c of this.ctx.getWebSockets("cel")) {
          if (c.deserializeAttachment().id !== m.c) continue;
          if (m.fechar) { try { c.close(4003, "recusado"); } catch (e) {} }
          else if (typeof m.m === "string") { try { c.send(m.m); } catch (e) {} }
        }
      }
      return;
    }
    const pc = this.pc();
    if (pc) { try { pc.send(JSON.stringify({ c: a.id, m: msg })); } catch (e) {} }
  }

  async webSocketClose(ws) { this.saiu(ws); }
  async webSocketError(ws) { this.saiu(ws); }

  saiu(ws) {
    const a = ws.deserializeAttachment() || {};
    if (a.pc) {
      // PC caiu: os celulares reconectam sozinhos e esperam ele voltar
      for (const c of this.ctx.getWebSockets("cel")) { try { c.close(4002, "PC saiu"); } catch (e) {} }
    } else if (a.id) {
      const pc = this.pc();
      if (pc) { try { pc.send(JSON.stringify({ c: a.id, fechou: true })); } catch (e) {} }
    }
  }
}
