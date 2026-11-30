package io.github.erenbezgin.kumanda

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder

class KumandaForegroundService : Service() {
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val title = intent?.getStringExtra(NotificationHelper.EXTRA_TITLE) ?: "Kumanda bağlı"
        val body = intent?.getStringExtra(NotificationHelper.EXTRA_BODY) ?: ""
        val stopLabel = intent?.getStringExtra(NotificationHelper.EXTRA_STOP_LABEL) ?: "Durdur"

        val notification = NotificationHelper.buildForegroundNotification(this, title, body, stopLabel)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(
                NotificationHelper.FOREGROUND_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_REMOTE_MESSAGING,
            )
        } else {
            startForeground(NotificationHelper.FOREGROUND_ID, notification)
        }
        return START_NOT_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        stopSelf()
        super.onTaskRemoved(rootIntent)
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        fun startOrUpdate(context: Context, title: String, body: String, stopLabel: String) {
            val intent = Intent(context, KumandaForegroundService::class.java).apply {
                putExtra(NotificationHelper.EXTRA_TITLE, title)
                putExtra(NotificationHelper.EXTRA_BODY, body)
                putExtra(NotificationHelper.EXTRA_STOP_LABEL, stopLabel)
            }
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
            } catch (_: Exception) {
                // Ignore ForegroundServiceStartNotAllowedException when the OS blocks background start.
            }
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, KumandaForegroundService::class.java))
        }
    }
}
