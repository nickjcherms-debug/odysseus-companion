"""Adds Morpheus's Android settings to the files `flutter create` generates.

Run after `flutter create --platforms=android .` (the GitHub workflow does this):
microphone, camera and network permissions, the speech and text-to-speech
service queries, and the app name. Morpheus only uses encrypted (https/wss)
connections, so plain-http traffic stays switched off.
"""
import re
import sys
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
manifest = root / "android/app/src/main/AndroidManifest.xml"
text = manifest.read_text(encoding="utf-8")

perms = [
    "android.permission.INTERNET",
    "android.permission.RECORD_AUDIO",
    "android.permission.CAMERA",
    # Round device Wi-Fi set-up over Bluetooth
    "android.permission.BLUETOOTH_CONNECT",
]
block = "".join(f'    <uses-permission android:name="{p}"/>\n' for p in perms if p not in text)
if "BLUETOOTH_SCAN" not in text:  # finding the round device never needs your location on Android 12+
    block += ('    <uses-permission android:name="android.permission.BLUETOOTH_SCAN" android:usesPermissionFlags="neverForLocation"/>\n'
              '    <uses-permission android:name="android.permission.BLUETOOTH" android:maxSdkVersion="30"/>\n'
              '    <uses-permission android:name="android.permission.BLUETOOTH_ADMIN" android:maxSdkVersion="30"/>\n'
              '    <uses-permission android:name="android.permission.ACCESS_FINE_LOCATION" android:maxSdkVersion="30"/>\n')
text = re.sub(r"(<manifest[^>]*>\n)", lambda m: m.group(1) + block, text, count=1)

text = re.sub(r'android:label="[^"]*"', 'android:label="Morph"', text, count=1)

queries = (
    '        <intent><action android:name="android.speech.RecognitionService"/></intent>\n'
    '        <intent><action android:name="android.intent.action.TTS_SERVICE"/></intent>\n'
)
if "RecognitionService" not in text:
    if "<queries>" in text:
        text = text.replace("<queries>\n", "<queries>\n" + queries, 1)
    else:
        text = text.replace("</manifest>", "    <queries>\n" + queries + "    </queries>\n</manifest>", 1)
manifest.write_text(text, encoding="utf-8")

# mobile_scanner and flutter_secure_storage need Android 6+ (API 23).
for name in ("build.gradle.kts", "build.gradle"):
    gradle = root / "android/app" / name
    if gradle.exists():
        g = gradle.read_text(encoding="utf-8")
        g = re.sub(r"minSdk\s*=\s*flutter\.minSdkVersion", "minSdk = maxOf(flutter.minSdkVersion, 23)", g)
        g = re.sub(r"minSdkVersion\s+flutter\.minSdkVersion", "minSdkVersion Math.max(flutter.minSdkVersion, 23)", g)
        # The Bluetooth library for round-device Wi-Fi set-up builds against Android 17's SDK (API 37).
        g = re.sub(r"compileSdk\s*=\s*flutter\.compileSdkVersion", "compileSdk = maxOf(flutter.compileSdkVersion, 37)", g)
        g = re.sub(r"compileSdkVersion\s+flutter\.compileSdkVersion", "compileSdkVersion Math.max(flutter.compileSdkVersion, 37)", g)
        gradle.write_text(g, encoding="utf-8")
print("Patched", manifest)

# Google code scanner (Google Play services): Morpheus's main way to scan pairing
# codes. Play services shows its own scanning screen and returns the text, so
# it works even where the in-app camera scanner fails.
SCANNER_DEP = "com.google.android.gms:play-services-code-scanner:16.1.0"
for name, line in (("build.gradle.kts", f'    implementation("{SCANNER_DEP}")'),
                   ("build.gradle", f"    implementation '{SCANNER_DEP}'")):
    gradle = root / "android/app" / name
    if gradle.exists():
        g = gradle.read_text(encoding="utf-8")
        if SCANNER_DEP not in g:
            g = g.rstrip() + "\n\ndependencies {\n" + line + "\n}\n"
            gradle.write_text(g, encoding="utf-8")

activities = list((root / "android/app/src/main").rglob("MainActivity.kt"))
if not activities:
    sys.exit("MainActivity.kt not found; run flutter create first")
activity = activities[0]
package = re.search(r"^package\s+([\w.]+)", activity.read_text(encoding="utf-8"), re.M).group(1)
activity.write_text(f'''package {package}

import com.google.mlkit.common.MlKitException
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import android.content.Intent
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {{
    // "Ask Morpheus" from Android's share menu or the text-selection menu: the app takes the text once.
    override fun onNewIntent(intent: Intent) {{
        super.onNewIntent(intent)
        setIntent(intent)
    }}

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {{
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "odie/share")
            .setMethodCallHandler {{ call, result ->
                if (call.method != "takeShared") {{
                    result.notImplemented()
                    return@setMethodCallHandler
                }}
                val i = intent
                val text = when (i?.action) {{
                    Intent.ACTION_SEND -> i.getStringExtra(Intent.EXTRA_TEXT)
                    Intent.ACTION_PROCESS_TEXT -> i.getCharSequenceExtra(Intent.EXTRA_PROCESS_TEXT)?.toString()
                    else -> null
                }}
                setIntent(Intent(Intent.ACTION_MAIN))  // hand it over only once
                result.success(text)
            }}
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "odie/code_scanner")
            .setMethodCallHandler {{ call, result ->
                if (call.method != "scan") {{
                    result.notImplemented()
                    return@setMethodCallHandler
                }}
                val options = GmsBarcodeScannerOptions.Builder()
                    .setBarcodeFormats(Barcode.FORMAT_QR_CODE)
                    .build()
                GmsBarcodeScanning.getClient(this, options).startScan()
                    .addOnSuccessListener {{ code -> result.success(code.rawValue) }}
                    .addOnCanceledListener {{ result.success(null) }}
                    .addOnFailureListener {{ e ->
                        val code = (e as? MlKitException)?.errorCode
                        result.error("scan_failed", e.message ?: e.javaClass.simpleName, code)
                    }}
            }}
    }}
}}
''', encoding="utf-8")
print("Wrote Google code scanner bridge to", activity)

# Release builds shrink the app with R8. In "full mode" (newer Android build
# tools) R8 strips classes Google's ML Kit and code scanner create by
# reflection, and scanning then fails with
# "Attempt to invoke virtual method 'java.lang.Class java.lang.Object.getClass()' on a null object".
# Keep those classes, and use R8's compatible mode as well.
rules = root / "android/app/proguard-rules.pro"
KEEP = """
# Odie: keep Google ML Kit / Play services scanner classes (see tool/patch_android.py)
-keep class com.google.mlkit.** { *; }
-keep class com.google.android.gms.internal.mlkit_** { *; }
-keep class com.google.android.gms.common.** { *; }
-keep class com.google.android.gms.tasks.** { *; }
-keep class com.google.android.gms.vision.** { *; }
-keep class com.google.android.libraries.barhopper.** { *; }
-keep class com.google.photos.vision.barhopper.** { *; }
-keep class * extends com.google.mlkit.common.sdkinternal.LazyInstanceMap { *; }
-keep class com.google.firebase.components.** { *; }
-dontwarn com.google.mlkit.**
-dontwarn com.google.android.gms.**
"""
existing = rules.read_text(encoding="utf-8") if rules.exists() else ""
if "Odie: keep Google ML Kit" not in existing:
    rules.write_text(existing + KEEP, encoding="utf-8")

props = root / "android/gradle.properties"
p = props.read_text(encoding="utf-8") if props.exists() else ""
if "android.enableR8.fullMode" not in p:
    props.write_text(p.rstrip() + "\nandroid.enableR8.fullMode=false\n", encoding="utf-8")

# Make sure the release build reads proguard-rules.pro.
for name, block in (("build.gradle.kts", '''
android {
    buildTypes {
        getByName("release") {
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }
}
'''), ("build.gradle", '''
android {
    buildTypes {
        release {
            proguardFiles getDefaultProguardFile('proguard-android-optimize.txt'), 'proguard-rules.pro'
        }
    }
}
''')):
    gradle = root / "android/app" / name
    if gradle.exists():
        g = gradle.read_text(encoding="utf-8")
        if "proguard-rules.pro" not in g:
            gradle.write_text(g.rstrip() + "\n" + block, encoding="utf-8")
print("Kept ML Kit classes in release builds")

# Permanent release signing, so each new APK installs as an update over the
# last one. The workflow writes android/key.properties and the key file only
# when the ANDROID_KEYSTORE_* repository secrets exist; without them the
# build falls back to the temporary debug key.
SIGNING_KTS = '''
val odieKeyProps: Map<String, String> = rootProject.file("key.properties").let { f ->
    if (!f.exists()) emptyMap() else f.readLines()
        .mapNotNull { line -> line.split("=", limit = 2).takeIf { it.size == 2 }?.let { it[0].trim() to it[1].trim() } }
        .toMap()
}

android {
    signingConfigs {
        create("odieRelease") {
            val keyFile = odieKeyProps["storeFile"]
            if (keyFile != null) {
                storeFile = file(keyFile)
                storePassword = odieKeyProps["storePassword"]
                keyAlias = odieKeyProps["keyAlias"]
                keyPassword = odieKeyProps["keyPassword"]
            }
        }
    }
    buildTypes {
        getByName("release") {
            signingConfig = if (odieKeyProps["storeFile"] != null)
                signingConfigs.getByName("odieRelease") else signingConfigs.getByName("debug")
        }
    }
}
'''
SIGNING_GROOVY = '''
def odieKeyProps = new Properties()
def odieKeyFile = rootProject.file("key.properties")
if (odieKeyFile.exists()) { odieKeyFile.withInputStream { odieKeyProps.load(it) } }

android {
    signingConfigs {
        odieRelease {
            if (odieKeyProps.getProperty("storeFile") != null) {
                storeFile file(odieKeyProps.getProperty("storeFile"))
                storePassword odieKeyProps.getProperty("storePassword")
                keyAlias odieKeyProps.getProperty("keyAlias")
                keyPassword odieKeyProps.getProperty("keyPassword")
            }
        }
    }
    buildTypes {
        release {
            signingConfig odieKeyProps.getProperty("storeFile") != null ? signingConfigs.odieRelease : signingConfigs.debug
        }
    }
}
'''
for name, block in (("build.gradle.kts", SIGNING_KTS), ("build.gradle", SIGNING_GROOVY)):
    gradle = root / "android/app" / name
    if gradle.exists():
        g = gradle.read_text(encoding="utf-8")
        if "odieRelease" not in g:
            gradle.write_text(g.rstrip() + "\n" + block, encoding="utf-8")

# Morpheus checks GitHub for updates and opens the download link in the browser.
if "android.intent.action.VIEW" not in manifest.read_text(encoding="utf-8") or 'android:scheme="https"' not in manifest.read_text(encoding="utf-8"):
    m = manifest.read_text(encoding="utf-8")
    m = m.replace("<queries>\n", '<queries>\n        <intent><action android:name="android.intent.action.VIEW"/><data android:scheme="https"/></intent>\n', 1)
    manifest.write_text(m, encoding="utf-8")
print("Release signing hooked up")

# "Ask Morpheus": receive text from Android's share menu and the text-selection menu.
SHARE = """        <intent-filter android:label="Ask Morpheus">
            <action android:name="android.intent.action.SEND" />
            <category android:name="android.intent.category.DEFAULT" />
            <data android:mimeType="text/plain" />
        </intent-filter>
        <intent-filter android:label="Ask Morpheus">
            <action android:name="android.intent.action.PROCESS_TEXT" />
            <category android:name="android.intent.category.DEFAULT" />
            <data android:mimeType="text/plain" />
        </intent-filter>
"""
m = manifest.read_text(encoding="utf-8")
if 'android:label="Ask Morpheus"' not in m:
    start = m.index('android:name=".MainActivity"')
    end = m.index("</activity>", start)
    manifest.write_text(m[:end] + SHARE + "        " + m[end:], encoding="utf-8")
    print("Added Ask Morpheus share targets to", manifest)

# Morpheus's app icon (drawn by tool/make_icons.py) in place of Flutter's: the full icon for
# older Android, and Morpheus on the dark ground as an adaptive icon for Android 8 and later.
from PIL import Image  # noqa: E402

icon_dir = Path(__file__).resolve().parent.parent / "assets" / "icon"
res = root / "android/app/src/main/res"
full = Image.open(icon_dir / "odie_icon.png")
fore = Image.open(icon_dir / "odie_foreground.png")
for density, px in (("mdpi", 48), ("hdpi", 72), ("xhdpi", 96), ("xxhdpi", 144), ("xxxhdpi", 192)):
    d = res / f"mipmap-{density}"
    d.mkdir(parents=True, exist_ok=True)
    full.resize((px, px), Image.LANCZOS).save(d / "ic_launcher.png")
    fore.resize((px * 9 // 4, px * 9 // 4), Image.LANCZOS).save(d / "ic_launcher_foreground.png")  # 108 dp of 48
adaptive = res / "mipmap-anydpi-v26"
adaptive.mkdir(parents=True, exist_ok=True)
(adaptive / "ic_launcher.xml").write_text(
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
    '    <background android:drawable="@color/odie_icon_ground"/>\n'
    '    <foreground android:drawable="@mipmap/ic_launcher_foreground"/>\n'
    '</adaptive-icon>\n', encoding="utf-8")
(res / "values").mkdir(parents=True, exist_ok=True)
(res / "values/odie_icon.xml").write_text(
    '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n    <color name="odie_icon_ground">#0C0A10</color>\n</resources>\n',
    encoding="utf-8")
print("Added Morpheus's app icon to", res)
