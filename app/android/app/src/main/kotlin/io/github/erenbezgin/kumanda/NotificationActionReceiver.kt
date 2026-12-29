package io.github.erenbezgin.kumanda

import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

class NotificationActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            NotificationHelper.ACTION_APPROVE -> {
                val keyguard = context.getSystemService(KeyguardManager::class.java)
                if (keyguard?.isKeyguardLocked == true) return
                val permissionId = intent.getStringExtra(NotificationHelper.EXTRA_PERMISSION_ID) ?: return
                val sessionId = intent.getStringExtra(NotificationHelper.EXTRA_SESSION_ID) ?: return
                NotificationBridge.dispatchApprovalAction(context, permissionId, sessionId, "allow")
            }
            NotificationHelper.ACTION_DENY -> {
                val permissionId = intent.getStringExtra(NotificationHelper.EXTRA_PERMISSION_ID) ?: return
                val sessionId = intent.getStringExtra(NotificationHelper.EXTRA_SESSION_ID) ?: return
                NotificationBridge.dispatchApprovalAction(context, permissionId, sessionId, "deny")
            }
            NotificationHelper.ACTION_STOP_SERVICE -> {
                KumandaForegroundService.stop(context)
                NotificationBridge.dispatchServiceStopped()
            }
        }
    }
}
