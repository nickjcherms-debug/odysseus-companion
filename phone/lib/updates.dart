import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:package_info_plus/package_info_plus.dart';
import 'package:url_launcher/url_launcher.dart';

/// Where new Morpheus builds are published (the repo's "Latest build" release).
const _latestRelease =
    'https://api.github.com/repos/nickjcherms-debug/odysseus-companion/releases/latest';

class UpdateInfo {
  UpdateInfo({required this.installed, required this.latest, required this.apkUrl});
  final int installed;
  final int latest;
  final String? apkUrl;
  bool get available => apkUrl != null && latest > installed;
}

/// The build number of this app, e.g. 42 for version 0.1.42.
Future<(String, int)> installedVersion() async {
  final info = await PackageInfo.fromPlatform();
  return (info.version, int.tryParse(info.buildNumber) ?? 0);
}

/// Asks GitHub which Morpheus build is newest. Throws on network problems.
Future<UpdateInfo> checkForUpdate() async {
  final (_, mine) = await installedVersion();
  final r = await http.get(Uri.parse(_latestRelease),
      headers: {'Accept': 'application/vnd.github+json'}).timeout(const Duration(seconds: 15));
  if (r.statusCode != 200) {
    throw Exception('GitHub answered ${r.statusCode}');
  }
  final data = jsonDecode(utf8.decode(r.bodyBytes)) as Map<String, dynamic>;
  final m = RegExp(r'Morpheus build (\d+)').firstMatch('${data['body'] ?? ''}');
  final latest = m == null ? 0 : int.parse(m.group(1)!);
  String? url;
  for (final a in (data['assets'] as List? ?? [])) {
    if (a['name'] == 'app-release.apk') url = '${a['browser_download_url']}';
  }
  return UpdateInfo(installed: mine, latest: latest, apkUrl: url);
}

/// Opens the APK download. Android then offers to install it as an update.
Future<bool> openUpdate(UpdateInfo u) async {
  if (u.apkUrl == null) return false;
  return launchUrl(Uri.parse(u.apkUrl!), mode: LaunchMode.externalApplication);
}
