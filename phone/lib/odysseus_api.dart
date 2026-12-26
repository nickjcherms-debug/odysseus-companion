import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

/// What the desktop app's pairing QR code holds:
///   {"v":2,"relay","room","dev","rt","k","token"}
/// Morpheus always reaches the PC through your relay.
class Pairing {
  Pairing.relay(
      {required this.relay,
      required this.room,
      required this.dev,
      required this.relayToken,
      required this.key,
      required this.token});

  final String relay;
  final String room;
  final String dev;
  final String relayToken;
  final String key;
  final String token;

  /// Only the path matters; the RelayClient carries each request to the PC.
  Uri get base => Uri(scheme: 'http', host: 'odysseus.relay');

  String get where => 'Home PC via relay';

  Map<String, dynamic> toJson() =>
      {'v': 2, 'relay': relay, 'room': room, 'dev': dev, 'rt': relayToken, 'k': key, 'token': token};

  /// Parses the QR payload. Throws [FormatException] with a readable message.
  static Pairing parse(String raw) {
    final dynamic data;
    try {
      data = jsonDecode(raw.trim());
    } on FormatException {
      throw const FormatException('That code is not a Morpheus pairing code.');
    }
    if (data is Map && data['v'] == 1) {
      throw const FormatException(
          "That's Odysseus's own pairing code. In the Odysseus desktop app, go to Phone and press “Pair a phone”.");
    }
    if (data is! Map || data['v'] != 2) {
      throw const FormatException('That code is not a Morpheus pairing code.');
    }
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

  void close() => _http.close();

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
    if (r.statusCode >= 400) {
      String detail = '';
      try {
        final body = jsonDecode(utf8.decode(r.bodyBytes));
        detail = '${body['detail'] ?? body['error'] ?? ''}';
      } catch (_) {}
      if (r.statusCode == 401) {
        throw OdysseusException(
            'Odysseus turned down this phone\'s sign-in (${detail.isEmpty ? 'HTTP 401' : detail}). '
            'If this keeps happening, pair the phone again.',
            status: 401);
      }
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
      'name': 'Morpheus (phone)',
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
