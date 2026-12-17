package br.com.touchcell.celular

import android.content.Context
import android.os.Build
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID
import kotlin.concurrent.thread

/**
 * Leitor de erros: guarda travamentos e eventos importantes num arquivo e envia
 * para o desenvolvedor quando tiver internet (o celular pode estar sem rede na hora). Sem dados pessoais: sÃ³ aparelho, versÃµes
 * e o texto do erro.
 */
object Relatorio {
    private const val URL_ERROS = "https://touchcell-ponte.hibi-sushi-cloudflare.workers.dev/erros"
    private const val MAX_ARQUIVO = 200_000L
    @Volatile private var iniciado = false
    @Volatile private var enviando = false
    @Volatile private var enviandoDesde = 0L
    private lateinit var app: Context

    private fun arquivo() = File(app.filesDir, "relatorios.jsonl")

    private fun id(): String {
        val p = app.getSharedPreferences("relatorio", Context.MODE_PRIVATE)
        return p.getString("id", null) ?: UUID.randomUUID().toString().also { p.edit().putString("id", it).apply() }
    }

    private fun versao(): String = try {
        app.packageManager.getPackageInfo(app.packageName, 0).versionName ?: ""
    } catch (_: Exception) { "" }

    fun iniciar(ctx: Context) {
        if (iniciado) return
        iniciado = true
        app = ctx.applicationContext
        val anterior = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { t, e ->
            try { gravar("travou", "thread ${t.name}\n" + android.util.Log.getStackTraceString(e)) } catch (_: Throwable) {}
            anterior?.uncaughtException(t, e)
        }
        enviar()
    }

    /** Registra um evento (diagnÃ³stico) e tenta enviar. */
    fun registrar(tipo: String, texto: String) {
        if (!iniciado) return
        thread(isDaemon = true) {
            try { gravar(tipo, texto) } catch (_: Throwable) {}
            enviar()
        }
    }

    @Synchronized
    private fun gravar(tipo: String, texto: String) {
        val f = arquivo()
        if (f.exists() && f.length() > MAX_ARQUIVO) f.delete()
        val r = JSONObject()
            .put("quando", System.currentTimeMillis())
            .put("app", "celular-" + BuildConfig.FLAVOR)
            .put("versao", versao())
            .put("aparelho", "${Build.MANUFACTURER} ${Build.MODEL} (${Build.DEVICE})")
            .put("android", Build.VERSION.RELEASE)
            .put("id", id())
            .put("tipo", tipo)
            .put("texto", texto.take(11000))
        f.appendText(r.toString() + "\n")
    }

    /** Apaga as primeiras n linhas do arquivo (jÃ¡ enviadas ou quebradas). */
    private fun tirar(n: Int) = synchronized(this) {
        val f = arquivo()
        val atuais = if (f.exists()) f.readLines().filter { it.isNotBlank() } else emptyList()
        val resto = atuais.drop(n)
        if (resto.isEmpty()) f.delete() else f.writeText(resto.joinToString("\n") + "\n")
    }

    /** Manda o que estiver guardado (atÃ© 20 por vez) e apaga o que chegou. */
    fun enviar() {
        // envio travado (rede caiu no meio) nÃ£o pode bloquear para sempre
        if (!iniciado || (enviando && System.currentTimeMillis() - enviandoDesde < 60_000L)) return
        enviando = true
        enviandoDesde = System.currentTimeMillis()
        thread(isDaemon = true) {
            try {
                repeat(5) {
                    val linhas = synchronized(this) {
                        val f = arquivo(); if (!f.exists()) emptyList() else f.readLines().filter { it.isNotBlank() }
                    }
                    if (linhas.isEmpty()) return@thread
                    val lote = linhas.take(20)
                    // linha cortada (TV desligada da tomada no meio da gravaÃ§Ã£o) nÃ£o pode travar o envio
                    val validos = lote.mapNotNull { try { JSONObject(it) } catch (_: Exception) { null } }
                    if (validos.isEmpty()) { tirar(lote.size); return@repeat }
                    val corpo = JSONArray().apply { validos.forEach { put(it) } }.toString()
                    val c = URL(URL_ERROS).openConnection() as HttpURLConnection
                    c.connectTimeout = 10000; c.readTimeout = 15000
                    c.requestMethod = "POST"; c.doOutput = true
                    c.setRequestProperty("Content-Type", "application/json")
                    c.outputStream.use { it.write(corpo.toByteArray()) }
                    val ok = c.responseCode == 200
                    c.disconnect()
                    if (!ok) return@thread
                    tirar(lote.size)
                }
            } catch (_: Throwable) {
                // sem internet agora: fica guardado para a prÃ³xima
            } finally {
                enviando = false
            }
        }
    }
}
