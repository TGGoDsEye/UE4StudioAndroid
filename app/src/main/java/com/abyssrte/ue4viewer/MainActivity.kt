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

/**
 * MainActivity - Chaquopy ko start karta he, android_entry.py ke through local
 * server chalata he (background thread pe, taaki PAK index sync ke waqt UI
 * freeze na ho), phir WebView me ue4app ka ui/ kholta he.
 *
 * File chooser (`onShowFileChooser`) zaroori he kyunki ui/js/screens/import.js
 * me ek <input type="file"> he jo PAK import ke liye device ka file picker
 * kholta he - WebView me ye by-default kaam NAHI karta, is override ke bina
 * "PAK files chuno" button kuch nahi karega.
 *
 * Storage: PAK folder ab Downloads me he (app-private folder me nahi), isliye
 * "All files access" (MANAGE_EXTERNAL_STORAGE) permission chahiye - API 30+
 * pe ye Settings screen se manually grant karni padti he (Play Store policy
 * isi wajah se restrict karti he, par sideload app ke liye koi dikkat nahi).
 */
class MainActivity : ComponentActivity() {

    private lateinit var webView: WebView
    private val bgExecutor = Executors.newSingleThreadExecutor()

    private var fileChooserCallback: ValueCallback<Array<Uri>>? = null
    private lateinit var filePickerLauncher: ActivityResultLauncher<Intent>
    private lateinit var allFilesLauncher: ActivityResultLauncher<Intent>
    private lateinit var legacyPermLauncher: ActivityResultLauncher<Array<String>>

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

        // API 30+: "All files access" settings screen se wapas aane par bhi continue karna he
        allFilesLauncher = registerForActivityResult(
            ActivityResultContracts.StartActivityForResult()
        ) { startPythonServer() }

        // API 24-29: normal runtime permission popup
        legacyPermLauncher = registerForActivityResult(
            ActivityResultContracts.RequestMultiplePermissions()
        ) { startPythonServer() }

        webView = WebView(this)
        setContentView(webView)
        setupWebView()

        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(this))
        }

        ensureStoragePermissionThenStart()
    }

    private fun ensureStoragePermissionThenStart() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            if (Environment.isExternalStorageManager()) {
                startPythonServer()
            } else {
                val intent = Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                    Uri.parse("package:$packageName"))
                allFilesLauncher.launch(intent)
            }
        } else {
            legacyPermLauncher.launch(
                arrayOf(
                    android.Manifest.permission.READ_EXTERNAL_STORAGE,
                    android.Manifest.permission.WRITE_EXTERNAL_STORAGE
                )
            )
        }
    }

    private fun setupWebView() {
        webView.settings.javaScriptEnabled = true
        webView.settings.domStorageEnabled = true
        webView.settings.allowFileAccess = false   // sab kuch HTTP API se jata he, file:// ki zarurat nahi

        // WebView ka apna built-in pinch-zoom three.js ke OrbitControls touch
        // handling se takrata he (dono hi canvas ke touch events sunna chahte
        // hain) - isi wajah se model "ek jagah atka hua" lagta he. Disable
        // karne se touch events seedhe canvas/OrbitControls ko milte hain.
        webView.settings.setSupportZoom(false)
        webView.settings.builtInZoomControls = false
        webView.settings.displayZoomControls = false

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
                // Sab kuch user ko dikhne wala (PAK input, OUTPUT export,
                // UNPACKED) ek hi jagah: Downloads/UE4_Viewer/ - PAK isi ke
                // andar "PAK" subfolder me (AppPaths ka default base/PAK).
                // INDEX/CACHE/settings poori tarah app-private internal
                // storage me (data_dir) - inhe user ko dekhne/chhedne ki
                // zarurat nahi.
                val downloads = Environment.getExternalStoragePublicDirectory(
                    Environment.DIRECTORY_DOWNLOADS
                )
                val base = File(downloads, "UE4_Viewer").apply { mkdirs() }
                val dataDir = filesDir  // app-private internal storage

                val py = Python.getInstance()
                val entry: PyObject = py.getModule("android_entry")
                val url: String = entry.callAttr(
                    "start",
                    base.absolutePath,
                    dataDir.absolutePath,
                    applicationInfo.nativeLibraryDir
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
