package com.abyssrte.ue4viewer

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.provider.Settings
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
                for (i in 0 until clip.itemCount) {
                    uris.add(clip.getItemAt(i).uri)
                }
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
        webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            databaseEnabled = true
            mediaPlaybackRequiresUserGesture = false
            loadWithOverviewMode = true
            useWideViewPort = true
        }

        webView.webViewClient = WebViewClient()
        webView.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(
                webView: WebView,
                filePathCallback: ValueCallback<Array<Uri>>,
                fileChooserParams: FileChooserParams
            ): Boolean {
                fileChooserCallback?.onReceiveValue(null)
                fileChooserCallback = filePathCallback

                return try {
                    val intent = fileChooserParams.createIntent().apply {
                        putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
                    }
                    filePickerLauncher.launch(intent)
                    true
                } catch (e: Exception) {
                    fileChooserCallback = null
                    Log.e("UE4Viewer", "PAK picker launch failed", e)
                    false
                }
            }
        }
    }

    private fun hasAllFilesAccess(): Boolean {
        return Build.VERSION.SDK_INT < Build.VERSION_CODES.R || Environment.isExternalStorageManager()
    }

    private fun openAllFilesAccessSettings() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return

        val intent = Intent(
            Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
            Uri.parse("package:$packageName")
        )

        try {
            startActivity(intent)
        } catch (_: Exception) {
            startActivity(Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION))
        }
    }

    private fun startPythonServer() {
        bgExecutor.execute {
            try {
                val baseDir = if (hasAllFilesAccess()) {
                    File(Environment.getExternalStorageDirectory(), "UE4_Viewer")
                        .apply { mkdirs() }
                } else {
                    File(getExternalFilesDir(null), "UE4_Viewer")
                        .apply { mkdirs() }
                }

                val dataDir = baseDir.resolve("APP_DATA").apply { mkdirs() }

                val entry: PyObject = Python.getInstance().getModule("android_entry")
                val url: String = entry.callAttr(
                    "start",
                    baseDir.absolutePath,
                    dataDir.absolutePath,
                    applicationInfo.nativeLibraryDir
                ).toString()

                runOnUiThread { webView.loadUrl(url) }

                if (!hasAllFilesAccess()) {
                    runOnUiThread { openAllFilesAccessSettings() }
                }
            } catch (e: Throwable) {
                Log.e("UE4Viewer", "Python server start failed", e)
                val trace = Log.getStackTraceString(e)
                    .replace("&", "&amp;")
                    .replace("<", "&lt;")
                    .replace(">", "&gt;")
                    .replace("\n", "<br>")

                val html = "<html><body style='background:#090c12;color:#ff667d;font-family:system-ui;padding:24px'>" +
                    "<b>UE4 Viewer could not start</b><br><br>$trace</body></html>"

                runOnUiThread {
                    webView.loadDataWithBaseURL(null, html, "text/html", "utf-8", null)
                }
            }
        }
    }

    @Deprecated("Deprecated in Android")
    override fun onBackPressed() {
        if (webView.canGoBack()) {
            webView.goBack()
        } else {
            super.onBackPressed()
        }
    }

    override fun onDestroy() {
        bgExecutor.execute {
            try {
                Python.getInstance().getModule("android_entry").callAttr("stop")
            } catch (e: Exception) {
                Log.e("UE4Viewer", "Python server stop failed", e)
            }
        }
        super.onDestroy()
    }
}
