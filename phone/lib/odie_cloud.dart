import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';

import 'package:cryptography/cryptography.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;
import 'package:url_launcher/url_launcher.dart';

import 'app_state.dart' show ChatMessage;

/// The Morpheus Worker on Cloudflare, used until someone enters another address.
const defaultWorker = 'https://odie-relay.nickjcherms.workers.dev';

class OdieCloudException implements Exception {
  OdieCloudException(this.message, {this.status});
  final String message;
  final int? status;
  @override
  String toString() => message;
}

/// Your Morpheus account on the Cloudflare Worker: Google sign-in, the brain, settings,
/// tools, usage and linked devices. Works without the PC.
class OdieCloud {
  OdieCloud({http.Client? client}) : _http = client ?? http.Client();

  static const voices = ['luna', 'asteria', 'athena', 'hera', 'stella', 'orion', 'arcas', 'perseus', 'angus', 'orpheus', 'helios', 'zeus'];
  final _secure = const FlutterSecureStorage();
  final http.Client _http;
  String url = '';
  String _token = '';
  String email = '';
  bool signingIn = false;

  bool get signedIn => _token.isNotEmpty;

  Future<void> load() async {
    url = await _secure.read(key: 'odie_url') ?? defaultWorker;
    _token = await _secure.read(key: 'odie_token') ?? '';
    email = await _secure.read(key: 'odie_email') ?? '';
  }

  Future<void> setUrl(String value) async {
    url = value.trim().replaceAll(RegExp(r'/+$'), '');
    await _secure.write(key: 'odie_url', value: url);
  }

  Future<void> signOut() async {
    _token = '';
    email = '';
    await _secure.delete(key: 'odie_token');
    await _secure.delete(key: 'odie_email');
  }

  /// Opens Google sign-in in the browser and waits for it to finish there.
  /// Only this app holds the secret that collects the result.
  Future<void> signIn() async {
    if (!url.startsWith('https://')) throw OdieCloudException('Enter your Morpheus Worker address (https://…) first.');
    final rnd = Random.secure();
    final verifier = base64Url.encode(List.generate(48, (_) => rnd.nextInt(256))).replaceAll('=', '');
    final challenge = _hex((await Sha256().hash(utf8.encode(verifier))).bytes);
    final start = Uri.parse('$url/auth/google/start').replace(queryParameters: {'challenge': challenge, 'name': 'Phone'});
    if (!await launchUrl(start, mode: LaunchMode.externalApplication)) {
      throw OdieCloudException("Couldn't open the browser.");
    }
    signingIn = true;
    // Kept so the sign-in still finishes if Android closes the app while the browser is open.
    await _secure.write(key: 'odie_pending', value: '$verifier|${DateTime.now().millisecondsSinceEpoch}');
    try {
      for (var i = 0; i < 200; i++) {
        await Future.delayed(const Duration(seconds: 3));
        if (await _collect(verifier)) return;
      }
      throw OdieCloudException('Sign-in timed out. Try again.');
    } finally {
      signingIn = false;
    }
  }

  /// Finishes a sign-in that was started before the app was closed or paused.
  Future<bool> resumeSignIn() async {
    final saved = (await _secure.read(key: 'odie_pending'))?.split('|');
    if (saved == null || saved.length != 2 || signedIn) return signedIn;
    if (DateTime.now().millisecondsSinceEpoch - (int.tryParse(saved[1]) ?? 0) > 600000) {
      await _secure.delete(key: 'odie_pending');  // the Worker keeps a finished sign-in for 10 minutes
      return false;
    }
    return _collect(saved[0]);
  }

  Future<bool> _collect(String verifier) async {
    final dynamic r;
    try {
      r = await _send('POST', '/auth/token', body: {'verifier': verifier}, auth: false);
    } on OdieCloudException {
      return false;  // a dropped connection while switching apps isn't the end of the sign-in
    }
    if (r is! Map || r['token'] == null) return false;
    _token = '${r['token']}';
    email = '${r['email'] ?? ''}';
    await _secure.write(key: 'odie_token', value: _token);
    await _secure.write(key: 'odie_email', value: email);
    await _secure.delete(key: 'odie_pending');
    return true;
  }

  static String _hex(List<int> b) => b.map((x) => x.toRadixString(16).padLeft(2, '0')).join();

  Future<dynamic> _send(String method, String path, {Object? body, bool auth = true}) async {
    final req = http.Request(method, Uri.parse('$url$path'))
      ..headers['Content-Type'] = 'application/json'
      ..headers['Accept'] = 'application/json';
    if (auth) req.headers['Authorization'] = 'Bearer $_token';
    if (body != null) req.body = jsonEncode(body);
    final http.Response r;
    try {
      r = await http.Response.fromStream(await _http.send(req).timeout(const Duration(seconds: 40)));
    } on TimeoutException {
      throw OdieCloudException('Morpheus took too long to answer.');
    } catch (_) {
      throw OdieCloudException("Can't reach Morpheus. Check your connection.");
    }
    dynamic data;
    try {
      data = jsonDecode(utf8.decode(r.bodyBytes));
    } catch (_) {}
    if (r.statusCode == 401 && auth) {
      // Sign out only when the Worker really doesn't know this phone: one stray 401 isn't enough.
      final check = path == '/api/me'
          ? r
          : await _http.get(Uri.parse('$url/api/me'), headers: {'Authorization': 'Bearer $_token'})
              .timeout(const Duration(seconds: 15))
              .catchError((_) => http.Response('', 0));
      if (check.statusCode == 401) {
        await signOut();
        throw OdieCloudException('Morpheus signed this phone out. Sign in again.', status: 401);
      }
      throw OdieCloudException("Morpheus couldn't do that just now. Try again.");
    }
    if (r.statusCode >= 400) {
      throw OdieCloudException(data is Map && data['error'] != null ? '${data['error']}' : 'Morpheus answered with error ${r.statusCode}.',
          status: r.statusCode);
    }
    return data;
  }

  Future<Map<String, dynamic>> me() async => Map<String, dynamic>.from(await _send('GET', '/api/me'));
  /// [history] is the open conversation so far, so a new chat starts fresh and an old one picks up where it left off.
  Future<Map<String, dynamic>> ask(String text, {List<ChatMessage> history = const []}) async {
    final recent = history.length > 12 ? history.sublist(history.length - 12) : history;
    return Map<String, dynamic>.from(await _send('POST', '/odie/ask', body: {
      'text': text,
      'history': [for (final m in recent) {'role': m.fromUser ? 'user' : 'assistant', 'content': m.text.length > 4000 ? m.text.substring(0, 4000) : m.text}],
    }));
  }
  /// A spoken question (16 kHz, 16-bit) from the round device. The answer's sound comes piece by piece while it's being
  /// written; [onShow] gets its words and face. Frames: see speak.js.
  Stream<Int16List> talk(Int16List pcm, void Function(Map<String, dynamic>) onShow) async* {
    final req = http.Request('POST', Uri.parse('$url/odie/talk'))
      ..headers['Authorization'] = 'Bearer $_token'
      ..headers['Content-Type'] = 'application/octet-stream'
      ..headers['X-Odie-Stream'] = '1'
      ..bodyBytes = pcm.buffer.asUint8List(pcm.offsetInBytes, pcm.lengthInBytes);
    final r = await _http.send(req).timeout(const Duration(seconds: 40));
    if (r.statusCode != 200) throw OdieCloudException('Morpheus answered with error ${r.statusCode}.', status: r.statusCode);
    var rest = Uint8List(0);
    await for (final bytes in r.stream.timeout(const Duration(seconds: 60))) {
      rest = Uint8List.fromList([...rest, ...bytes]);
      while (rest.length >= 5) {
        final n = ByteData.sublistView(rest).getUint32(1, Endian.little);
        if (rest.length < 5 + n) break;
        final body = rest.sublist(5, 5 + n);
        if (rest[0] == 0x4a) onShow(Map<String, dynamic>.from(jsonDecode(utf8.decode(body)) as Map));
        if (rest[0] == 0x41 && n >= 2) yield Int16List.sublistView(body, 0, n & ~1);
        rest = rest.sublist(5 + n);
      }
    }
  }

  Future<Map<String, dynamic>> settings() async => Map<String, dynamic>.from(await _send('GET', '/api/settings'));
  Future<Map<String, dynamic>> saveSettings(Map<String, dynamic> s) async => Map<String, dynamic>.from(await _send('PUT', '/api/settings', body: s));
  Future<List<dynamic>> tools() async => List<dynamic>.from(await _send('GET', '/api/tools'));
  Future<void> saveTool(Map<String, dynamic> t) => _send('PUT', '/api/tools', body: t);
  Future<void> deleteTool(String id) => _send('DELETE', '/api/tools/${Uri.encodeComponent(id)}');
  /// What the PC's graphics card is making, or null: {kind, step, progress}.
  Future<Map<String, dynamic>?> makingNow() async {
    final m = (await _send('GET', '/api/pictures/now'))['now'];
    return m is Map ? Map<String, dynamic>.from(m) : null;
  }
  /// The round device's build and when it last changed: {build, at, from}, or {} before it has checked in.
  /// The round device's clock face (morpheus, digital, analog) or always-on clock (charging, always, never).
  Future<void> deviceCmd(Map<String, String> choice) => _send('POST', '/api/device-cmd', body: choice);
  Future<Map<String, dynamic>> deviceUpdate() async => Map<String, dynamic>.from(await _send('GET', '/api/device-update'));

  // The Table life counter: the round device keeps the game; these read it and send it changes.
  Future<Map<String, dynamic>> table() async => Map<String, dynamic>.from(await _send('GET', '/api/table'));
  Future<void> tableDo(Map<String, dynamic> action) => _send('POST', '/api/table/do', body: action);
  Future<List<Map<String, dynamic>>> playgroup() async =>
      [for (final p in (await _send('GET', '/api/playgroup') as List? ?? [])) Map<String, dynamic>.from(p as Map)];
  Future<void> setPlaygroup(List<Map<String, dynamic>> list) => _send('PUT', '/api/playgroup', body: list);
  Future<List<Map<String, dynamic>>> games() async =>
      [for (final g in (await _send('GET', '/api/table/games') as List? ?? [])) Map<String, dynamic>.from(g as Map)];
  Future<List<dynamic>> approvals() async => List<dynamic>.from(await _send('GET', '/api/approvals'));
  Future<String> decide(String id, bool approve) async =>
      '${(await _send('POST', '/api/approvals/${Uri.encodeComponent(id)}', body: {'approve': approve}))['message'] ?? ''}';
  Future<List<dynamic>> widgets() async => List<dynamic>.from(await _send('GET', '/api/widgets'));
  Future<Map<String, dynamic>> widgetAct(String id, int block, String op) async =>
      Map<String, dynamic>.from(await _send('POST', '/api/widgets/${Uri.encodeComponent(id)}', body: {'block': block, 'op': op}));
  Future<void> removeWidget(String id) => _send('DELETE', '/api/widgets/${Uri.encodeComponent(id)}');
  Future<Map<String, dynamic>> usage() async => Map<String, dynamic>.from(await _send('GET', '/api/usage'));
  Future<List<dynamic>> devices() async => List<dynamic>.from(await _send('GET', '/api/devices'));
  Future<void> removeDevice(String id) => _send('DELETE', '/api/devices/${Uri.encodeComponent(id)}');
  Future<Map<String, dynamic>> memory() async => Map<String, dynamic>.from(await _send('GET', '/api/memory'));
  Future<void> forget(String id) => _send('DELETE', '/api/memory/${Uri.encodeComponent(id)}');
  Future<Map<String, dynamic>> syncMemory() async => Map<String, dynamic>.from(await _send('POST', '/api/memory/sync'));
  Future<void> linkDevice(String code) => _send('POST', '/link/approve', body: {'code': code, 'name': 'Morpheus round screen'});
}
