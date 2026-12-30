package io.github.erenbezgin.kumanda

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.util.Locale

/**
 * The phone's own speech recognition and text-to-speech. Audio is only
 * captured while the app asked to listen and is visible; nothing is recorded.
 * Every listen/speak carries an id so late results of an older one are ignored.
 */
class VoiceChannel(
    private val activity: Activity,
    messenger: BinaryMessenger,
) : MethodChannel.MethodCallHandler {
    private val channel = MethodChannel(messenger, CHANNEL_NAME)
    private var recognizer: SpeechRecognizer? = null
    private var listenId = 0
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var pendingSpeech: (() -> Unit)? = null
    private var pendingPermission: MethodChannel.Result? = null
    private var disposed = false

    init {
        channel.setMethodCallHandler(this)
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "available" -> result.success(SpeechRecognizer.isRecognitionAvailable(activity))
            "requestMicrophone" -> requestMicrophone(result)
            "listen" -> {
                listen(call.argument<Int>("id") ?: 0, call.argument<String>("language") ?: "tr-TR")
                result.success(null)
            }
            "stopListening" -> {
                recognizer?.stopListening() // delivers what was heard so far
                result.success(null)
            }
            "cancelListening" -> {
                dropRecognizer()
                result.success(null)
            }
            "speak" -> {
                speak(
                    call.argument<Int>("id") ?: 0,
                    call.argument<List<String>>("parts") ?: emptyList(),
                    call.argument<String>("language") ?: "tr-TR",
                )
                result.success(null)
            }
            "stopSpeaking" -> {
                pendingSpeech = null
                tts?.stop()
                result.success(null)
            }
            else -> result.notImplemented()
        }
    }

    // ------------------------------------------------------------ microphone

    private fun requestMicrophone(result: MethodChannel.Result) {
        if (activity.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            result.success(true)
            return
        }
        if (pendingPermission != null) {
            result.success(false)
            return
        }
        pendingPermission = result
        activity.requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_RECORD_AUDIO)
    }

    /** True when the answer was for this channel. */
    fun onRequestPermissionsResult(requestCode: Int, grantResults: IntArray): Boolean {
        if (requestCode != REQ_RECORD_AUDIO) return false
        val granted = grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED
        pendingPermission?.success(granted)
        pendingPermission = null
        return true
    }

    private fun listen(id: Int, language: String) {
        dropRecognizer()
        listenId = id
        if (!SpeechRecognizer.isRecognitionAvailable(activity)) {
            send("listenError", mapOf("id" to id, "reason" to "unavailable"))
            return
        }
        val created = SpeechRecognizer.createSpeechRecognizer(activity)
        recognizer = created
        created.setRecognitionListener(Listener(id))
        created.startListening(
            Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, language)
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, activity.packageName)
                putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, SILENCE_MS)
            },
        )
    }

    private fun dropRecognizer() {
        recognizer?.let {
            it.setRecognitionListener(null)
            it.cancel()
            it.destroy()
        }
        recognizer = null
    }

    private inner class Listener(private val id: Int) : RecognitionListener {
        private fun words(bundle: Bundle?): String =
            bundle?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull() ?: ""

        override fun onPartialResults(partialResults: Bundle?) {
            val text = words(partialResults)
            if (id == listenId && text.isNotEmpty()) send("partial", mapOf("id" to id, "text" to text))
        }

        override fun onResults(results: Bundle?) {
            if (id != listenId) return
            dropRecognizer()
            send("heard", mapOf("id" to id, "text" to words(results)))
        }

        override fun onError(error: Int) {
            if (id != listenId) return
            dropRecognizer()
            val reason = when (error) {
                SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "nothing"
                SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "denied"
                SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> "network"
                else -> "failed"
            }
            send("listenError", mapOf("id" to id, "reason" to reason))
        }

        override fun onReadyForSpeech(params: Bundle?) = Unit
        override fun onBeginningOfSpeech() = Unit
        override fun onRmsChanged(rmsdB: Float) = Unit
        override fun onBufferReceived(buffer: ByteArray?) = Unit
        override fun onEndOfSpeech() = Unit
        override fun onEvent(eventType: Int, params: Bundle?) = Unit
    }

    // --------------------------------------------------------------- speaking

    private fun speak(id: Int, parts: List<String>, language: String) {
        val start = { startSpeaking(id, parts, language) }
        if (ttsReady) {
            start()
            return
        }
        pendingSpeech = start
        if (tts != null) return // still starting
        tts = TextToSpeech(activity.applicationContext) { status ->
            activity.runOnUiThread {
                if (disposed) return@runOnUiThread
                ttsReady = status == TextToSpeech.SUCCESS
                val waiting = pendingSpeech
                pendingSpeech = null
                if (ttsReady) {
                    waiting?.invoke()
                } else {
                    tts?.shutdown()
                    tts = null
                    send("spoken", mapOf("id" to id, "ok" to false))
                }
            }
        }
    }

    private fun startSpeaking(id: Int, parts: List<String>, language: String) {
        val engine = tts ?: return
        engine.setLanguage(Locale.forLanguageTag(language))
        engine.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(utteranceId: String?) = Unit

            override fun onDone(utteranceId: String?) {
                if (utteranceId == "$id:last") finish(true)
            }

            @Deprecated("Deprecated in Java")
            override fun onError(utteranceId: String?) = finish(false)

            private fun finish(ok: Boolean) {
                activity.runOnUiThread { send("spoken", mapOf("id" to id, "ok" to ok)) }
            }
        })
        engine.stop()
        parts.forEachIndexed { index, part ->
            val name = if (index == parts.lastIndex) "$id:last" else "$id:$index"
            engine.speak(part, TextToSpeech.QUEUE_ADD, null, name)
        }
        if (parts.isEmpty()) send("spoken", mapOf("id" to id, "ok" to true))
    }

    private fun send(method: String, arguments: Map<String, Any>) {
        if (!disposed) channel.invokeMethod(method, arguments)
    }

    /** The app left the screen: stop hearing and speaking. */
    fun onHidden() {
        if (recognizer != null) {
            val id = listenId
            dropRecognizer()
            send("listenError", mapOf("id" to id, "reason" to "hidden"))
        }
    }

    fun dispose() {
        disposed = true
        channel.setMethodCallHandler(null)
        dropRecognizer()
        tts?.shutdown()
        tts = null
    }

    companion object {
        const val CHANNEL_NAME = "kumanda/voice"
        const val REQ_RECORD_AUDIO = 7304
        const val SILENCE_MS = 2500
    }
}
