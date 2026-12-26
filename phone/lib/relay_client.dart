import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import 'e2e.dart';
import 'odysseus_api.dart';

/// An http client that carries Odysseus API calls through your Morpheus relay,
/// encrypted end to end with the PC. OdysseusApi uses it like any http client.
class RelayClient extends http.BaseClient {
  RelayClient(this.pairing);

  final Pairing pairing;
  WebSocket? _ws;
  E2EChannel? _channel;
  Completer<void>? _ready;
  List<int>? _myNonce;
  int _nextId = 0;
  final Map<int, Completer<Map<String, dynamic>>> _pending = {};

  Uri get _wsUri {
    final base = Uri.parse(pairing.relay);
    return base.replace(
      scheme: base.scheme == 'http' ? 'ws' : 'wss',
      path: '/phone/${pairing.room}',
      queryParameters: {'dev': pairing.dev},
    );
  }

  Future<void> _connect() async {
    if (_ready != null) return _ready!.future;
    final ready = _ready = Completer<void>();
    try {
      final ws = await WebSocket.connect(_wsUri.toString(),
              headers: {'Authorization': 'Bearer ${pairing.relayToken}'})
          .timeout(const Duration(seconds: 15));
      ws.pingInterval = const Duration(seconds: 25);
      _ws = ws;
      ws.listen(_onFrame, onDone: () => _drop("Lost the connection to the relay."),
          onError: (_) => _drop("Lost the connection to the relay."));
    } on WebSocketException catch (e) {
      _ready = null;
      final text = '$e';
      final msg = text.contains('401')
          ? "The relay doesn't recognize this phone (it was removed on the PC, or the PC hasn't synced yet)."
          : "Can't reach your relay ($text).";
      throw http.ClientException(msg);
    } on Exception {
      _ready = null;
      throw http.ClientException("Can't reach your relay. Check your internet connection.");
    }
    return ready.future.timeout(const Duration(seconds: 15), onTimeout: () {
      _drop("Your PC didn't answer through the relay.");
      throw http.ClientException("Your PC didn't answer through the relay.");
    });
  }

  void _drop(String why) {
    final ws = _ws;
    _ws = null;
    _channel = null;
    final ready = _ready;
    _ready = null;
    if (ready != null && !ready.isCompleted) ready.completeError(http.ClientException(why));
    for (final c in _pending.values) {
      if (!c.isCompleted) c.completeError(http.ClientException(why));
    }
    _pending.clear();
    ws?.close();
  }

  void _sayHello() {
    _myNonce = E2EChannel.randomNonce();
    _channel = null;
    _ws?.add(jsonEncode({'t': 'hello', 'n': base64Encode(_myNonce!)}));
  }

  Future<void> _onFrame(dynamic raw) async {
    if (raw is! String) return;
    Map<String, dynamic> f;
    try {
      f = Map<String, dynamic>.from(jsonDecode(raw));
    } catch (_) {
      return;
    }
    switch (f['t']) {
      case 'status':
        if (f['pc'] == true) {
          _sayHello(); // new keys every time the PC (re)connects
        } else {
          _drop("Your PC isn't connected to the relay. Is the Odysseus app running on it?");
        }
      case 'hello':
        try {
          _channel = await E2EChannel.create(
              base64Decode(pairing.key), pairing.dev, _myNonce!, base64Decode('${f['n']}'));
          final ready = _ready;
          if (ready != null && !ready.isCompleted) ready.complete();
        } catch (_) {
          _drop('The pairing keys on this phone are damaged. Pair it again.');
        }
      case 'msg':
        final ch = _channel;
        if (ch == null) return;
        try {
          final resp = Map<String, dynamic>.from(await ch.open(f));
          _pending.remove(resp['id'])?.complete(resp);
        } on StateError {
          _drop("Couldn't decrypt your PC's reply. Pair this phone again.");
        }
    }
  }

  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) async {
    await _connect();
    final channel = _channel;
    if (channel == null) throw http.ClientException('Not connected to your PC.');
    final body = await request.finalize().toBytes();
    final id = ++_nextId;
    final done = _pending[id] = Completer<Map<String, dynamic>>();
    final path = request.url.hasQuery ? '${request.url.path}?${request.url.query}' : request.url.path;
    _ws!.add(await channel.seal({
      'id': id,
      'm': request.method,
      'p': path,
      'h': request.headers,
      'b': body.isEmpty ? null : base64Encode(body),
    }));
    final resp = await done.future.timeout(const Duration(minutes: 3), onTimeout: () {
      _pending.remove(id);
      throw http.ClientException('Your PC took too long to answer.');
    });
    final bytes = resp['b'] == null ? <int>[] : base64Decode('${resp['b']}');
    final headers = Map<String, String>.from(resp['h'] ?? const {});
    return http.StreamedResponse(Stream.value(bytes), resp['s'] as int,
        headers: headers, request: request, contentLength: bytes.length);
  }

  @override
  void close() {
    _drop('Closed.');
    super.close();
  }
}
