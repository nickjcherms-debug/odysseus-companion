import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

/// What a pairing QR code holds.
///  v1 (Odysseus's own code, home network or Tailscale): {"v":1,"host","port","token"}
///  v2 (your Odie relay): {"v":2,"relay","room","dev","rt","k","token"}
class Pairing {
  Pairing({required this.host, required this.port, required this.token, this.https = false})
      : relay = null,
        room = null,
        dev = null,
        relayToken = null,
        key = null;

  Pairing.relay(
      {required String this.relay,
      required String this.room,
      required String this.dev,
      required String this.relayToken,
      required String this.key,
      required this.token})
      : host = 'odysseus.relay',
        port = 80,
        https = false;

  final String host;
  final int port;
  final String token;
  final bool https;
  final String? relay;
  final String? room;
  final String? dev;
  final String? relayToken;
  final String? key;

  bool get isRelay => relay != null;

  /// For relay pairings only the path matters; the RelayClient carries the request.
  Uri get base => Uri(scheme: https ? 'https' : 'http', host: host, port: port);

  String get where => isRelay ? 'Home PC via relay' : 'Home PC · $host';

  Map<String, dynamic> toJson() => isRelay
      ? {'v': 2, 'relay': relay, 'room': room, 'dev': dev, 'rt': relayToken, 'k': key, 'token': token}
      : {'v': 1, 'host': host, 'port': port, 'token': token, 'https': https};

  /// Parses the QR payload. Throws [FormatException] with a readable message.
  static Pairing parse(String raw) {
    final dynamic data;
    try {
      data = jsonDecode(raw.trim());
    } on FormatException {
      throw const FormatException('That code is not an Odysseus pairing code.');
    }
    if (data is Map && data['v'] == 2) return _parseRelay(data);
    if (data is! Map || data['v'] != 1) {
      throw const FormatException('That code is not an Odysseus pairing code.');
    }
    final host = '${data['host'] ?? ''}'.trim();
    final port = data['port'] is int ? data['port'] as int : int.tryParse('${data['port']}') ?? 0;
    final token = '${data['token'] ?? ''}'.trim();
    final https = data['https'] == true;
    return Pairing.checked(host: host, port: port, token: token, https: https);
  }

  static Pairing _parseRelay(Map data) {
    final relay = '${data['relay'] ?? ''}'.trim();
    final room = '${data['room'] ?? ''}';
    final dev = '${data['dev'] ?? ''}';
    final rt = '${data['rt'] ?? ''}';
    final k = '${data['k'] ?? ''}';
    final token = '${data['token'] ?? ''}';
    final uri = Uri.tryParse(relay);
    if (uri == null || uri.scheme != 'https' || uri.host.isEmpty) {
      throw const FormatException('The relay address in that code should start with https://');
    }
    if (!RegExp(r'^[a-f0-9]{32}$').hasMatch(room) ||
        !RegExp(r'^[A-Za-z0-9_-]{8,64}$').hasMatch(dev) ||
        rt.length < 16) {
      throw const FormatException('That pairing code is incomplete. Make a new one on your PC.');
    }
    List<int> keyBytes;
    try {
      keyBytes = base64Decode(k);
    } on FormatException {
      keyBytes = const [];
    }
    if (keyBytes.length != 32) {
      throw const FormatException('That pairing code is incomplete. Make a new one on your PC.');
    }
    if (!token.startsWith('ody_') || token.length < 12) {
      throw const FormatException('The pairing token should start with ody_.');
    }
    return Pairing.relay(relay: relay, room: room, dev: dev, relayToken: rt, key: k, token: token);
  }

  static Pairing checked(
      {required String host, required int port, required String token, bool https = false}) {
    if (host.isEmpty || port < 1 || port > 65535) {
      throw const FormatException('The address or port is missing.');
    }
    if (!token.startsWith('ody_') || token.length < 12) {
      throw const FormatException('The pairing token should start with ody_.');
    }
    if (!https && !isPrivateHost(host)) {
      throw const FormatException(
          'For safety, plain http is only used with Tailscale (100.x) or home-network addresses.');
    }
    return Pairing(host: host, port: port, token: token, https: https);
  }

  /// Tailscale (100.64.0.0/10), home networks, loopback, or a Tailscale name.
  static bool isPrivateHost(String host) {
    if (host.endsWith('.ts.net')) return true;
    final ip = InternetAddress.tryParse(host);
    if (ip == null || ip.type != InternetAddressType.IPv4) return false;
    final b = ip.rawAddress;
    if (b[0] == 10 || b[0] == 127) return true;
    if (b[0] == 100 && b[1] >= 64 && b[1] <= 127) return true;
    if (b[0] == 172 && b[1] >= 16 && b[1] <= 31) return true;
    if (b[0] == 192 && b[1] == 168) return true;
    return false;
  }
}

class OdysseusException implements Exception {
  OdysseusException(this.message, {this.status});
  final String message;
  final int? status;
  @override
  String toString() => message;
}

class ModelChoice {
  ModelChoice(this.endpointId, this.endpointName, this.model);
  final String endpointId;
  final String endpointName;
  final String model;
  String get label => '$model · $endpointName';
}

/// Talks to the Odysseus companion API with a paired, chat-scoped token.
class OdysseusApi {
  OdysseusApi(this.pairing, {http.Client? client}) : _http = client ?? http.Client();

  final Pairing pairing;
  final http.Client _http;

  Map<String, String> get _auth => {'Authorization': 'Bearer ${pairing.token}'};

  Uri _u(String path) => pairing.base.replace(path: path);

  Future<dynamic> _send(Future<http.Response> req, {Duration timeout = const Duration(seconds: 20)}) async {
    final http.Response r;
    try {
      r = await req.timeout(timeout);
    } on SocketException {
      throw OdysseusException("Can't reach your PC. Check your connection and that Odysseus is running.");
    } on http.ClientException catch (e) {
      throw OdysseusException(e.message.isNotEmpty
          ? e.message
          : "Can't reach your PC. Check your connection and that Odysseus is running.");
    } on Exception {
      throw OdysseusException('Your PC took too long to answer.');
    }
    if (r.statusCode == 401) {
      throw OdysseusException('This phone is no longer paired. Pair it again from the desktop app.',
          status: 401);
    }
    if (r.statusCode >= 400) {
      String detail = '';
      try {
        final body = jsonDecode(utf8.decode(r.bodyBytes));
        detail = '${body['detail'] ?? body['error'] ?? ''}';
      } catch (_) {}
      throw OdysseusException(
          detail.isEmpty ? 'Odysseus answered with error ${r.statusCode}.' : detail,
          status: r.statusCode);
    }
    return jsonDecode(utf8.decode(r.bodyBytes));
  }

  /// {"ok":true,"name":"odysseus","version":"…"}
  Future<Map<String, dynamic>> ping() async =>
      Map<String, dynamic>.from(await _send(_http.get(_u('/api/companion/ping'), headers: _auth),
          timeout: const Duration(seconds: 8)));

  Future<List<ModelChoice>> models() async {
    final data = await _send(_http.get(_u('/api/companion/models'), headers: _auth));
    final out = <ModelChoice>[];
    for (final ep in (data['endpoints'] as List? ?? [])) {
      for (final m in (ep['models'] as List? ?? [])) {
        out.add(ModelChoice('${ep['endpoint_id']}', '${ep['name']}', '$m'));
      }
    }
    return out;
  }

  /// Creates a chat session on the server and returns its id.
  Future<String> createSession(ModelChoice choice) async {
    final data = await _send(_http.post(_u('/api/session'), headers: _auth, body: {
      'name': 'Odie (phone)',
      'endpoint_id': choice.endpointId,
      'model': choice.model,
    }));
    return '${data['id']}';
  }

  /// Sends one message and returns Odysseus's reply text.
  Future<String> chat(String sessionId, String message) async {
    final data = await _send(
      _http.post(_u('/api/chat'),
          headers: {..._auth, 'Content-Type': 'application/json'},
          body: jsonEncode({'message': message, 'session': sessionId})),
      timeout: const Duration(minutes: 3),
    );
    return '${data['response'] ?? ''}'.trim();
  }
}
