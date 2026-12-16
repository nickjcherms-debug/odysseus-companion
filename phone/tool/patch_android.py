"""Adds Odie's Android settings to the files `flutter create` generates.

Run after `flutter create --platforms=android .` (the GitHub workflow does this):
microphone, camera and network permissions, plain-http for Tailscale/home
addresses, the speech and text-to-speech service queries, and the app name.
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
]
block = "".join(f'    <uses-permission android:name="{p}"/>\n' for p in perms if p not in text)
text = re.sub(r"(<manifest[^>]*>\n)", lambda m: m.group(1) + block, text, count=1)

text = re.sub(r'android:label="[^"]*"', 'android:label="Odie"', text, count=1)
if "usesCleartextTraffic" not in text:
    text = text.replace("<application", '<application\n        android:usesCleartextTraffic="true"', 1)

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
        gradle.write_text(g, encoding="utf-8")
print("Patched", manifest)
