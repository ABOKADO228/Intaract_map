package com.tosha.android_app.nativeapp

import android.view.View
import android.view.ViewGroup
import android.webkit.WebView
import androidx.lifecycle.ViewModelProvider
import androidx.test.core.app.ActivityScenario
import com.tosha.android_app.MainActivity
import org.junit.Assert.*
import org.junit.Test
import android.graphics.Bitmap
import java.io.File
import androidx.test.platform.app.InstrumentationRegistry

class NativeLaunchTest {
    @Test fun realActivityStartsAndRecreatesWithComposeAndNoVisibleWebView() {
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            val deadline = System.currentTimeMillis() + 30000
            var ready = false
            while (!ready && System.currentTimeMillis() < deadline) {
                scenario.onActivity { ready = ViewModelProvider(it)[NativeViewModel::class.java].state.value.ready }
                if (!ready) Thread.sleep(100)
            }
            assertTrue("Native activity did not initialize", ready)
            scenario.recreate()
            scenario.onActivity { activity ->
                fun containsWeb(view: View): Boolean = view is WebView || view is ViewGroup && (0 until view.childCount).any { containsWeb(view.getChildAt(it)) }
                assertFalse("Application UI still contains WebView", containsWeb(activity.window.decorView))
                assertTrue(ViewModelProvider(activity)[NativeViewModel::class.java].state.value.ready)
            }
            val output = InstrumentationRegistry.getArguments().getString("additionalTestOutputDir")
            if (output != null) InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot()?.let { image ->
                File(output).mkdirs()
                File(output, "native-launch-proof.png").outputStream().use { image.compress(Bitmap.CompressFormat.PNG, 100, it) }
                image.recycle()
            }
        }
    }
}
