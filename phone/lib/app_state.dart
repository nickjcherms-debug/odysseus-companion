import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'odysseus_api.dart';
import 'pet.dart';
import 'relay_client.dart';
import 'voice.dart';

class ChatMessage {
  ChatMessage(this.fromUser, this.text, this.time);
  final bool fromUser;
  final String text;
  final DateTime time;

  Map<String, dynamic> toJson() => {'u': fromUser, 't': text, 'at': time.toIso8601String()};
  static ChatMessage fromJson(Map<String, dynamic> j) =>
      ChatMessage(j['u'] == true, '${j['t']}', DateTime.tryParse('${j['at']}') ?? DateTime.now());
}

enum Link { unknown, online, offline, unpaired }

/// Everything the screens share. One instance for the app's lifetime.
class AppState extends ChangeNotifier {
  final _secure = const FlutterSecureStorage();
  late SharedPreferences _prefs;
  final voice = VoiceService();

  OdysseusApi? api;
  Link link = Link.unknown;
  String linkDetail = '';
  String? serverVersion;
  PetState pet = PetState();
  final List<ChatMessage> messages = [];
  bool thinking = false;
  bool speakReplies = true;
  double speechRate = 0.5;
  String? sessionId;
  String? modelLabel;
  String? _endpointId;
  String? _model;
  bool loaded = false;

  bool get paired => api != null;

  static OdysseusApi _apiFor(Pairing p) =>
      p.isRelay ? OdysseusApi(p, client: RelayClient(p)) : OdysseusApi(p);

  Future<void> load() async {
    _prefs = await SharedPreferences.getInstance();
    final raw = await _secure.read(key: 'pairing');
    if (raw != null) {
      try {
        api = _apiFor(Pairing.parse(raw));
      } on FormatException {
        await _secure.delete(key: 'pairing');
      }
    }
    final petRaw = _prefs.getString('pet');
    if (petRaw != null) pet = PetState.fromJson(jsonDecode(petRaw));
    pet.tick();
    final msgs = _prefs.getStringList('messages') ?? [];
    messages.addAll(msgs.map((m) => ChatMessage.fromJson(jsonDecode(m))));
    speakReplies = _prefs.getBool('speakReplies') ?? true;
    speechRate = _prefs.getDouble('speechRate') ?? 0.5;
    sessionId = _prefs.getString('sessionId');
    _endpointId = _prefs.getString('endpointId');
    _model = _prefs.getString('model');
    modelLabel = _prefs.getString('modelLabel');
    await voice.init(rate: speechRate);
    loaded = true;
    notifyListeners();
    if (paired) refreshLink();
  }

  Future<void> pair(Pairing p) async {
    final candidate = _apiFor(p);
    final info = await candidate.ping(); // throws with a readable message
    await _secure.write(key: 'pairing', value: jsonEncode(p.toJson()));
    api = candidate;
    serverVersion = '${info['version'] ?? ''}';
    link = Link.online;
    sessionId = null;
    await _prefs.remove('sessionId');
    notifyListeners();
  }

  Future<void> unpair() async {
    await _secure.delete(key: 'pairing');
    api = null;
    link = Link.unpaired;
    sessionId = null;
    await _prefs.remove('sessionId');
    notifyListeners();
  }

  Future<void> refreshLink() async {
    final a = api;
    if (a == null) {
      link = Link.unpaired;
      notifyListeners();
      return;
    }
    try {
      final info = await a.ping();
      serverVersion = '${info['version'] ?? ''}';
      link = Link.online;
      linkDetail = '';
    } on OdysseusException catch (e) {
      link = e.status == 401 ? Link.unpaired : Link.offline;
      linkDetail = e.message;
    }
    notifyListeners();
  }

  Future<List<ModelChoice>> models() async => api == null ? [] : api!.models();

  Future<void> chooseModel(ModelChoice c) async {
    _endpointId = c.endpointId;
    _model = c.model;
    modelLabel = c.label;
    sessionId = null; // the next message starts a session on this model
    await _prefs.setString('endpointId', c.endpointId);
    await _prefs.setString('model', c.model);
    await _prefs.setString('modelLabel', c.label);
    await _prefs.remove('sessionId');
    notifyListeners();
  }

  Future<String> _ensureSession() async {
    if (sessionId != null) return sessionId!;
    final ModelChoice choice;
    if (_endpointId != null && _model != null) {
      choice = ModelChoice(_endpointId!, '', _model!);
    } else {
      final all = await api!.models();
      if (all.isEmpty) {
        throw OdysseusException('Odysseus has no chat models set up for your account yet.');
      }
      choice = all.first;
      await chooseModel(all.first);
    }
    sessionId = await api!.createSession(choice);
    await _prefs.setString('sessionId', sessionId!);
    return sessionId!;
  }

  /// Sends text to Odysseus, adds both sides to the conversation, and speaks the reply.
  Future<void> send(String text, {bool spoken = false}) async {
    text = text.trim();
    if (text.isEmpty || api == null || thinking) return;
    messages.add(ChatMessage(true, text, DateTime.now()));
    thinking = true;
    notifyListeners();
    String reply;
    try {
      final hint = spoken ? pet.lengthHint : '';
      final outgoing = hint.isEmpty ? text : '$text\n\n($hint)';
      try {
        reply = await api!.chat(await _ensureSession(), outgoing);
      } on OdysseusException catch (e) {
        if (e.status != 404) rethrow;
        sessionId = null; // the session was deleted on the PC; start a new one
        reply = await api!.chat(await _ensureSession(), outgoing);
      }
      link = Link.online;
      if (reply.isEmpty) reply = '(No reply.)';
      pet.onConversation();
    } on OdysseusException catch (e) {
      reply = e.message;
      if (e.status == null) link = Link.offline;
      if (e.status == 401) link = Link.unpaired;
    }
    messages.add(ChatMessage(false, reply, DateTime.now()));
    thinking = false;
    await _save();
    notifyListeners();
    if (speakReplies && link == Link.online) await voice.speak(reply);
  }

  Future<void> setSpeakReplies(bool v) async {
    speakReplies = v;
    await _prefs.setBool('speakReplies', v);
    notifyListeners();
  }

  Future<void> setSpeechRate(double v) async {
    speechRate = v;
    await voice.setRate(v);
    await _prefs.setDouble('speechRate', v);
    notifyListeners();
  }

  Future<void> setChattiness(double v) async {
    pet.chattiness = v;
    await _save();
    notifyListeners();
  }

  Future<void> clearConversation() async {
    messages.clear();
    sessionId = null;
    await _prefs.remove('sessionId');
    await _save();
    notifyListeners();
  }

  Future<void> _save() async {
    final keep = messages.length > 60 ? messages.sublist(messages.length - 60) : messages;
    await _prefs.setStringList('messages', keep.map((m) => jsonEncode(m.toJson())).toList());
    await _prefs.setString('pet', jsonEncode(pet.toJson()));
  }
}
