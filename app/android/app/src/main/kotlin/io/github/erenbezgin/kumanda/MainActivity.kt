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
    private var methodChannel: MethodChannel? = null
    private var fileTransferChannel: FileTransferChannel? = null
    private var terminalKeyChannel: TerminalKeyChannel? = null
    private var voiceChannel: VoiceChannel? = null
    private var pendingPermissionResult: MethodChannel.Result? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        handleTapIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleTapIntent(intent)
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        NotificationHelper.ensureChannels(this)
        val channel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, NotificationBridge.CHANNEL_NAME)
        methodChannel = channel
        NotificationBridge.attach(channel)
        channel.setMethodCallHandler(::handleMethodCall)
        fileTransferChannel = FileTransferChannel(this, flutterEngine.dartExecutor.binaryMessenger)
        terminalKeyChannel = TerminalKeyChannel(this, flutterEngine.dartExecutor.binaryMessenger)
        voiceChannel = VoiceChannel(this, flutterEngine.dartExecutor.binaryMessenger)
    }

    override fun onStop() {
        voiceChannel?.onHidden()
        super.onStop()
    }

    override fun onDestroy() {
        voiceChannel?.dispose()
        voiceChannel = null
        terminalKeyChannel?.dispose()
        terminalKeyChannel = null
        fileTransferChannel?.dispose()
        fileTransferChannel = null
        methodChannel?.let {
            it.setMethodCallHandler(null)
            NotificationBridge.detach(it)
        }
        methodChannel = null
        super.onDestroy()
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (fileTransferChannel?.onActivityResult(requestCode, resultCode, data) == true) {
            return
        }
        @Suppress("DEPRECATION")
        super.onActivityResult(requestCode, resultCode, data)
    }

    private fun handleTapIntent(intent: Intent?) {
        if (intent == null) return
        val sessionId = intent.getStringExtra(NotificationHelper.EXTRA_SESSION_ID) ?: return
        val permissionId = intent.getStringExtra(NotificationHelper.EXTRA_PERMISSION_ID)
        intent.removeExtra(NotificationHelper.EXTRA_SESSION_ID)
        intent.removeExtra(NotificationHelper.EXTRA_PERMISSION_ID)
        NotificationBridge.dispatchTap(sessionId, permissionId)
    }

    private fun handleMethodCall(call: MethodCall, result: MethodChannel.Result) {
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
                val permissionId = call.argument<String>("permissionId") ?: ""
                val sessionId = call.argument<String>("sessionId") ?: ""
                val title = call.argument<String>("title") ?: ""
                val body = call.argument<String>("body") ?: ""
                val approveLabel = call.argument<String>("approveLabel") ?: "Onayla"
                val denyLabel = call.argument<String>("denyLabel") ?: "Reddet"
                val reviewLabel = call.argument<String>("reviewLabel") ?: "Uygulamada incele"
                val allowQuickApprove = call.argument<Boolean>("allowQuickApprove") ?: false
                val publicText = call.argument<String>("publicText") ?: "Onay bekliyor"
                if (permissionId.isNotEmpty() && sessionId.isNotEmpty()) {
                    NotificationHelper.showApprovalNotification(
                        this,
                        permissionId = permissionId,
                        sessionId = sessionId,
                        title = title,
                        body = body,
                        approveLabel = approveLabel,
                        denyLabel = denyLabel,
                        reviewLabel = reviewLabel,
                        allowQuickApprove = allowQuickApprove,
                        publicText = publicText,
                    )
                }
                result.success(null)
            }
            "cancelApproval" -> {
                val permissionId = call.argument<String>("permissionId") ?: ""
                if (permissionId.isNotEmpty()) {
                    NotificationHelper.cancelApproval(this, permissionId)
                }
                result.success(null)
            }
            "showTurn" -> {
                val sessionId = call.argument<String>("sessionId") ?: ""
                val title = call.argument<String>("title") ?: ""
                val body = call.argument<String>("body") ?: ""
                val publicText = call.argument<String>("publicText") ?: "Tur bildirimi"
                if (sessionId.isNotEmpty()) {
                    NotificationHelper.showTurnNotification(this, sessionId, title, body, publicText)
                }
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
                result.success(permissionStatus())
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

    private fun permissionStatus(): Map<String, Boolean> {
        val manager = getSystemService(NotificationManager::class.java)
        val channelEnabled = manager?.areNotificationsEnabled() ?: true
        val needsRuntime = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU
        val runtimeGranted = if (needsRuntime) {
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        } else {
            true
        }
        val power = getSystemService(PowerManager::class.java)
        val ignoringBattery = power?.isIgnoringBatteryOptimizations(packageName) ?: true
        return mapOf(
            "notificationsGranted" to (channelEnabled && runtimeGranted),
            "needsNotificationPermission" to needsRuntime,
            "ignoringBatteryOptimizations" to ignoringBattery,
        )
    }

    private fun requestNotificationPermission(result: MethodChannel.Result) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
            result.success(true)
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
        if (voiceChannel?.onRequestPermissionsResult(requestCode, grantResults) == true) return
        if (requestCode == REQ_POST_NOTIFICATIONS) {
            val granted = grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED
            pendingPermissionResult?.success(granted)
            pendingPermissionResult = null
            return
        }
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
    }

    private fun openNotificationSettings() {
        val intent = Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).apply {
            putExtra(Settings.EXTRA_APP_PACKAGE, packageName)
        }
        try {
            startActivity(intent)
        } catch (_: Exception) {
            val fallback = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))
            startActivity(fallback)
        }
    }

    private fun requestIgnoreBatteryOptimizations() {
        val direct = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName"))
        try {
            startActivity(direct)
        } catch (_: Exception) {
            val fallback = Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)
            startActivity(fallback)
        }
    }

    companion object {
        private const val REQ_POST_NOTIFICATIONS = 7001
    }
}
