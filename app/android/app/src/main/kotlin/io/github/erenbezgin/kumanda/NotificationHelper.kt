package io.github.erenbezgin.kumanda

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.drawable.Icon
import android.os.Build

object NotificationHelper {
    const val CHANNEL_SERVICE = "kumanda_service"
    const val CHANNEL_APPROVALS = "kumanda_approvals"
    const val CHANNEL_TURNS = "kumanda_turns"

    const val FOREGROUND_ID = 1

    const val ACTION_APPROVE = "io.github.erenbezgin.kumanda.ACTION_APPROVE"
    const val ACTION_DENY = "io.github.erenbezgin.kumanda.ACTION_DENY"
    const val ACTION_STOP_SERVICE = "io.github.erenbezgin.kumanda.ACTION_STOP_SERVICE"

    const val EXTRA_SESSION_ID = "sessionId"
    const val EXTRA_PERMISSION_ID = "permissionId"
    const val EXTRA_TITLE = "title"
    const val EXTRA_BODY = "body"
    const val EXTRA_STOP_LABEL = "stopLabel"

    private const val STOP_REQUEST_CODE = 2

    fun ensureChannels(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val manager = context.getSystemService(NotificationManager::class.java) ?: return

        val serviceChannel = NotificationChannel(
            CHANNEL_SERVICE,
            "Bağlantı durumu",
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            setShowBadge(false)
            setSound(null, null)
            enableVibration(false)
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
        }

        val approvalsChannel = NotificationChannel(
            CHANNEL_APPROVALS,
            "Onay istekleri",
            NotificationManager.IMPORTANCE_HIGH,
        ).apply {
            lockscreenVisibility = Notification.VISIBILITY_PRIVATE
        }

        val turnsChannel = NotificationChannel(
            CHANNEL_TURNS,
            "Tur bildirimleri",
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            setShowBadge(false)
        }

        manager.createNotificationChannel(serviceChannel)
        manager.createNotificationChannel(approvalsChannel)
        manager.createNotificationChannel(turnsChannel)
    }

    fun approvalNotificationId(permissionId: String): Int =
        1000 + (permissionId.hashCode() and 0x7FFFFFFF) % 900_000

    fun turnNotificationId(sessionId: String): Int =
        1_000_000 + (sessionId.hashCode() and 0x7FFFFFFF) % 900_000

    fun buildForegroundNotification(
        context: Context,
        title: String,
        body: String,
        stopLabel: String,
    ): Notification {
        ensureChannels(context)
        val openIntent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val openPending = PendingIntent.getActivity(
            context,
            FOREGROUND_ID,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val stopIntent = Intent(context, NotificationActionReceiver::class.java).apply {
            action = ACTION_STOP_SERVICE
        }
        val stopPending = PendingIntent.getBroadcast(
            context,
            STOP_REQUEST_CODE,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val stopAction = Notification.Action.Builder(
            Icon.createWithResource(context, R.drawable.ic_notification),
            stopLabel,
            stopPending,
        ).build()

        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(context, CHANNEL_SERVICE)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(context).setPriority(Notification.PRIORITY_LOW)
        }

        return builder
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(title)
            .setContentText(body)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_SERVICE)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setContentIntent(openPending)
            .addAction(stopAction)
            .build()
    }

    fun showApprovalNotification(
        context: Context,
        permissionId: String,
        sessionId: String,
        title: String,
        body: String,
        approveLabel: String,
        denyLabel: String,
    ) {
        ensureChannels(context)
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        val id = approvalNotificationId(permissionId)

        val tapIntent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            putExtra(EXTRA_SESSION_ID, sessionId)
            putExtra(EXTRA_PERMISSION_ID, permissionId)
        }
        val tapPending = PendingIntent.getActivity(
            context,
            id,
            tapIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val approveIntent = Intent(context, NotificationActionReceiver::class.java).apply {
            action = ACTION_APPROVE
            putExtra(EXTRA_PERMISSION_ID, permissionId)
            putExtra(EXTRA_SESSION_ID, sessionId)
        }
        val approvePending = PendingIntent.getBroadcast(
            context,
            id * 2,
            approveIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val denyIntent = Intent(context, NotificationActionReceiver::class.java).apply {
            action = ACTION_DENY
            putExtra(EXTRA_PERMISSION_ID, permissionId)
            putExtra(EXTRA_SESSION_ID, sessionId)
        }
        val denyPending = PendingIntent.getBroadcast(
            context,
            id * 2 + 1,
            denyIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val icon = Icon.createWithResource(context, R.drawable.ic_notification)
        val approveAction = Notification.Action.Builder(icon, approveLabel, approvePending).build()
        val denyAction = Notification.Action.Builder(icon, denyLabel, denyPending).build()

        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(context, CHANNEL_APPROVALS)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(context).setPriority(Notification.PRIORITY_HIGH)
        }

        val notification = builder
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(Notification.BigTextStyle().bigText(body))
            .setAutoCancel(true)
            .setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_MESSAGE)
            .setVisibility(Notification.VISIBILITY_PRIVATE)
            .setContentIntent(tapPending)
            .addAction(approveAction)
            .addAction(denyAction)
            .build()

        manager.notify(id, notification)
    }

    fun showTurnNotification(
        context: Context,
        sessionId: String,
        title: String,
        body: String,
    ) {
        ensureChannels(context)
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        val id = turnNotificationId(sessionId)

        val tapIntent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            putExtra(EXTRA_SESSION_ID, sessionId)
        }
        val tapPending = PendingIntent.getActivity(
            context,
            id,
            tapIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(context, CHANNEL_TURNS)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(context).setPriority(Notification.PRIORITY_LOW)
        }

        val notification = builder
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(Notification.BigTextStyle().bigText(body))
            .setAutoCancel(true)
            .setContentIntent(tapPending)
            .build()

        manager.notify(id, notification)
    }

    fun cancelApproval(context: Context, permissionId: String) {
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        manager.cancel(approvalNotificationId(permissionId))
    }

    fun cancelAllTransient(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        for (active in manager.activeNotifications) {
            if (active.id != FOREGROUND_ID) {
                manager.cancel(active.id)
            }
        }
    }
}
