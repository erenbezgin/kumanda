package io.github.erenbezgin.kumanda

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.provider.DocumentsContract
import android.provider.OpenableColumns
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.io.FileOutputStream
import java.io.InputStream
import java.io.OutputStream
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors

/**
 * Storage Access Framework bridge (`ACTION_CREATE_DOCUMENT` / `ACTION_OPEN_DOCUMENT`)
 * for streaming file downloads and uploads without storage permissions.
 */
class FileTransferChannel(
    private val activity: Activity,
    messenger: BinaryMessenger,
) : MethodChannel.MethodCallHandler {
    private val channel = MethodChannel(messenger, CHANNEL_NAME)
    private val mainHandler = Handler(Looper.getMainLooper())
    private val executor = Executors.newSingleThreadExecutor()
    private val saves = ConcurrentHashMap<String, SaveEntry>()
    private val uploads = ConcurrentHashMap<String, UploadEntry>()

    private var pendingPick: PendingPick? = null

    @Volatile
    private var disposed = false

    init {
        channel.setMethodCallHandler(this)
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "pickSaveTarget" -> {
                val suggestedName = call.argument<String>("suggestedName") ?: "file"
                val mimeType = call.argument<String>("mimeType") ?: "application/octet-stream"
                startPick(
                    kind = PickKind.SAVE,
                    intent = Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
                        addCategory(Intent.CATEGORY_OPENABLE)
                        type = mimeType
                        putExtra(Intent.EXTRA_TITLE, suggestedName)
                    },
                    result = result,
                )
            }
            "resetSaveTarget" -> {
                val id = call.argument<String>("id")
                if (id == null) {
                    result.error("bad_args", "Missing save target id", null)
                    return
                }
                executor.execute {
                    val entry = saves[id]
                    if (entry == null) {
                        postError(result, "not_found", "Unknown save target")
                        return@execute
                    }
                    closeQuietly(entry.stream)
                    entry.stream = null
                    postSuccess(result, null)
                }
            }
            "writeSaveChunk" -> {
                val id = call.argument<String>("id")
                val bytes = call.argument<ByteArray>("bytes")
                if (id == null || bytes == null) {
                    result.error("bad_args", "Missing save target id or bytes", null)
                    return
                }
                executor.execute {
                    val entry = saves[id]
                    if (entry == null) {
                        postError(result, "not_found", "Unknown save target")
                        return@execute
                    }
                    try {
                        val stream = entry.stream ?: openTruncatedOutputStream(entry.uri).also {
                            entry.stream = it
                        }
                        if (bytes.isNotEmpty()) {
                            stream.write(bytes)
                        }
                        postSuccess(result, null)
                    } catch (e: Exception) {
                        postError(result, "write_failed", e.message ?: "Write failed")
                    }
                }
            }
            "finishSaveTarget" -> {
                val id = call.argument<String>("id")
                val delete = call.argument<Boolean>("delete") ?: false
                if (id == null) {
                    result.error("bad_args", "Missing save target id", null)
                    return
                }
                executor.execute {
                    val entry = saves.remove(id)
                    if (entry == null) {
                        postSuccess(result, null)
                        return@execute
                    }
                    var closeError: Exception? = null
                    entry.stream?.let { stream ->
                        try {
                            if (!delete) {
                                stream.flush()
                            }
                            stream.close()
                        } catch (e: Exception) {
                            closeError = e
                        } finally {
                            entry.stream = null
                        }
                    }
                    if (delete) {
                        try {
                            DocumentsContract.deleteDocument(activity.contentResolver, entry.uri)
                        } catch (_: Exception) {
                            // Some providers do not support deleting newly created documents.
                        }
                    }
                    if (closeError != null && !delete) {
                        postError(result, "close_failed", closeError?.message ?: "Close failed")
                    } else {
                        postSuccess(result, null)
                    }
                }
            }
            "pickUploadSource" -> {
                startPick(
                    kind = PickKind.UPLOAD,
                    intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                        addCategory(Intent.CATEGORY_OPENABLE)
                        type = "*/*"
                    },
                    result = result,
                )
            }
            "readUploadChunk" -> {
                val id = call.argument<String>("id")
                val maxBytes = call.argument<Int>("maxBytes") ?: 0
                if (id == null || maxBytes <= 0) {
                    result.error("bad_args", "Invalid upload chunk request", null)
                    return
                }
                executor.execute {
                    val entry = uploads[id]
                    if (entry == null) {
                        postError(result, "not_found", "Unknown upload source")
                        return@execute
                    }
                    try {
                        val stream = entry.stream ?: activity.contentResolver.openInputStream(entry.uri)?.also {
                            entry.stream = it
                        } ?: throw IllegalStateException("Could not open input stream")
                        val buffer = ByteArray(maxBytes)
                        var total = 0
                        while (total < maxBytes) {
                            val read = stream.read(buffer, total, maxBytes - total)
                            if (read <= 0) break
                            total += read
                        }
                        if (total > 0) {
                            entry.digest.update(buffer, 0, total)
                        }
                        val chunk = if (total == buffer.size) buffer else buffer.copyOf(total)
                        postSuccess(result, chunk)
                    } catch (e: Exception) {
                        postError(result, "read_failed", e.message ?: "Read failed")
                    }
                }
            }
            "finishUploadDigest" -> {
                val id = call.argument<String>("id")
                if (id == null) {
                    result.error("bad_args", "Missing upload source id", null)
                    return
                }
                executor.execute {
                    val entry = uploads[id]
                    if (entry == null) {
                        postError(result, "not_found", "Unknown upload source")
                        return@execute
                    }
                    postSuccess(result, toHex(entry.digest.digest()))
                }
            }
            "closeUploadSource" -> {
                val id = call.argument<String>("id")
                if (id == null) {
                    result.success(null)
                    return
                }
                executor.execute {
                    val entry = uploads.remove(id)
                    if (entry != null) {
                        closeQuietly(entry.stream)
                        entry.stream = null
                    }
                    postSuccess(result, null)
                }
            }
            else -> result.notImplemented()
        }
    }

    private fun startPick(kind: PickKind, intent: Intent, result: MethodChannel.Result) {
        if (pendingPick != null) {
            result.error("busy", "A file dialog is already open", null)
            return
        }
        val requestCode = if (kind == PickKind.SAVE) REQ_SAVE_DOCUMENT else REQ_OPEN_DOCUMENT
        pendingPick = PendingPick(kind, requestCode, result)
        try {
            @Suppress("DEPRECATION")
            activity.startActivityForResult(intent, requestCode)
        } catch (e: Exception) {
            pendingPick = null
            result.error("launch_failed", e.message ?: "Could not open file dialog", null)
        }
    }

    fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?): Boolean {
        val pending = pendingPick ?: return false
        if (pending.requestCode != requestCode) return false
        pendingPick = null
        val uri = if (resultCode == Activity.RESULT_OK) data?.data else null
        if (uri == null) {
            pending.result.success(null)
            return true
        }
        when (pending.kind) {
            PickKind.SAVE -> executor.execute {
                val id = UUID.randomUUID().toString()
                val name = resolveDisplayName(uri)
                saves[id] = SaveEntry(uri)
                postSuccess(pending.result, mapOf("id" to id, "name" to name))
            }
            PickKind.UPLOAD -> executor.execute {
                try {
                    val id = UUID.randomUUID().toString()
                    val name = resolveDisplayName(uri)
                    val size = resolveFileSize(uri)
                    uploads[id] = UploadEntry(uri)
                    postSuccess(pending.result, mapOf("id" to id, "name" to name, "size" to size))
                } catch (e: Exception) {
                    postError(pending.result, "stat_failed", e.message ?: "Could not inspect file")
                }
            }
        }
        return true
    }

    fun dispose() {
        if (disposed) return
        disposed = true
        channel.setMethodCallHandler(null)
        pendingPick = null
        executor.execute {
            for (entry in saves.values) {
                closeQuietly(entry.stream)
                entry.stream = null
            }
            saves.clear()
            for (entry in uploads.values) {
                closeQuietly(entry.stream)
                entry.stream = null
            }
            uploads.clear()
        }
        executor.shutdown()
    }

    private fun openTruncatedOutputStream(uri: Uri): OutputStream {
        try {
            val stream = activity.contentResolver.openOutputStream(uri, "wt")
            if (stream != null) return stream
        } catch (_: Exception) {
            // Some providers reject "wt"; fall back to "w" and truncate if seekable.
        }
        val stream = activity.contentResolver.openOutputStream(uri, "w")
            ?: activity.contentResolver.openOutputStream(uri)
            ?: throw IllegalStateException("Could not open output stream")
        if (stream is FileOutputStream) {
            try {
                stream.channel.truncate(0)
            } catch (_: Exception) {
                // Non-seekable provider; newly created document is already empty.
            }
        }
        return stream
    }

    private fun resolveDisplayName(uri: Uri): String {
        try {
            activity.contentResolver.query(
                uri,
                arrayOf(OpenableColumns.DISPLAY_NAME),
                null,
                null,
                null,
            )?.use { cursor ->
                if (cursor.moveToFirst()) {
                    val index = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    if (index >= 0 && !cursor.isNull(index)) {
                        val name = cursor.getString(index)
                        if (!name.isNullOrEmpty()) return name
                    }
                }
            }
        } catch (_: Exception) {
            // Fall through to lastPathSegment.
        }
        return uri.lastPathSegment?.substringAfterLast('/')?.takeIf { it.isNotEmpty() } ?: "file"
    }

    private fun resolveFileSize(uri: Uri): Long {
        try {
            activity.contentResolver.query(
                uri,
                arrayOf(OpenableColumns.SIZE),
                null,
                null,
                null,
            )?.use { cursor ->
                if (cursor.moveToFirst()) {
                    val index = cursor.getColumnIndex(OpenableColumns.SIZE)
                    if (index >= 0 && !cursor.isNull(index)) {
                        val size = cursor.getLong(index)
                        if (size >= 0L) return size
                    }
                }
            }
        } catch (_: Exception) {
            // Fall through to AssetFileDescriptor.
        }
        try {
            activity.contentResolver.openAssetFileDescriptor(uri, "r")?.use { afd ->
                if (afd.length >= 0L) return afd.length
            }
        } catch (_: Exception) {
            // Fall through to bounded stream count.
        }
        val stream = activity.contentResolver.openInputStream(uri)
            ?: throw IllegalStateException("Could not open input stream")
        stream.use { input ->
            val buffer = ByteArray(64 * 1024)
            var total = 0L
            while (total <= MAX_MEASURE_BYTES) {
                val read = input.read(buffer)
                if (read <= 0) return total
                total += read
            }
            return total
        }
    }

    private fun postSuccess(result: MethodChannel.Result, value: Any?) {
        if (disposed) return
        mainHandler.post {
            if (!disposed) result.success(value)
        }
    }

    private fun postError(result: MethodChannel.Result, code: String, message: String) {
        if (disposed) return
        mainHandler.post {
            if (!disposed) result.error(code, message, null)
        }
    }

    private fun closeQuietly(stream: java.io.Closeable?) {
        try {
            stream?.close()
        } catch (_: Exception) {
        }
    }

    private fun toHex(bytes: ByteArray): String {
        val hex = "0123456789abcdef"
        val out = CharArray(bytes.size * 2)
        for (i in bytes.indices) {
            val v = bytes[i].toInt() and 0xFF
            out[i * 2] = hex[v ushr 4]
            out[i * 2 + 1] = hex[v and 0x0F]
        }
        return String(out)
    }

    private enum class PickKind { SAVE, UPLOAD }

    private class PendingPick(
        val kind: PickKind,
        val requestCode: Int,
        val result: MethodChannel.Result,
    )

    private class SaveEntry(
        val uri: Uri,
        var stream: OutputStream? = null,
    )

    private class UploadEntry(
        val uri: Uri,
        var stream: InputStream? = null,
        val digest: MessageDigest = MessageDigest.getInstance("SHA-256"),
    )

    companion object {
        const val CHANNEL_NAME = "io.github.erenbezgin.kumanda/files"
        private const val REQ_SAVE_DOCUMENT = 7101
        private const val REQ_OPEN_DOCUMENT = 7102
        private const val MAX_MEASURE_BYTES = 1024L * 1024L * 1024L
    }
}
