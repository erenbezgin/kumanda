package io.github.erenbezgin.kumanda

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import android.security.keystore.KeyProtection
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.security.InvalidKeyException
import java.security.KeyStore
import javax.crypto.Mac
import javax.crypto.SecretKey
import javax.crypto.spec.SecretKeySpec

/**
 * Android Keystore + framework BiometricPrompt channel for the phone terminal
 * unlock key (TASARIM.md §5.1).
 *
 * The imported key is stored as a non-exportable HMAC-SHA256 key that requires
 * strong biometric or device credential authentication for every single use.
 * Raw key bytes, signed messages, and MAC outputs are never logged or placed
 * in error messages.
 */
class TerminalKeyChannel(
    private val activity: Activity,
    messenger: BinaryMessenger,
) : MethodChannel.MethodCallHandler {
    private val channel = MethodChannel(messenger, CHANNEL_NAME)
    private val mainHandler = Handler(Looper.getMainLooper())

    private var pendingSign: MethodChannel.Result? = null
    private var activeCancel: CancellationSignal? = null
    private var receiverRegistered = false

    @Volatile
    private var disposed = false

    private val screenOffReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action != Intent.ACTION_SCREEN_OFF || disposed) return
            mainHandler.post {
                if (!disposed) {
                    channel.invokeMethod("onScreenOff", null)
                }
            }
        }
    }

    init {
        channel.setMethodCallHandler(this)
        registerScreenOffReceiver()
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "isSupported" -> result.success(isSupported())
            "hasKey" -> result.success(hasKey())
            "importKey" -> importKey(call, result)
            "deleteKey" -> deleteKey(result)
            "sign" -> sign(call, result)
            else -> result.notImplemented()
        }
    }

    private fun isSupported(): Boolean = Build.VERSION.SDK_INT >= Build.VERSION_CODES.R

    private fun hasKey(): Boolean {
        if (!isSupported()) return false
        return try {
            loadKeyStore().containsAlias(KEY_ALIAS)
        } catch (_: Exception) {
            false
        }
    }

    private fun importKey(call: MethodCall, result: MethodChannel.Result) {
        if (!isSupported()) {
            result.error("unsupported", UNSUPPORTED_MESSAGE, null)
            return
        }
        val keyBytes = call.argument<ByteArray>("key")
        if (keyBytes == null) {
            result.error("bad_args", "Terminal anahtarı eksik", null)
            return
        }
        try {
            if (keyBytes.size != KEY_LENGTH_BYTES) {
                result.error("bad_args", "Terminal anahtarı geçersiz boyutta", null)
                return
            }
            val biometricManager = activity.getSystemService(BiometricManager::class.java)
            val canAuth = biometricManager?.canAuthenticate(ALLOWED_AUTHENTICATORS)
                ?: BiometricManager.BIOMETRIC_ERROR_HW_UNAVAILABLE
            if (canAuth == BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED) {
                result.error("no_screen_lock", NO_SCREEN_LOCK_MESSAGE, null)
                return
            }
            if (canAuth != BiometricManager.BIOMETRIC_SUCCESS) {
                result.error("unavailable", UNAVAILABLE_MESSAGE, null)
                return
            }

            val keyStore = loadKeyStore()
            val secretKey = SecretKeySpec(keyBytes, KeyProperties.KEY_ALGORITHM_HMAC_SHA256)
            val protection = KeyProtection.Builder(KeyProperties.PURPOSE_SIGN)
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setUserAuthenticationRequired(true)
                .setUserAuthenticationParameters(0, KEY_AUTH_TYPES)
                .setInvalidatedByBiometricEnrollment(true)
                .build()
            if (keyStore.containsAlias(KEY_ALIAS)) {
                keyStore.deleteEntry(KEY_ALIAS)
            }
            keyStore.setEntry(KEY_ALIAS, KeyStore.SecretKeyEntry(secretKey), protection)
            result.success(null)
        } catch (_: IllegalStateException) {
            result.error("no_screen_lock", NO_SCREEN_LOCK_MESSAGE, null)
        } catch (e: Exception) {
            Log.w("kumanda", "terminal key import failed: ${e.javaClass.simpleName}")
            result.error("import_failed", "Terminal anahtarı Keystore'a kaydedilemedi", null)
        } finally {
            keyBytes.fill(0)
        }
    }

    private fun deleteKey(result: MethodChannel.Result) {
        if (!isSupported()) {
            result.success(null)
            return
        }
        try {
            deleteKeyInternal()
            result.success(null)
        } catch (_: Exception) {
            result.error("delete_failed", "Terminal anahtarı silinemedi", null)
        }
    }

    private fun deleteKeyInternal() {
        val keyStore = loadKeyStore()
        if (keyStore.containsAlias(KEY_ALIAS)) {
            keyStore.deleteEntry(KEY_ALIAS)
        }
    }

    private fun sign(call: MethodCall, result: MethodChannel.Result) {
        if (!isSupported()) {
            result.error("unsupported", UNSUPPORTED_MESSAGE, null)
            return
        }
        if (pendingSign != null) {
            result.error("busy", "Kimlik doğrulama zaten açık", null)
            return
        }
        val rawMessage = call.argument<ByteArray>("message")
        if (rawMessage == null || rawMessage.isEmpty()) {
            result.error("bad_args", "İmzalanacak veri eksik", null)
            return
        }
        val message = rawMessage.copyOf()
        val title = call.argument<String>("title")?.takeIf { it.isNotBlank() } ?: "Terminali aç"
        val subtitle = call.argument<String>("subtitle")?.takeIf { it.isNotBlank() }

        val secretKey = try {
            val keyStore = loadKeyStore()
            if (!keyStore.containsAlias(KEY_ALIAS)) {
                message.fill(0)
                result.error("no_key", NO_KEY_MESSAGE, null)
                return
            }
            keyStore.getKey(KEY_ALIAS, null) as? SecretKey
        } catch (_: KeyPermanentlyInvalidatedException) {
            message.fill(0)
            deleteKeyQuietly()
            result.error("key_invalidated", KEY_INVALIDATED_MESSAGE, null)
            return
        } catch (_: Exception) {
            message.fill(0)
            result.error("auth_failed", "Terminal anahtarı okunamadı", null)
            return
        }
        if (secretKey == null) {
            message.fill(0)
            result.error("no_key", NO_KEY_MESSAGE, null)
            return
        }

        val biometricManager = activity.getSystemService(BiometricManager::class.java)
        val canAuth = biometricManager?.canAuthenticate(ALLOWED_AUTHENTICATORS)
            ?: BiometricManager.BIOMETRIC_ERROR_HW_UNAVAILABLE
        if (canAuth == BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED) {
            message.fill(0)
            result.error("no_screen_lock", NO_SCREEN_LOCK_MESSAGE, null)
            return
        }
        if (canAuth != BiometricManager.BIOMETRIC_SUCCESS) {
            message.fill(0)
            result.error("unavailable", UNAVAILABLE_MESSAGE, null)
            return
        }

        val mac = try {
            Mac.getInstance(KeyProperties.KEY_ALGORITHM_HMAC_SHA256).also { it.init(secretKey) }
        } catch (_: KeyPermanentlyInvalidatedException) {
            message.fill(0)
            deleteKeyQuietly()
            result.error("key_invalidated", KEY_INVALIDATED_MESSAGE, null)
            return
        } catch (_: InvalidKeyException) {
            message.fill(0)
            deleteKeyQuietly()
            result.error("key_invalidated", KEY_INVALIDATED_MESSAGE, null)
            return
        } catch (_: Exception) {
            message.fill(0)
            result.error("auth_failed", "Terminal anahtarı hazırlanamadı", null)
            return
        }

        val builder = BiometricPrompt.Builder(activity)
            .setTitle(title)
            .setAllowedAuthenticators(ALLOWED_AUTHENTICATORS)
        if (subtitle != null) {
            builder.setSubtitle(subtitle)
        }
        val prompt = builder.build()
        val cancelSignal = CancellationSignal()
        pendingSign = result
        activeCancel = cancelSignal

        val callback = object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(authResult: BiometricPrompt.AuthenticationResult) {
                val pending = consumePending() ?: run {
                    message.fill(0)
                    return
                }
                try {
                    val authedMac = authResult.cryptoObject?.mac
                    if (authedMac == null) {
                        pending.error("auth_failed", "Kimlik doğrulama nesnesi alınamadı", null)
                        return
                    }
                    pending.success(authedMac.doFinal(message))
                } catch (_: KeyPermanentlyInvalidatedException) {
                    deleteKeyQuietly()
                    pending.error("key_invalidated", KEY_INVALIDATED_MESSAGE, null)
                } catch (_: Exception) {
                    pending.error("auth_failed", "İmza oluşturulamadı", null)
                } finally {
                    message.fill(0)
                }
            }

            override fun onAuthenticationError(errorCode: Int, errString: CharSequence?) {
                message.fill(0)
                val pending = consumePending() ?: return
                val code = if (
                    errorCode == BiometricPrompt.BIOMETRIC_ERROR_USER_CANCELED ||
                    errorCode == BiometricPrompt.BIOMETRIC_ERROR_CANCELED
                ) {
                    "cancelled"
                } else {
                    "auth_error"
                }
                val text = if (code == "cancelled") {
                    "Kimlik doğrulama iptal edildi"
                } else {
                    errString?.toString()?.takeIf { it.isNotBlank() } ?: "Kimlik doğrulama başarısız"
                }
                pending.error(code, text, null)
            }

            override fun onAuthenticationFailed() {
                // Single rejected touch; the system prompt remains open for retry.
            }
        }

        try {
            prompt.authenticate(
                BiometricPrompt.CryptoObject(mac),
                cancelSignal,
                activity.mainExecutor,
                callback,
            )
        } catch (_: Exception) {
            message.fill(0)
            consumePending()?.error("auth_failed", "Kimlik doğrulama başlatılamadı", null)
        }
    }

    private fun consumePending(): MethodChannel.Result? {
        activeCancel = null
        val current = pendingSign
        pendingSign = null
        return current
    }

    private fun deleteKeyQuietly() {
        try {
            deleteKeyInternal()
        } catch (_: Exception) {
        }
    }

    private fun loadKeyStore(): KeyStore =
        KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }

    private fun registerScreenOffReceiver() {
        if (receiverRegistered) return
        val filter = IntentFilter(Intent.ACTION_SCREEN_OFF)
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                activity.registerReceiver(screenOffReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
            } else {
                activity.registerReceiver(screenOffReceiver, filter)
            }
            receiverRegistered = true
        } catch (_: Exception) {
        }
    }

    fun dispose() {
        if (disposed) return
        disposed = true
        activeCancel?.cancel()
        activeCancel = null
        pendingSign = null
        if (receiverRegistered) {
            try {
                activity.unregisterReceiver(screenOffReceiver)
            } catch (_: IllegalArgumentException) {
            }
            receiverRegistered = false
        }
        channel.setMethodCallHandler(null)
    }

    companion object {
        const val CHANNEL_NAME = "io.github.erenbezgin.kumanda/terminal_key"
        private const val ANDROID_KEYSTORE = "AndroidKeyStore"
        private const val KEY_ALIAS = "kumanda.terminal.hmac"
        private const val KEY_LENGTH_BYTES = 32
        private const val UNSUPPORTED_MESSAGE = "Terminal için Android 11 gerekir"
        private const val NO_KEY_MESSAGE = "Terminal anahtarı eşleştirilmemiş"
        private const val KEY_INVALIDATED_MESSAGE =
            "Terminal anahtarı geçersiz oldu; yeniden eşleştirin"
        private const val NO_SCREEN_LOCK_MESSAGE =
            "Telefonda parmak izi veya ekran kilidi ayarlı değil"
        private const val UNAVAILABLE_MESSAGE =
            "Bu cihazda güvenli kimlik doğrulama kullanılamıyor"
        private const val ALLOWED_AUTHENTICATORS =
            BiometricManager.Authenticators.BIOMETRIC_STRONG or
                BiometricManager.Authenticators.DEVICE_CREDENTIAL
        private const val KEY_AUTH_TYPES =
            KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL
    }
}
