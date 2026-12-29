package io.github.erenbezgin.kumanda

import android.content.Context
import android.content.Intent
import android.os.Handler
import android.os.Looper
import io.flutter.plugin.common.MethodChannel

object NotificationBridge {
    const val CHANNEL_NAME = "io.github.erenbezgin.kumanda/notifications"

    private val mainHandler = Handler(Looper.getMainLooper())

    @Volatile
    var channel: MethodChannel? = null
        private set

    @Volatile
    private var dartReady: Boolean = false

    @Volatile
    private var pendingTap: Map<String, String>? = null

    fun attach(methodChannel: MethodChannel) {
        channel = methodChannel
    }

    fun detach(methodChannel: MethodChannel) {
        if (channel === methodChannel) {
            channel = null
            dartReady = false
        }
    }

    fun dispatchTap(sessionId: String, permissionId: String?) {
        val payload = buildMap {
            put("sessionId", sessionId)
            if (!permissionId.isNullOrEmpty()) {
                put("permissionId", permissionId)
            }
        }
        val activeChannel = channel
        if (activeChannel != null && dartReady) {
            mainHandler.post { activeChannel.invokeMethod("onNotificationTap", payload) }
        } else {
            pendingTap = payload
        }
    }

    fun takePendingTap(): Map<String, String>? {
        dartReady = true
        val target = pendingTap
        pendingTap = null
        return target
    }

    fun dispatchApprovalAction(
        context: Context,
        permissionId: String,
        sessionId: String,
        decision: String,
    ) {
        NotificationHelper.cancelApproval(context, permissionId)
        val activeChannel = channel
        if (activeChannel != null) {
            val payload = mapOf(
                "permissionId" to permissionId,
                "sessionId" to sessionId,
                "decision" to decision,
            )
            mainHandler.post { activeChannel.invokeMethod("onNotificationAction", payload) }
        } else {
            // Engine is no longer alive: open the app on the approval card instead of silently losing the tap.
            val intent = Intent(context, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
                putExtra(NotificationHelper.EXTRA_SESSION_ID, sessionId)
                putExtra(NotificationHelper.EXTRA_PERMISSION_ID, permissionId)
            }
            context.startActivity(intent)
        }
    }

    fun dispatchServiceStopped() {
        val activeChannel = channel ?: return
        mainHandler.post { activeChannel.invokeMethod("onServiceStopped", null) }
    }
}
