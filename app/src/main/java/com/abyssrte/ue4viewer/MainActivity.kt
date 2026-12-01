package com.abyssrte.ue4viewer

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.util.Log
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.ComponentActivity
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File
import java.util.concurrent.Executors

/**
 * MainActivity - Chaquopy ko start karta he, android_entry.py ke through local
 * server chalata he (background thread pe, taaki PAK index sync ke waqt UI
 * freeze na ho), phir WebView me ue4app ka ui/ kholta he.
 *
 * File chooser (`onShowFileChooser`) zaroori he kyunki ui/js/screens/import.js
 * me ek <input type="file"> he jo PAK import ke liye device ka file picker
 * kholta he - WebView me ye by-default kaam NAHI karta, is override ke bina
 * "PAK files chuno" button kuch nahi karega.
 */
class MainActivity : ComponentActivity() {

    private lateinit var webView: WebView
    private val bgExecutor = Executors.newSingleThreadExecutor()

    private var fileChooserCallback: ValueCallback<Array<Uri>>? = null
    private lateinit var filePickerLauncher: ActivityResultLauncher<Intent>

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        filePickerLauncher = registerForActivityResult(
            ActivityResultContracts.StartActivityForResult()
        ) { result ->
            val cb = fileChooserCallback
            fileChooserCallback = null
            if (cb == null) return@registerForActivityResult
            val data = result.data
            if (result.resultCode != RESULT_OK || data == null) {
                cb.onReceiveValue(null)
                return@registerForActivityResult
            }
            val uris = mutableListOf<Uri>()
            data.clipData?.let { clip ->
                for (i in 0 until clip.itemCount) uris.add(clip.getItemAt(i).uri)
            } ?: data.data?.let { uris.add(it) }
            cb.onReceiveValue(if (uris.isEmpty()) null else uris.toTypedArray())
        }

        webView = WebView(this)
        setContentView(webView)
        setupWebView()

        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(this))
        }

        startPythonServer()
    }

    private fun setupWebView() {
        webView.settings.javaScriptEnabled = true
        webView.settings.domStorageEnabled = true
        webView.settings.allowFileAccess = false   // sab kuch HTTP API se jata he, file:// ki zarurat nahi
        webView.webViewClient = WebViewClient()
        webView.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(
                webView: WebView,
                filePathCallback: ValueCallback<Array<Uri>>,
                fileChooserParams: FileChooserParams
            ): Boolean {
                fileChooserCallback?.onReceiveValue(null)
                fileChooserCallback = filePathCallback
                val intent = fileChooserParams.createIntent()
                return try {
                    filePickerLauncher.launch(intent)
                    true
                } catch (e: Exception) {
                    fileChooserCallback = null
                    false
                }
            }
        }
    }

    private fun startPythonServer() {
        bgExecutor.execute {
            try {
                val extDir = getExternalFilesDir(null)
                    ?: throw IllegalStateException("getExternalFilesDir(null) null aaya - external storage abhi mounted/ready nahi he")
                val baseDir = File(extDir, "UE4_Viewer").apply { mkdirs() }
                val dataDir = filesDir  // app-private internal storage
                val nativeLibDir = applicationInfo.nativeLibraryDir

                val py = Python.getInstance()
                val entry: PyObject = py.getModule("android_entry")
                val url: String = entry.callAttr(
                    "start", baseDir.absolutePath, dataDir.absolutePath, nativeLibDir
                ).toString()

                runOnUiThread { webView.loadUrl(url) }
            } catch (e: Throwable) {
                Log.e("UE4Viewer", "Python server start fail hua", e)
                val trace = Log.getStackTraceString(e)
                val safe = trace
                    .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                    .replace("\n", "<br>")
                val html = "<html><body style='background:#111;color:#f55;" +
                    "font-family:monospace;font-size:12px;padding:12px;" +
                    "word-wrap:break-word'><b>Python server start fail hua:</b><br><br>$safe</body></html>"
                runOnUiThread {
                    webView.loadDataWithBaseURL(null, html, "text/html", "utf-8", null)
                }
            }
        }
    }

    override fun onDestroy() {
        bgExecutor.execute {
            try {
                Python.getInstance().getModule("android_entry").callAttr("stop")
            } catch (e: Exception) {
                Log.e("UE4Viewer", "Python server stop fail hua", e)
            }
        }
        super.onDestroy()
    }
}
