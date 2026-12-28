import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'conversations.dart';
import 'gadget_link.dart';
import 'odie_cloud.dart';
import 'odysseus_api.dart';
import 'pet.dart';
import 'relay_client.dart';
import 'updates.dart';
import 'voice.dart';

class ChatMessage {
  ChatMessage(this.fromUser, this.text, this.time, {this.tag = '', this.images = const [], this.links = const []});
  final bool fromUser;
  final String text;
  final DateTime time;
  final String tag; // which AI answered and what it cost, e.g. "Gemini, $0.002"
  final List<Map<String, String>> images; // from a picture search: thumb, url, title, by
  final List<Map<String, String>> links;  // from a web search: title, url

  Map<String, dynamic> toJson() => {'u': fromUser, 't': text, 'at': time.toIso8601String(), if (tag.isNotEmpty) 'g': tag,
        if (images.isNotEmpty) 'i': images, if (links.isNotEmpty) 'l': links};
  static ChatMessage fromJson(Map<String, dynamic> j) =>
      ChatMessage(j['u'] == true, '${j['t']}', DateTime.tryParse('${j['at']}') ?? DateTime.now(), tag: '${j['g'] ?? ''}',
          images: stringMaps(j['i']), links: stringMaps(j['l']));
}

/// Only https links with a title, as the Worker sends them.
List<Map<String, String>> stringMaps(Object? list) => [
      for (final x in (list is List ? list : const []))
        if (x is Map && '${x['url'] ?? ''}'.startsWith('https://'))
          {for (final e in x.entries) '${e.key}': '${e.value ?? ''}'},
    ];

/// "Local, free" or "Claude, $0.0021" from the Worker's brain and cost_usd fields.
String brainTag(Map<String, dynamic> r) {
  const names = {
    'local': 'Local', 'odysseus': 'Local', 'gemini': 'Gemini', 'claude': 'Claude', 'openai': 'OpenAI',
    'cloud': 'Claude via Cloudflare', 'cloud-fallback': 'Claude via Cloudflare', 'cloud-small': 'Cloudflare small model',
    'rule': 'Quick answer',
  };
  final name = names[r['brain']];
  if (name == null) return '';
  final cost = r['cost_usd'];
  if (cost is num) return cost == 0 ? '$name, free' : '$name, \$${cost.toStringAsFixed(4)}';
  return r['brain'] == 'rule' ? '$name, free' : name;
}

enum Link { unknown, online, offline, signInProblem, unpaired }

/// Everything the screens share. One instance for the app's lifetime.
class AppState extends ChangeNotifier {
  final _secure = const FlutterSecureStorage();
  late SharedPreferences _prefs;
  final voice = VoiceService();

  OdysseusApi? api;
  final cloud = OdieCloud();
  late final gadget = GadgetLink(cloud);  // the round device over Bluetooth (Morpheus 2 firmware)
  Link link = Link.unknown;
  String linkDetail = '';
  String? serverVersion;
  PetState pet = PetState();
  final conversations = Conversations();
  Conversation current = Conversation(_newId());  // a fresh one each time the app opens, like the Claude app
  List<ChatMessage> get messages => current.messages;
  static String _newId() => DateTime.now().microsecondsSinceEpoch.toString();
  bool thinking = false;
  bool speakReplies = true;
  double speechRate = 0.5;
  bool handsFree = false;  // after a spoken question, listen again once Morpheus finishes speaking
  bool simpleMode = false;  // bigger text, just the Morpheus and Settings tabs
  VoidCallback? listenAgain;  // set by the Morpheus screen while it's showing
  Map<String, dynamic>? making;
  Map<String, dynamic> deviceUpdate = {};  // the round device's last overnight update  // the picture or video the PC is working on
  List<dynamic> needsYou = [];  // actions Morpheus proposed that wait for an Approve tap
  List<dynamic> widgets = [];  // panels Morpheus built on request (Widgets tab)
  Map<String, dynamic>? justAdded;  // the widget Morpheus just made, offered with Undo
  String? showWidget;  // "show my water tracker": the widget to slide to
  String sharedText = '';  // text from Android's share menu, waiting in the chat box
  String? get sessionId => current.session;
  set sessionId(String? v) => current.session = v;
  String? modelLabel;
  String? _endpointId;
  String? _model;
  bool loaded = false;
  UpdateInfo? update;
  String appVersion = '';

  bool get paired => api != null;

  /// Morpheus can chat: signed in to the Morpheus Worker (works without the PC) or paired with Odysseus.
  bool get ready => cloud.signedIn || paired;

  static OdysseusApi _apiFor(Pairing p) => OdysseusApi(p, client: RelayClient(p));

  Future<void> load() async {
    _prefs = await SharedPreferences.getInstance();
    await cloud.load();
    unawaited(gadget.load());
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
    conversations.load(_prefs.getStringList('conversations') ?? []);
    final old = _prefs.getStringList('messages');  // the single chat from before the list existed
    if (old != null) {
      conversations.keep(Conversation('old', messages: [for (final m in old) ChatMessage.fromJson(jsonDecode(m))]));
      await _prefs.setStringList('conversations', conversations.save());
      await _prefs.remove('messages');
    }
    speakReplies = _prefs.getBool('speakReplies') ?? true;
    speechRate = _prefs.getDouble('speechRate') ?? 0.5;
    handsFree = _prefs.getBool('handsFree') ?? false;
    simpleMode = _prefs.getBool('simpleMode') ?? false;
    _endpointId = _prefs.getString('endpointId');
    _model = _prefs.getString('model');
    modelLabel = _prefs.getString('modelLabel');
    await voice.init(rate: speechRate);
    loaded = true;
    notifyListeners();
    if (ready) {
      _startRetries();
      refreshLink();
    }
    checkUpdates(quiet: true);
    // Looks again every 6 hours while Morpheus is open; the home screen shows a tap-to-install notice.
    _updateTimer ??= Timer.periodic(const Duration(hours: 6), (_) => checkUpdates(quiet: true));
  }

  /// Saves the pairing as soon as the code is read. It stays until the user
  /// unpairs; connection problems only change the status and are retried.
  Future<void> pair(Pairing p) async {
    await _secure.write(key: 'pairing', value: jsonEncode(p.toJson()));
    api = _apiFor(p);
    link = Link.unknown;
    linkDetail = '';
    sessionId = null;
    await _prefs.remove('sessionId');
    notifyListeners();
    _startRetries();
    await refreshLink();
  }

  Timer? _pictures;
  bool _onScreen = true;

  /// While Morph is on the screen it looks every 15 seconds for a picture the PC is making, and every 3 while there is one.
  void watchPictures([bool? onScreen]) {
    _onScreen = onScreen ?? _onScreen;
    _pictures?.cancel();
    if (!_onScreen || !cloud.signedIn) return;
    final busy = making != null && making!['step'] != 'ready' && making!['step'] != 'failed';
    _pictures = Timer(Duration(seconds: busy ? 3 : 15), () async {
      await refreshPicture();
      watchPictures();
    });
  }

  Future<void> refreshPicture() async {
    final was = jsonEncode(making);
    try {
      making = await cloud.makingNow();
    } on OdieCloudException {
      making = null;  // offline, or a Worker from before this
    }
    if (jsonEncode(making) != was) notifyListeners();
  }

  Timer? _retry;

  /// Checks the connection every 20 seconds while it's down, so Morpheus
  /// reconnects by itself when the PC or the network comes back.
  void _startRetries() {
    _retry?.cancel();
    _retry = Timer.periodic(const Duration(seconds: 20), (_) {
      if (ready && link != Link.online && !thinking) refreshLink();
    });
  }

  Future<void> unpair() async {
    _retry?.cancel();
    api?.close();
    await _secure.delete(key: 'pairing');
    api = null;
    link = Link.unpaired;
    sessionId = null;
    await _prefs.remove('sessionId');
    notifyListeners();
  }

  /// Google sign-in through the Morpheus Worker. Defaults to the relay address the phone was paired with.
  Future<void> signIn(String url) async {
    await cloud.setUrl(url.isNotEmpty ? url : defaultWorker);  // Morpheus's own Worker unless someone chose another
    notifyListeners();
    try {
      await cloud.signIn();
    } finally {
      notifyListeners();
    }
    _startRetries();
    await refreshLink();
  }

  Future<void> signOut() async {
    await cloud.signOut();
    link = paired ? Link.unknown : Link.unpaired;
    notifyListeners();
    if (paired) await refreshLink();
  }

  Future<void> refreshLink() async {
    if (!cloud.signedIn && !cloud.signingIn && await cloud.resumeSignIn()) _startRetries();
    if (cloud.signedIn) {
      try {
        await cloud.me();
        link = Link.online;
        linkDetail = '';
        needsYou = await cloud.approvals().catchError((_) => needsYou);  // never marks the link down
        await refreshWidgets();
        await refreshPicture();
        watchPictures();
        deviceUpdate = await cloud.deviceUpdate().catchError((_) => deviceUpdate);
      } on OdieCloudException catch (e) {
        link = e.status == 401 ? Link.signInProblem : Link.offline;
        linkDetail = e.message;
      }
      notifyListeners();
      return;
    }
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
      link = e.status == 401 ? Link.signInProblem : Link.offline;
      linkDetail = e.message;
    }
    notifyListeners();
  }

  /// Looks for a newer Morpheus build on GitHub. [quiet] skips errors (startup check).
  Timer? _updateTimer;

  Future<String> checkUpdates({bool quiet = false}) async {
    try {
      final (version, build) = await installedVersion();
      appVersion = '$version (build $build)';
      update = await checkForUpdate();
      notifyListeners();
      return update!.available ? 'Build ${update!.latest} is ready to install.' : "You're on the newest build.";
    } catch (e) {
      notifyListeners();
      return quiet ? '' : "Couldn't check for updates ($e).";
    }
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
    if (text.isEmpty || !ready || thinking) return;
    messages.add(ChatMessage(true, text, DateTime.now()));
    thinking = true;
    notifyListeners();
    String reply;
    var tag = '';
    var images = <Map<String, String>>[], links = <Map<String, String>>[];
    try {
      final earlier = messages.sublist(0, messages.length - 1);
    final hint = spoken ? pet.lengthHint : '';
      final outgoing = hint.isEmpty ? text : '$text\n\n($hint)';
      if (cloud.signedIn) {
        final r = await cloud.ask(outgoing, history: earlier);
        reply = '${r['text'] ?? ''}';
        tag = brainTag(r);
        images = stringMaps(r['images']);
        links = stringMaps(r['links']);
        needsYou = await cloud.approvals().catchError((_) => needsYou);
        final known = widgets.map((w) => w['id']).toSet();
        await refreshWidgets();
        final fresh = widgets.where((w) => !known.contains(w['id']));
        if (fresh.isNotEmpty) justAdded = Map<String, dynamic>.from(fresh.last);
        if (r['widget'] != null) showWidget = '${r['widget']}';
      } else {
        try {
          reply = await api!.chat(await _ensureSession(), outgoing);
        } on OdysseusException catch (e) {
          if (e.status != 404) rethrow;
          sessionId = null; // the session was deleted on the PC; start a new one
          reply = await api!.chat(await _ensureSession(), outgoing);
        }
      }
      link = Link.online;
      if (reply.isEmpty) reply = '(No reply.)';
      pet.onConversation();
    } on OdysseusException catch (e) {
      reply = e.message;
      if (e.status == null) link = Link.offline;
      if (e.status == 401) link = Link.signInProblem;
    } on OdieCloudException catch (e) {
      reply = e.message;
      if (e.status == null) link = Link.offline;
      if (e.status == 401) link = Link.signInProblem;
    }
    messages.add(ChatMessage(false, reply, DateTime.now(), tag: tag, images: images, links: links));
    thinking = false;
    await _save();
    notifyListeners();
    if (speakReplies && link == Link.online) {
      await voice.speak(reply);  // returns when Morpheus has finished speaking
      if (spoken && handsFree) listenAgain?.call();
    }
  }

  /// Approve or deny one item in the Needs you list. Returns what happened, to show the person.
  Future<String> decide(String id, bool approve) async {
    try {
      final msg = await cloud.decide(id, approve);
      return msg;
    } on OdieCloudException catch (e) {
      return e.message;
    } finally {
      needsYou = await cloud.approvals().catchError((_) => needsYou);
      notifyListeners();
    }
  }

  Future<void> refreshWidgets() async {
    if (!cloud.signedIn) return;
    try {
      widgets = await cloud.widgets();
    } on OdieCloudException {
      return;  // keep what's on screen
    }
    notifyListeners();
    // Live parts ask the Worker, which only asks Morpheus again once an answer is older than the widget allows.
    for (final w in List<dynamic>.from(widgets)) {
      final blocks = w['blocks'] as List;
      for (var i = 0; i < blocks.length; i++) {
        if (blocks[i]['type'] == 'live') await widgetAct('${w['id']}', i, 'refresh');
      }
    }
  }

  /// A tap on part of a widget. Returns Morpheus's reply for a button, or an error to show.
  Future<String?> widgetAct(String id, int block, String op) async {
    try {
      final r = await cloud.widgetAct(id, block, op);
      final i = widgets.indexWhere((w) => w['id'] == id);
      if (i >= 0 && r['widget'] != null) widgets[i] = r['widget'];
      notifyListeners();
      final reply = r['reply'];
      return reply is Map ? '${reply['text'] ?? ''}' : null;
    } on OdieCloudException catch (e) {
      return e.message;
    }
  }

  Future<void> removeWidget(String id) async {
    widgets = widgets.where((w) => w['id'] != id).toList();
    notifyListeners();
    try {
      await cloud.removeWidget(id);
    } on OdieCloudException {
      await refreshWidgets();  // put it back on screen if the Worker still has it
    }
  }

  void shareIntoChat(String text) {
    sharedText = text;
    notifyListeners();
  }

  Future<void> setHandsFree(bool v) async {
    handsFree = v;
    await _prefs.setBool('handsFree', v);
    notifyListeners();
  }

  Future<void> setSimpleMode(bool v) async {
    simpleMode = v;
    await _prefs.setBool('simpleMode', v);
    notifyListeners();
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

  /// Starts a fresh chat; the one you were in stays in the list.
  Future<void> newConversation() async {
    if (thinking) return;
    await _save();
    current = Conversation(_newId());
    notifyListeners();
  }

  Future<void> openConversation(String id) async {
    if (thinking) return;
    await _save();
    current = conversations.all.firstWhere((c) => c.id == id, orElse: () => current);
    notifyListeners();
  }

  Future<void> deleteConversation(String id) async {
    conversations.remove(id);
    if (current.id == id) current = Conversation(_newId());
    await _prefs.setStringList('conversations', conversations.save());
    notifyListeners();
  }

  Future<void> _save() async {
    conversations.keep(current);
    await _prefs.setStringList('conversations', conversations.save());
    await _prefs.setString('pet', jsonEncode(pet.toJson()));
  }
}
