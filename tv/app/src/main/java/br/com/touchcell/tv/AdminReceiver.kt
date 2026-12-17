package br.com.touchcell.tv

import android.app.admin.DeviceAdminReceiver
import android.app.admin.DevicePolicyManager
import android.content.ComponentName
import android.content.Context

/**
 * Administrador do dispositivo: só pede a permissão "bloquear a tela".
 * Com ela o app apaga a TV direto (lockNow), sem precisar da depuração nem da rede.
 * Para tirar: Configurações › Segurança › Apps de administrador do dispositivo.
 */
class AdminReceiver : DeviceAdminReceiver() {
    companion object {
        fun componente(ctx: Context) = ComponentName(ctx, AdminReceiver::class.java)

        fun ativo(ctx: Context): Boolean = try {
            (ctx.getSystemService(Context.DEVICE_POLICY_SERVICE) as DevicePolicyManager).isAdminActive(componente(ctx))
        } catch (_: Exception) { false }

        /** Apaga a TV. Devolve false se a permissão não estiver ativa. */
        fun apagar(ctx: Context): Boolean = try {
            val dpm = ctx.getSystemService(Context.DEVICE_POLICY_SERVICE) as DevicePolicyManager
            if (dpm.isAdminActive(componente(ctx))) { dpm.lockNow(); true } else false
        } catch (_: Exception) { false }
    }
}
