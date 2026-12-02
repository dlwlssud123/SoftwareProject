package com.valueflow.valueflow

import android.content.ActivityNotFoundException
import android.content.Intent
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "valueflow/text-sharing")
            .setMethodCallHandler { call, result ->
                if (call.method != "shareText") {
                    result.notImplemented()
                    return@setMethodCallHandler
                }
                val arguments = call.arguments as? Map<*, *>
                val text = arguments?.get("text") as? String
                val subject = arguments?.get("subject") as? String
                if (text.isNullOrBlank() || text.length > 50000 ||
                    subject.isNullOrBlank() || subject.length > 300) {
                    result.error("SHARE_INVALID", "Invalid share content", null)
                    return@setMethodCallHandler
                }
                val intent = Intent(Intent.ACTION_SEND).apply {
                    type = "text/plain"
                    putExtra(Intent.EXTRA_TEXT, text)
                    putExtra(Intent.EXTRA_SUBJECT, subject)
                }
                try {
                    startActivity(Intent.createChooser(intent, "공유할 앱 선택"))
                    // Opening the chooser does not prove delivery or selection of a recipient.
                    result.success(null)
                } catch (_: ActivityNotFoundException) {
                    result.error("SHARE_UNAVAILABLE", "No sharing activity", null)
                } catch (_: SecurityException) {
                    result.error("SHARE_UNAVAILABLE", "Sharing activity unavailable", null)
                }
            }
    }
}
