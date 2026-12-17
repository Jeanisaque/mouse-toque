package br.com.touchcell.tv

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.util.TypedValue
import android.view.Gravity
import android.view.InputDevice
import android.view.KeyEvent
import android.view.View
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import com.google.zxing.BarcodeFormat
import com.google.zxing.EncodeHintType
import com.google.zxing.qrcode.QRCodeWriter
import java.net.Inet4Address
import java.net.NetworkInterface

/** Tela da TV: mostra o QR code para o celular, ou como ativar o serviço. */
class MainActivity : Activity() {

    companion object {
        /** Quando a última instalação foi entregue ao Android (evita o loop de reinstalar). */
        @Volatile var instalouEm = 0L
        /** Último resultado do instalador (preenchido pelo InstaladorReceiver). */
        @Volatile var resultadoInstalacao: String? = null
    }

    private val handler = Handler(Looper.getMainLooper())
    private lateinit var titulo: TextView
    private lateinit var texto: TextView
    private lateinit var qr: ImageView
    private lateinit var endereco: TextView
    private lateinit var estado: TextView
    private lateinit var botao: Button
    private lateinit var aviso: TextView
    private lateinit var completo: TextView
    private lateinit var botaoCompleto: Button
    private lateinit var botaoPermitir: Button
    private lateinit var desligarTxt: TextView
    private lateinit var botaoDesligar: Button
    private lateinit var botaoAtualizar: Button
    private lateinit var botaoDiag: Button
    private lateinit var diagTxt: TextView
    private lateinit var botaoConsertar: Button
    @Volatile private var testandoTeclas = false
    private val teclasVistas = mutableListOf<String>()
    private var teclaCandidata: KeyEvent? = null
    private var urlAtual = ""
    @Volatile private var atualizando = false

    private val atualizar = object : Runnable {
        override fun run() { mostrar(); handler.postDelayed(this, 2000) }
    }

    private fun dp(v: Int) = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).toInt()

    private fun rotulo(tam: Float, cor: Int, negrito: Boolean = false) = TextView(this).apply {
        setTextSize(TypedValue.COMPLEX_UNIT_SP, tam)
        setTextColor(cor)
        gravity = Gravity.CENTER
        if (negrito) typeface = Typeface.DEFAULT_BOLD
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Relatorio.iniciar(this)
        val raiz = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.parseColor("#0F1115"))
            setPadding(dp(48), dp(32), dp(48), dp(24))
        }
        titulo = rotulo(34f, Color.WHITE, true).apply { text = "Touch Cell TV" }
        texto = rotulo(18f, Color.parseColor("#A9B0BF")).apply { setPadding(0, dp(8), 0, dp(16)) }
        qr = ImageView(this).apply {
            layoutParams = LinearLayout.LayoutParams(dp(180), dp(180))
            setPadding(dp(10), dp(10), dp(10), dp(10))
            background = GradientDrawable().apply { setColor(Color.WHITE); cornerRadius = dp(14).toFloat() }
        }
        endereco = rotulo(18f, Color.parseColor("#E9EBF1")).apply { setPadding(0, dp(14), 0, 0) }
        estado = rotulo(16f, Color.parseColor("#F5B041")).apply { setPadding(0, dp(8), 0, 0) }
        botao = Button(this).apply {
            text = "Abrir configurações de Acessibilidade"
            setOnClickListener { abrirAcessibilidade() }
        }
        completo = rotulo(15f, Color.parseColor("#A9B0BF")).apply { setPadding(0, dp(12), 0, dp(4)) }
        botaoCompleto = Button(this).apply {
            text = "Ativar controle completo"
            setOnClickListener { ativarCompleto() }
        }
        desligarTxt = rotulo(15f, Color.parseColor("#A9B0BF")).apply { setPadding(0, dp(12), 0, dp(4)) }
        botaoDesligar = Button(this).apply {
            text = "Permitir desligar a TV pelo celular"
            setOnClickListener { pedirAdmin() }
        }
        aviso = rotulo(16f, Color.parseColor("#8FB4FF")).apply { setPadding(0, dp(10), 0, 0); visibility = View.GONE }
        botaoPermitir = Button(this).apply {
            text = "Permitir atualizações automáticas"
            visibility = View.GONE
            setOnClickListener { abrirPermissaoInstalar() }
        }
        botaoAtualizar = Button(this).apply {
            text = "Procurar atualização  ·  versão ${versaoNome()}"
            setOnClickListener { procurarAtualizacao(manual = true) }
        }
        botaoDiag = Button(this).apply {
            text = "Verificar TV, conexão e controle remoto"
            setOnClickListener { diagnosticar() }
        }
        diagTxt = TextView(this).apply {
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            setTextColor(Color.parseColor("#E9EBF1"))
            setPadding(dp(16), dp(12), dp(16), dp(12))
            background = GradientDrawable().apply { setColor(Color.parseColor("#1A1E27")); cornerRadius = dp(12).toFloat() }
            visibility = View.GONE
        }
        botaoConsertar = Button(this).apply {
            visibility = View.GONE
            setOnClickListener { alternarConserto() }
        }
        val creditos = rotulo(14f, Color.parseColor("#8B93A4")).apply {
            text = "Criado pelos irmãos Joel Andrade e Isaque Andrade\n" +
                "Envia relatórios de erro (modelo da TV, versões e o erro, sem dados pessoais) para corrigir problemas"
            setPadding(0, dp(18), 0, 0)
        }
        raiz.addView(titulo); raiz.addView(texto); raiz.addView(qr)
        raiz.addView(endereco); raiz.addView(estado); raiz.addView(botao)
        raiz.addView(completo); raiz.addView(botaoCompleto)
        raiz.addView(desligarTxt); raiz.addView(botaoDesligar)
        raiz.addView(aviso); raiz.addView(botaoPermitir); raiz.addView(botaoAtualizar)
        raiz.addView(botaoDiag); raiz.addView(diagTxt); raiz.addView(botaoConsertar); raiz.addView(creditos)
        val rolagem = android.widget.ScrollView(this).apply {
            isFillViewport = true
            setBackgroundColor(Color.parseColor("#0F1115"))
            addView(raiz)
        }
        setContentView(rolagem)
        if (getSharedPreferences("controle", MODE_PRIVATE).getBoolean("consertarEntrada", false)) mostrarConserto()
    }

    override fun onResume() {
        super.onResume()
        handler.post(atualizar)
        procurarAtualizacao()
    }

    // ---------------------------------------------------------------- atualização

    private fun podeInstalar() = Build.VERSION.SDK_INT < 26 || packageManager.canRequestPackageInstalls()

    private fun abrirPermissaoInstalar() {
        try {
            startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:$packageName")))
        } catch (e: Exception) {
            try { startActivity(Intent(Settings.ACTION_SECURITY_SETTINGS)) } catch (_: Exception) {}
        }
    }

    private fun versaoNome(): String = try {
        packageManager.getPackageInfo(packageName, 0).versionName ?: ""
    } catch (_: Exception) { "" }

    /** manual = clicou em "Procurar atualização": sempre responde, mesmo sem versão nova. */
    private fun procurarAtualizacao(manual: Boolean = false) {
        if (atualizando) return
        if (manual) { aviso.visibility = View.VISIBLE; aviso.text = "Procurando atualização…" }
        Thread {
            if (!Atualizador.verificar(this)) {
                if (manual) runOnUiThread {
                    aviso.text = if (Atualizador.versaoPublicada == 0L)
                        "Não consegui verificar agora. Confira a internet da TV e tente de novo."
                    else "Você já tem a versão mais nova (${versaoNome()})."
                }
                return@Thread
            }
            runOnUiThread {
                aviso.visibility = View.VISIBLE
                // acabou de mandar instalar: não começa outra por cima (era o loop)
                if (!manual && System.currentTimeMillis() - instalouEm < 180_000L) {
                    aviso.text = resultadoInstalacao?.let { "A instalação não terminou: $it\nClique em Procurar atualização para tentar de novo." }
                        ?: "Instalando a versão ${Atualizador.nomePublicado}… Se a TV não pedir confirmação, clique em Procurar atualização."
                    return@runOnUiThread
                }
                if (!podeInstalar()) {
                    aviso.text = "Versão nova disponível (${Atualizador.nomePublicado}). " +
                        "Permita uma vez que o Touch Cell instale atualizações:"
                    botaoPermitir.visibility = View.VISIBLE
                    botaoPermitir.requestFocus()
                } else {
                    botaoPermitir.visibility = View.GONE
                    instalarAtualizacao()
                }
            }
        }.start()
    }

    private fun instalarAtualizacao() {
        if (atualizando) return
        atualizando = true
        resultadoInstalacao = null
        Relatorio.registrar("atualizar", "baixando ${Atualizador.nomePublicado} (instalada ${versaoNome()})")
        aviso.text = "Baixando a versão ${Atualizador.nomePublicado}…"
        Thread {
            val ok = try {
                Atualizador.baixarEInstalar(this) { pct -> runOnUiThread { aviso.text = "Baixando a versão ${Atualizador.nomePublicado}… $pct%" } }
            } catch (e: Exception) { false }
            runOnUiThread {
                if (ok) instalouEm = System.currentTimeMillis()
                aviso.text = if (ok) "Confirme a instalação na tela da TV (clique em Atualizar)."
                    else "Não consegui baixar a atualização. Tento de novo da próxima vez."
                atualizando = false
            }
        }.start()
    }
    override fun onPause() { handler.removeCallbacks(atualizar); super.onPause() }

    private fun ativarCompleto() {
        val a = TouchService.instancia?.adb ?: return
        a.conectar { runOnUiThread { mostrar() } }
        // se a depuração estiver desligada, abre as opções de desenvolvedor
        handler.postDelayed({
            if (!a.conectado) {
                try { startActivity(Intent(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS)) }
                catch (e: Exception) { try { startActivity(Intent(Settings.ACTION_DEVICE_INFO_SETTINGS)) } catch (_: Exception) {} }
            }
        }, 4000)
    }

    private fun mostrarCompleto(servico: TouchService) {
        val a = servico.adb
        if (a != null && a.conectado) {
            completo.text = "✓ Controle completo ativo: setas e OK funcionam dentro dos apps" +
                (if (a.rapido) "" else " (modo lento)") +
                (a.ultimoErro?.takeIf { it.startsWith("Ajudante") }?.let { "\n$it" } ?: "")
            completo.setTextColor(Color.parseColor("#2ECC71"))
            botaoCompleto.visibility = View.GONE
        } else {
            completo.text = "Controle completo (para as setas funcionarem dentro dos apps):\n" +
                "1. Configurações › Preferências do dispositivo › Sobre › clique 7 vezes em \"Build\"\n" +
                "2. Volte, entre em Opções do desenvolvedor e ative \"Depuração USB\"\n" +
                "3. Clique no botão abaixo e, na pergunta da TV, marque \"Sempre permitir\" e OK"
            a?.ultimoErro?.let { completo.text = completo.text.toString() + "\n\nÚltima tentativa: " + it }
            completo.setTextColor(Color.parseColor("#A9B0BF"))
            botaoCompleto.visibility = View.VISIBLE
        }
    }

    /** Pede a permissão de administrador (só "bloquear a tela") para desligar pelo celular. */
    private fun pedirAdmin() {
        val i = Intent(android.app.admin.DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN)
            .putExtra(android.app.admin.DevicePolicyManager.EXTRA_DEVICE_ADMIN, AdminReceiver.componente(this))
            .putExtra(android.app.admin.DevicePolicyManager.EXTRA_ADD_EXPLANATION,
                "Assim o botão Desligar do celular apaga a TV, mesmo sem o Controle completo.")
        try { startActivity(i) }
        catch (e: Exception) {
            try { startActivity(Intent(Settings.ACTION_SECURITY_SETTINGS)) } catch (_: Exception) {}
            android.widget.Toast.makeText(this,
                "Ative o Touch Cell TV em Segurança › Apps de administrador do dispositivo",
                android.widget.Toast.LENGTH_LONG).show()
        }
    }

    private fun mostrarDesligar() {
        if (AdminReceiver.ativo(this)) {
            desligarTxt.text = "✓ Desligar pelo celular ativo"
            desligarTxt.setTextColor(Color.parseColor("#2ECC71"))
            botaoDesligar.visibility = View.GONE
        } else {
            desligarTxt.text = "Para o botão Desligar do celular apagar a TV:"
            desligarTxt.setTextColor(Color.parseColor("#A9B0BF"))
            botaoDesligar.visibility = View.VISIBLE
        }
    }

    private fun abrirAcessibilidade() {
        try { startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }
        catch (e: Exception) { startActivity(Intent(Settings.ACTION_SETTINGS)) }
    }

    private fun mostrar() {
        val servico = TouchService.instancia
        if (servico == null) {
            texto.text = "Falta só um passo: ative o Touch Cell TV na Acessibilidade da TV.\n" +
                "Configurações › Preferências do dispositivo › Acessibilidade › Touch Cell TV › Ativar"
            qr.visibility = View.GONE
            endereco.visibility = View.GONE
            estado.visibility = View.GONE
            botao.visibility = View.VISIBLE
            completo.visibility = View.GONE
            botaoCompleto.visibility = View.GONE
            desligarTxt.visibility = View.GONE
            botaoDesligar.visibility = View.GONE
            if (!botao.isFocused) botao.requestFocus()
            return
        }
        botao.visibility = View.GONE
        completo.visibility = View.VISIBLE
        mostrarCompleto(servico)
        desligarTxt.visibility = View.VISIBLE
        mostrarDesligar()
        qr.visibility = View.VISIBLE
        endereco.visibility = View.VISIBLE
        estado.visibility = View.VISIBLE
        val ip = ipLocal()
        val porta = servico.servidor?.porta ?: Servidor.PORTA_PADRAO
        val codigo = Servidor.codigo(this)
        texto.text = "Aponte a câmera do celular para o código (mesmo Wi-Fi da TV)"
        if (ip == null) {
            endereco.text = "A TV não está conectada a uma rede"
            qr.visibility = View.GONE
        } else {
            val url = "http://$ip:$porta/?k=$codigo"
            if (url != urlAtual) { qr.setImageBitmap(gerarQr(url)); urlAtual = url }
            endereco.text = "$ip:$porta   ·   código $codigo"
        }
        if (servico.conectados > 0) {
            estado.text = "Celular conectado!"
            estado.setTextColor(Color.parseColor("#2ECC71"))
        } else {
            estado.text = "Esperando o celular…"
            estado.setTextColor(Color.parseColor("#F5B041"))
        }
    }

    // ---------------------------------------------------------------- diagnóstico

    private val NAVEGACAO = setOf(
        KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_DOWN, KeyEvent.KEYCODE_DPAD_LEFT,
        KeyEvent.KEYCODE_DPAD_RIGHT, KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER,
        KeyEvent.KEYCODE_BACK, KeyEvent.KEYCODE_HOME)

    private fun descreverTecla(e: KeyEvent): String {
        val d = e.device
        val origem = when {
            d == null -> "origem desconhecida"
            Build.VERSION.SDK_INT >= 29 && d.isExternal -> "${d.name} (Bluetooth)"
            else -> "${d.name} (infravermelho/painel)"
        }
        return "${KeyEvent.keyCodeToString(e.keyCode).removePrefix("KEYCODE_")} (${e.keyCode}, scan ${e.scanCode}) · $origem"
    }

    /** Tecla apertada no teste (vem da tela e do serviço; não conta a mesma duas vezes). */
    private fun registrarTecla(e: KeyEvent) {
        if (!testandoTeclas) return
        val txt = descreverTecla(e)
        if (teclasVistas.lastOrNull() == txt) return
        teclasVistas.add(txt)
        if (teclaCandidata == null && e.keyCode !in NAVEGACAO) teclaCandidata = e
        diagTxt.text = diagTxt.text.toString() + "\n   ↳ chegou: $txt"
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (testandoTeclas && event.action == KeyEvent.ACTION_UP) registrarTecla(event)
        return super.dispatchKeyEvent(event)
    }

    private fun diagnosticar() {
        if (testandoTeclas) return
        val s = TouchService.instancia
        val sb = StringBuilder()
        fun linha(t: String) { sb.append(t).append('\n') }
        botaoConsertar.visibility = View.GONE
        diagTxt.visibility = View.VISIBLE
        diagTxt.gravity = Gravity.START
        diagTxt.text = "Verificando…"
        Thread {
            linha("TV: ${Build.MANUFACTURER} ${Build.MODEL} · Android ${Build.VERSION.RELEASE} · Touch Cell ${versaoNome()}")
            // serviço e conexão com o celular
            if (s == null) linha("✗ Serviço do Touch Cell DESATIVADO na Acessibilidade")
            else {
                val porta = s.servidor?.porta ?: Servidor.PORTA_PADRAO
                var escuta = testarPorta("127.0.0.1", porta)
                if (!escuta) { s.reiniciarServidor(); Thread.sleep(1500); escuta = testarPorta("127.0.0.1", porta)
                    linha(if (escuta) "✓ Conexão do celular estava parada: reiniciei e voltou" else "✗ Conexão do celular não responde (porta $porta)") }
                else linha("✓ Conexão do celular funcionando (porta $porta) · celulares conectados: ${s.conectados}")
            }
            val ip = ipLocal()
            linha(if (ip == null) "✗ TV sem rede Wi-Fi/cabo" else "✓ Rede: $ip")
            linha(if (testarPorta("touchcell-ponte.hibi-sushi-cloudflare.workers.dev", 443)) "✓ Internet funcionando" else "✗ Sem internet (atualizações e relatórios esperam)")
            val a = s?.adb
            if (a != null && !a.conectado) { a.conectar {}; Thread.sleep(3000) }
            linha(if (a?.conectado == true) "✓ Controle completo ativo" else "• Controle completo desligado" + (a?.ultimoErro?.let { " ($it)" } ?: ""))
            linha(if (AdminReceiver.ativo(this)) "✓ Desligar pelo celular permitido" else "• Desligar pelo celular não permitido")
            // entradas HDMI
            try {
                val tim = getSystemService(TV_INPUT_SERVICE) as android.media.tv.TvInputManager
                val l = tim.tvInputList.filter { it.isPassthroughInput && it.parentId == null }
                linha("Entradas: " + if (l.isEmpty()) "nenhuma encontrada" else l.joinToString { it.loadLabel(this).toString() })
            } catch (e: Exception) { linha("Entradas: erro ${e.message}") }
            // controles remotos
            linha("Controles e teclados ligados na TV:")
            var algum = false
            for (id in InputDevice.getDeviceIds()) {
                val d = InputDevice.getDevice(id) ?: continue
                if (d.isVirtual || (d.sources and InputDevice.SOURCE_KEYBOARD) == 0) continue
                algum = true
                val ext = Build.VERSION.SDK_INT >= 29 && d.isExternal
                val temEntrada = d.hasKeys(KeyEvent.KEYCODE_TV_INPUT).firstOrNull() == true
                linha("  • ${d.name} — ${if (ext) "Bluetooth" else "infravermelho/painel"}" +
                    (if (temEntrada) " · tem botão Entrada" else ""))
            }
            if (!algum) linha("  ✗ nenhum controle encontrado")
            // Bluetooth pela depuração (se tiver)
            if (a?.conectado == true) {
                val bt = esperar { cb -> a.executar("dumpsys bluetooth_manager | grep -iE 'enabled:|state:|name:|connected' | head -25") { cb(it) } }
                if (!bt.isNullOrBlank()) linha("Bluetooth:\n" + bt.lines().joinToString("\n") { "  " + it.trim() }.take(1500))
            }
            runOnUiThread {
                diagTxt.text = sb.toString() + "\n▶ Agora aperte o botão ENTRADA do controle remoto (e outros que não funcionam). Tenho 12 segundos…"
                teclasVistas.clear(); teclaCandidata = null
                testandoTeclas = true
                TouchService.instancia?.aprendendo = { e -> registrarTecla(e) }
                // em paralelo, o que o sistema da TV registrou (pela depuração)
                if (a?.conectado == true) a.executar("logcat -c") {}
                handler.postDelayed({ terminarTeste(sb.toString()) }, 12_000L)
            }
        }.start()
    }

    private fun terminarTeste(base: String) {
        testandoTeclas = false
        TouchService.instancia?.aprendendo = null
        val sb = StringBuilder(base)
        if (teclasVistas.isEmpty()) {
            sb.append("\n✗ Nenhum botão chegou ao Android.\n" +
                "   Se o LED do controle pisca: pareie de novo (segure Voltar + Início por 5 s perto da TV) e troque as pilhas.")
        } else {
            sb.append("\nBotões que chegaram:\n").append(teclasVistas.joinToString("\n") { "  • $it" })
        }
        val c = teclaCandidata
        val p = getSharedPreferences("controle", MODE_PRIVATE)
        if (c != null) {
            sb.append("\n\nSe esse é o botão Entrada e ele não troca a entrada, use o botão abaixo: " +
                "o Touch Cell passa a trocar a HDMI quando ele for apertado.")
            p.edit().putInt("teclaCandidata", c.keyCode).apply()
            mostrarConserto()
        }
        diagTxt.text = sb.toString()
        val a = TouchService.instancia?.adb
        if (a != null && a.conectado) {
            a.executar("logcat -d -t 120 | grep -iE 'key|input|tcl|source' | tail -40") { log ->
                Relatorio.registrar("diagnostico", sb.toString() + "\n\n--- sistema da TV ---\n" + (log ?: "sem resposta"))
            }
        } else Relatorio.registrar("diagnostico", sb.toString())
    }

    private fun mostrarConserto() {
        val p = getSharedPreferences("controle", MODE_PRIVATE)
        val ativo = p.getBoolean("consertarEntrada", false)
        val k = if (ativo) p.getInt("teclaEntrada", KeyEvent.KEYCODE_TV_INPUT) else p.getInt("teclaCandidata", KeyEvent.KEYCODE_TV_INPUT)
        val nome = KeyEvent.keyCodeToString(k).removePrefix("KEYCODE_")
        botaoConsertar.text = if (ativo) "✓ Touch Cell cuidando do botão $nome — clique para desfazer"
            else "Consertar: botão $nome do controle troca a entrada HDMI"
        botaoConsertar.visibility = View.VISIBLE
    }

    private fun alternarConserto() {
        val p = getSharedPreferences("controle", MODE_PRIVATE)
        val ativo = p.getBoolean("consertarEntrada", false)
        if (ativo) p.edit().putBoolean("consertarEntrada", false).apply()
        else p.edit().putBoolean("consertarEntrada", true)
            .putInt("teclaEntrada", p.getInt("teclaCandidata", KeyEvent.KEYCODE_TV_INPUT)).apply()
        TouchService.instancia?.recarregarControle()
        Relatorio.registrar("controle-conserto", "ativo=${!ativo} tecla=${p.getInt("teclaEntrada", -1)}")
        mostrarConserto()
    }

    private fun testarPorta(host: String, porta: Int): Boolean = try {
        java.net.Socket().use { it.connect(java.net.InetSocketAddress(host, porta), 3000) }; true
    } catch (_: Exception) { false }

    /** Espera (até 8 s) uma resposta que chega por callback. */
    private fun esperar(f: ((String?) -> Unit) -> Unit): String? {
        val trava = java.util.concurrent.CountDownLatch(1)
        var r: String? = null
        f { r = it; trava.countDown() }
        trava.await(8, java.util.concurrent.TimeUnit.SECONDS)
        return r
    }

    private fun ipLocal(): String? {
        try {
            val lista = NetworkInterface.getNetworkInterfaces()?.toList() ?: return null
            val candidatos = lista.filter { it.isUp && !it.isLoopback }
                .flatMap { i -> i.inetAddresses.toList().map { i.name to it } }
                .filter { it.second is Inet4Address && it.second.isSiteLocalAddress }
            val preferido = candidatos.firstOrNull { it.first.startsWith("wlan") || it.first.startsWith("eth") }
                ?: candidatos.firstOrNull()
            return preferido?.second?.hostAddress
        } catch (e: Exception) { return null }
    }

    private fun gerarQr(texto: String): Bitmap {
        val tam = 400
        val m = QRCodeWriter().encode(texto, BarcodeFormat.QR_CODE, tam, tam, mapOf(EncodeHintType.MARGIN to 1))
        val px = IntArray(tam * tam)
        for (yy in 0 until tam) for (xx in 0 until tam) px[yy * tam + xx] = if (m.get(xx, yy)) Color.BLACK else Color.WHITE
        return Bitmap.createBitmap(px, tam, tam, Bitmap.Config.RGB_565)
    }
}
