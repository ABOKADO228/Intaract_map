package com.tosha.android_app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.SystemBarStyle
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.tosha.android_app.nativeapp.NativeApp
import com.tosha.android_app.nativeapp.NativeViewModel
import org.maplibre.android.MapLibre
import org.maplibre.android.offline.OfflineManager

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.light(android.graphics.Color.TRANSPARENT, android.graphics.Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.light(android.graphics.Color.TRANSPARENT, android.graphics.Color.TRANSPARENT),
        )
        MapLibre.getInstance(this)
        val vm = ViewModelProvider(this)[NativeViewModel::class.java]
        OfflineManager.getInstance(this).setMaximumAmbientCacheSize(200L * 1024 * 1024, object : OfflineManager.FileSourceCallback {
            override fun onSuccess() { vm.start() }
            override fun onError(message: String) { vm.start(); vm.notice("Не удалось настроить кэш карты: $message") }
        })
        setContent {
            val state by vm.state.collectAsStateWithLifecycle()
            if (state.ready) NativeApp(vm)
            else MaterialTheme {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.systemBarsPadding().padding(28.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
                        Text(getString(R.string.app_name), style = MaterialTheme.typography.headlineSmall)
                        Spacer(Modifier.height(20.dp))
                        Text(state.message.ifBlank { "Подготовка локальных данных…" })
                        Spacer(Modifier.height(20.dp))
                        if (state.busy) CircularProgressIndicator()
                        else Button(onClick = { vm.start(retry = true) }) { Text("Повторить перенос") }
                    }
                }
            }
        }
    }
}
