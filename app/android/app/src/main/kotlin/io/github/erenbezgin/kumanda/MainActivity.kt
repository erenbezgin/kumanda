package io.github.erenbezgin.kumanda

import android.Manifest
import android.app.NotificationManager
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    private var notificationChannel: MethodChannel? = null
    private var pendingPermissionResult: MethodChannel.Result? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        handleNotificationIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleNotificationIntent(intent)
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        val channel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, NotificationBridge.CHANNEL_NAME)
        channel.setMethodCallHandler(::onMethodCall)
        notificationChannel = channel
        NotificationBridge.attach(channel)
    }

    override fun onDestroy() {
        notificationChannel?.let {
            it.setMethodCallHandler(null)
            NotificationBridge.detach(it)
        }
        notificationChannel = null
        super.onDestroy()
    }

    private fun handleNotificationIntent(intent: Intent?) {
        if (intent == null) return
        val sessionId = intent.getStringExtra(NotificationHelper.EXTRA_SESSION_ID) ?: return
        val permissionId = intent.getStringExtra(NotificationHelper.EXTRA_PERMISSION_ID)
        intent.removeExtra(NotificationHelper.EXTRA_SESSION_ID)
        intent.removeExtra(NotificationHelper.EXTRA_PERMISSION_ID)
        NotificationBridge.dispatchTap(sessionId, permissionId)
    }

    private fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "startService", "updateService" -> {
                val title = call.argument<String>("title") ?: "Kumanda bağlı"
                val body = call.argument<String>("body") ?: ""
                val stopLabel = call.argument<String>("stopLabel") ?: "Durdur"
                KumandaForegroundService.startOrUpdate(this, title, body, stopLabel)
                result.success(null)
            }
            "stopService" -> {
                KumandaForegroundService.stop(this)
                result.success(null)
            }
            "showApproval" -> {
                val permissionId = call.argument<String>("permissionId")
                val sessionId = call.argument<String>("sessionId")
                val title = call.argument<String>("title") ?: ""
                val body = call.argument<String>("body") ?: ""
                val approveLabel = call.argument<String>("approveLabel") ?: "Onayla"
                val denyLabel = call.argument<String>("denyLabel") ?: "Reddet"
                if (permissionId.isNullOrEmpty() || sessionId.isNullOrEmpty()) {
                    result.error("invalid_args", "permissionId and sessionId are required", null)
                    return
                }
                NotificationHelper.showApprovalNotification(
                    this,
                    permissionId = permissionId,
                    sessionId = sessionId,
                    title = title,
                    body = body,
                    approveLabel = approveLabel,
                    denyLabel = denyLabel,
                )
                result.success(null)
            }
            "cancelApproval" -> {
                val permissionId = call.argument<String>("permissionId")
                if (!permissionId.isNullOrEmpty()) {
                    NotificationHelper.cancelApproval(this, permissionId)
                }
                result.success(null)
            }
            "showTurn" -> {
                val sessionId = call.argument<String>("sessionId")
                val title = call.argument<String>("title") ?: ""
                val body = call.argument<String>("body") ?: ""
                if (sessionId.isNullOrEmpty()) {
                    result.error("invalid_args", "sessionId is required", null)
                    return
                }
                NotificationHelper.showTurnNotification(this, sessionId = sessionId, title = title, body = body)
                result.success(null)
            }
            "cancelAllTransient" -> {
                NotificationHelper.cancelAllTransient(this)
                result.success(null)
            }
            "takeInitialLaunchTarget" -> {
                result.success(NotificationBridge.takePendingTap())
            }
            "getPermissionStatus" -> {
                result.success(
                    mapOf(
                        "notificationsGranted" to areNotificationsGranted(),
                        "needsNotificationPermission" to (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU),
                        "ignoringBatteryOptimizations" to isIgnoringBatteryOptimizations(),
                    ),
                )
            }
            "requestNotificationPermission" -> {
                requestNotificationPermission(result)
            }
            "openNotificationSettings" -> {
                openNotificationSettings()
                result.success(null)
            }
            "requestIgnoreBatteryOptimizations" -> {
                requestIgnoreBatteryOptimizations()
                result.success(null)
            }
            else -> result.notImplemented()
        }
    }

    private fun areNotificationsGranted(): Boolean {
        val manager = getSystemService(NotificationManager::class.java)
        val enabled = manager?.areNotificationsEnabled() ?: true
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            return enabled && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        }
        return enabled
    }

    private fun isIgnoringBatteryOptimizations(): Boolean {
        val power = getSystemService(PowerManager::class.java) ?: return false
        return power.isIgnoringBatteryOptimizations(packageName)
    }

    private fun requestNotificationPermission(result: MethodChannel.Result) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
            result.success(areNotificationsGranted())
            return
        }
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) {
            result.success(true)
            return
        }
        if (pendingPermissionResult != null) {
            result.error("busy", "Notification permission request already in progress", null)
            return
        }
        pendingPermissionResult = result
        requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQ_POST_NOTIFICATIONS)
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray,
    ) {
        if (requestCode == REQ_POST_NOTIFICATIONS) {
            val granted = grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED
            pendingPermissionResult?.success(granted)
            pendingPermissionResult = null
            return
        }
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
    }

    private fun openNotificationSettings() {
        val intent = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).apply {
                putExtra(Settings.EXTRA_APP_PACKAGE, packageName)
            }
        } else {
            Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))
        }
        try {
            startActivity(intent)
        } catch (_: Exception) {
            startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
        }
    }

    private fun requestIgnoreBatteryOptimizations() {
        val direct = Intent(
            Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
            Uri.parse("package:$packageName"),
        )
        try {
            startActivity(direct)
        } catch (_: Exception) {
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        }
    }

    companion object {
        private const val REQ_POST_NOTIFICATIONS = 7001
    }
}
