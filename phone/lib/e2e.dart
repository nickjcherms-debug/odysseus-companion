import 'dart:convert';
import 'dart:math';

import 'package:cryptography/cryptography.dart';

/// End-to-end encryption with the PC, matching desktop/odie_desktop/e2e.py.
///
/// Keys: HKDF-SHA256(pairing key, salt = phoneNonce || pcNonce), one key per
/// direction. Messages: ChaCha20-Poly1305, nonce = 4 zero bytes + 8-byte
/// big-endian counter, device id as associated data. Counters must increase.
class E2EChannel {
  E2EChannel._(this._sendKey, this._recvKey, this._aad);

  static const _toPc = 'odie-relay v1 phone->pc';
  static const _toPhone = 'odie-relay v1 pc->phone';
  static final _aead = Chacha20.poly1305Aead();

  final SecretKey _sendKey;
  final SecretKey _recvKey;
  final List<int> _aad;
  int _sent = 0;
  int _lastReceived = 0;

  static Future<SecretKey> _derive(List<int> key, List<int> salt, String info) =>
      Hkdf(hmac: Hmac.sha256(), outputLength: 32)
          .deriveKey(secretKey: SecretKey(key), nonce: salt, info: utf8.encode(info));

  /// [side] is 'phone' in the app; 'pc' exists for tests.
  static Future<E2EChannel> create(
      List<int> key, String deviceId, List<int> phoneNonce, List<int> pcNonce,
      {String side = 'phone'}) async {
    if (key.length != 32 || phoneNonce.length != 16 || pcNonce.length != 16) {
      throw const FormatException('bad key or nonce length');
    }
    final salt = [...phoneNonce, ...pcNonce];
    final toPc = await _derive(key, salt, _toPc);
    final toPhone = await _derive(key, salt, _toPhone);
    return side == 'phone'
        ? E2EChannel._(toPc, toPhone, utf8.encode(deviceId))
        : E2EChannel._(toPhone, toPc, utf8.encode(deviceId));
  }

  static List<int> _nonce(int counter) {
    final n = List<int>.filled(12, 0);
    var c = counter;
    for (var i = 11; i >= 4; i--) {
      n[i] = c & 0xff;
      c >>= 8;
    }
    return n;
  }

  static List<int> randomNonce() {
    final r = Random.secure();
    return List<int>.generate(16, (_) => r.nextInt(256));
  }

  /// Encrypts [obj] (JSON) and returns the frame text to send.
  Future<String> seal(Object obj) async {
    _sent += 1;
    final box = await _aead.encrypt(utf8.encode(jsonEncode(obj)),
        secretKey: _sendKey, nonce: _nonce(_sent), aad: _aad);
    final ct = [...box.cipherText, ...box.mac.bytes];
    return jsonEncode({'t': 'msg', 'c': _sent, 'd': base64Encode(ct)});
  }

  /// Decrypts a {"t":"msg"} frame. Throws [StateError] if it's replayed or tampered with.
  Future<dynamic> open(Map<String, dynamic> frame) async {
    final c = frame['c'];
    if (c is! int || c <= _lastReceived) throw StateError('replayed or out-of-order message');
    final List<int> data;
    try {
      data = base64Decode('${frame['d']}');
    } on FormatException {
      throw StateError('message failed to decrypt');
    }
    if (data.length < 16) throw StateError('message failed to decrypt');
    final box = SecretBox(data.sublist(0, data.length - 16),
        nonce: _nonce(c), mac: Mac(data.sublist(data.length - 16)));
    final List<int> clear;
    try {
      clear = await _aead.decrypt(box, secretKey: _recvKey, aad: _aad);
    } on SecretBoxAuthenticationError {
      throw StateError('message failed to decrypt');
    }
    _lastReceived = c;
    return jsonDecode(utf8.decode(clear));
  }
}
