import 'package:flutter/material.dart';

import '../main.dart';
import '../odie_cloud.dart';

/// Morpheus account: the same controls as the desktop app's Morpheus, Tools and Usage pages.
class CloudScreen extends StatefulWidget {
  const CloudScreen({super.key});
  @override
  State<CloudScreen> createState() => _CloudScreenState();
}

class _CloudScreenState extends State<CloudScreen> {
  final urlCtl = TextEditingController(text: appState.cloud.url == defaultWorker ? '' : appState.cloud.url);
  final personalityCtl = TextEditingController();
  final codeCtl = TextEditingController();
  Map<String, dynamic>? settings;
  List<dynamic> tools = [], devices = [];
  Map<String, dynamic>? usage;
  Map<String, dynamic>? memory;
  bool busy = false;

  OdieCloud get cloud => appState.cloud;

  @override
  void initState() {
    super.initState();
    if (cloud.signedIn) _load();
  }

  void _say(String msg) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  Future<void> _run(Future<void> Function() job, {String? done}) async {
    setState(() => busy = true);
    try {
      await job();
      if (done != null) _say(done);
    } on OdieCloudException catch (e) {
      _say(e.message);
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  bool member = false;

  Future<void> _load() => _run(() async {
        // Family members get their own private Morpheus; tools, the round device and the stop button are the owner's.
        member = (await cloud.me())['role'] == 'member';
        final results = await Future.wait([cloud.settings(), member ? Future.value(<dynamic>[]) : cloud.tools(), cloud.usage(), cloud.devices(), cloud.memory()]);
        settings = results[0] as Map<String, dynamic>;
        tools = results[1] as List<dynamic>;
        usage = results[2] as Map<String, dynamic>;
        devices = results[3] as List<dynamic>;
        memory = results[4] as Map<String, dynamic>;
        personalityCtl.text = '${settings!['personality'] ?? ''}';
      });

  Future<void> _save(Map<String, dynamic> changes, {String done = 'Saved'}) => _run(() async {
        settings = await cloud.saveSettings(changes);
      }, done: done);

  Future<void> _editTool([Map<String, dynamic>? tool]) async {
    final name = TextEditingController(text: tool?['name'] ?? '');
    final prompt = TextEditingController(text: tool?['prompt'] ?? '');
    var enabled = tool?['enabled'] != false;
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => StatefulBuilder(
        builder: (c, set) => AlertDialog(
          title: Text(tool == null ? 'New tool' : 'Edit tool'),
          content: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(controller: name, maxLength: 60, decoration: const InputDecoration(labelText: 'Name')),
            TextField(controller: prompt, maxLength: 2000, maxLines: 4, minLines: 2,
                decoration: const InputDecoration(labelText: 'What Morpheus should do')),
            SwitchListTile(contentPadding: EdgeInsets.zero, title: const Text('Turned on'), value: enabled,
                onChanged: (v) => set(() => enabled = v)),
          ]),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
            TextButton(onPressed: () => Navigator.pop(c, true), child: const Text('Save')),
          ],
        ),
      ),
    );
    if (ok != true) return;
    await _run(() async {
      await cloud.saveTool({if (tool != null) 'id': tool['id'], 'name': name.text, 'prompt': prompt.text, 'enabled': enabled});
      tools = await cloud.tools();
    }, done: 'Tool saved');
  }

  Future<bool> _confirm(String title, String action) async =>
      await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(title: Text(title), actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(c, true), child: Text(action)),
        ]),
      ) ==
      true;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Morpheus account')),
      body: ListenableBuilder(
        listenable: appState,
        builder: (context, _) => ListView(padding: const EdgeInsets.fromLTRB(16, 8, 16, 32), children: [
          if (busy) const LinearProgressIndicator(),
          _section('Account', [
            if (!cloud.signedIn) ...[
              ListTile(
                leading: const Icon(Icons.login),
                title: Text(cloud.signingIn ? 'Finish signing in in your browser…' : 'Sign in with Google'),
                subtitle: const Text('Links this phone, your PC and the round device. Morpheus also gets Gmail (read and draft), Calendar and its own Drive files.'),
                onTap: cloud.signingIn
                    ? null
                    : () => _run(() async {
                          await appState.signIn(urlCtl.text.trim());
                          await _load();
                        }),
              ),
              // Morpheus's own Worker is built in; only someone running their own needs this.
              ExpansionTile(
                title: const Text('Advanced: use a different Morpheus Worker'),
                children: [
                  Padding(
                    padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
                    child: TextField(controller: urlCtl, keyboardType: TextInputType.url,
                        decoration: const InputDecoration(labelText: 'Worker address (leave blank for Morpheus\'s own)', hintText: defaultWorker)),
                  ),
                ],
              ),
            ] else
              ListTile(
                leading: const Icon(Icons.verified_user_outlined, color: Color(0xFF5FD39A)),
                title: Text('Signed in as ${cloud.email}'),
                subtitle: Text(cloud.url),
                trailing: TextButton(
                    onPressed: () async {
                      if (await _confirm('Sign this phone out of Morpheus?', 'Sign out')) await appState.signOut();
                    },
                    child: const Text('Sign out')),
              ),
          ]),
          if (cloud.signedIn && settings != null) ..._signedIn(),
        ]),
      ),
    );
  }

  List<Widget> _signedIn() {
    final s = settings!;
    final months = (usage?['months'] as List?) ?? [];
    final now = months.isNotEmpty && months.first['month'] == DateTime.now().toIso8601String().substring(0, 7) ? months.first : null;
    return [
      if (!member) _section('Emergency stop', [
        SwitchListTile(
          value: s['paused'] == true,
          onChanged: (v) => _save({'paused': v}),
          title: const Text('Pause Morpheus'),
          subtitle: const Text('Stops every AI answer on all devices until you turn this off. Time, timers and volume still work.'),
        ),
      ]),
      _section('Brain', [
        RadioGroup<String>(
          groupValue: '${s['brain']}',
          onChanged: (v) => _save({'brain': v}),
          child: const Column(children: [
            RadioListTile(value: 'auto', title: Text('Auto'),
                subtitle: Text("Your PC's AI accounts, cheapest first. Falls back to Claude through Cloudflare when the PC is off.")),
            RadioListTile(value: 'cloud', title: Text('Claude through Cloudflare'), subtitle: Text('Works with your PC off')),
            RadioListTile(value: 'odysseus', title: Text('Odysseus on your PC'),
                subtitle: Text('Turn this on from the desktop app the first time. Falls back to Claude when the PC is off.')),
          ]),
        ),
      ]),
      _section('Personality and voice', [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 0),
          child: TextField(controller: personalityCtl, maxLines: 3, minLines: 1, maxLength: 2000,
              decoration: const InputDecoration(labelText: 'Personality notes')),
        ),
        ListTile(
          title: const Text('Round device voice'),
          trailing: DropdownButton<String>(
            value: OdieCloud.voices.contains(s['voice']) ? '${s['voice']}' : OdieCloud.voices.first,
            items: [for (final v in OdieCloud.voices) DropdownMenuItem(value: v, child: Text(v[0].toUpperCase() + v.substring(1)))],
            onChanged: (v) => _save({'voice': v}),
          ),
        ),
        ListTile(
          title: Text('Round device volume: ${s['volume']}'),
          subtitle: Slider(value: (s['volume'] as num).toDouble(), max: 100, divisions: 20,
              onChanged: (v) => setState(() => s['volume'] = v.round()),
              onChangeEnd: (v) => _save({'volume': v.round()})),
        ),
        ListTile(
          title: const Text('Monthly budget'),
          subtitle: Text('\$${s['monthly_cap_usd']} · Morpheus stops answering when it reaches this'),
          trailing: const Icon(Icons.edit_outlined),
          onTap: () async {
            final ctl = TextEditingController(text: '${s['monthly_cap_usd']}');
            final v = await showDialog<String>(
              context: context,
              builder: (c) => AlertDialog(
                title: const Text('Monthly budget (US\$)'),
                content: TextField(controller: ctl, keyboardType: const TextInputType.numberWithOptions(decimal: true)),
                actions: [TextButton(onPressed: () => Navigator.pop(c, ctl.text), child: const Text('Save'))],
              ),
            );
            final n = double.tryParse(v ?? '');
            if (n != null) await _save({'monthly_cap_usd': n});
          },
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
          child: Align(
            alignment: Alignment.centerRight,
            child: FilledButton(onPressed: () => _save({'personality': personalityCtl.text}), child: const Text('Save personality')),
          ),
        ),
      ]),
      _section('Usage this month', [
        ListTile(
          title: Text('\$${((now?['cost_usd'] ?? 0) as num).toStringAsFixed(2)} of \$${usage?['cap_usd']}'),
          subtitle: Text(member
              ? '${now?['requests'] ?? 0} AI answers, ${now?['rules'] ?? 0} free quick answers. Your monthly limit is set by whoever set up Morpheus.'
              : '${now?['requests'] ?? 0} AI answers, ${now?['rules'] ?? 0} free quick answers · estimate, see your Anthropic and Cloudflare bills for exact amounts'),
        ),
      ]),
      _section('Memory', [
        SwitchListTile(
          title: const Text('Morpheus remembers things on its own'),
          value: s['memory_auto'] != false,
          onChanged: (v) => _save({'memory_auto': v}),
        ),
        ListTile(
          leading: const Icon(Icons.cloud_sync_outlined),
          title: const Text('Sync with Google Drive now'),
          subtitle: Text(_driveLine()),
          onTap: () => _run(() async {
            final st = await cloud.syncMemory();
            memory = await cloud.memory();
            if ('${st['error'] ?? ''}'.isNotEmpty) throw OdieCloudException('Google Drive: ${st['error']}');
          }, done: 'Synced with Google Drive'),
        ),
        for (final m in ((memory?['items'] as List?) ?? []).reversed)
          ListTile(
            dense: true,
            title: Text('${m['text']}'),
            subtitle: Text(m['kind'] == 'fact' ? 'Fact' : 'Conversation summary'),
            trailing: IconButton(
              tooltip: 'Forget',
              icon: const Icon(Icons.delete_outline),
              onPressed: () => _run(() async {
                await cloud.forget('${m['id']}');
                memory = await cloud.memory();
              }, done: 'Forgotten'),
            ),
          ),
      ]),
      if (!member) _section('Tools', [
        for (final t in tools)
          ListTile(
            title: Text('${t['name']}${t['enabled'] == false ? ' (off)' : ''}'),
            subtitle: Text('${t['prompt']}', maxLines: 2, overflow: TextOverflow.ellipsis),
            onTap: () => _editTool(Map<String, dynamic>.from(t)),
            trailing: IconButton(
              tooltip: 'Delete',
              icon: const Icon(Icons.delete_outline),
              onPressed: () async {
                if (!await _confirm('Delete ${t['name']}?', 'Delete')) return;
                await _run(() async {
                  await cloud.deleteTool('${t['id']}');
                  tools = await cloud.tools();
                });
              },
            ),
          ),
        ListTile(leading: const Icon(Icons.add), title: const Text('New tool'), onTap: _editTool),
      ]),
      if (!member) _section('Round device', [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 12),
          child: Row(children: [
            Expanded(
              child: TextField(controller: codeCtl, maxLength: 6, textCapitalization: TextCapitalization.characters,
                  decoration: const InputDecoration(labelText: 'Link code on its screen', counterText: '')),
            ),
            const SizedBox(width: 12),
            FilledButton(
              onPressed: () => _run(() async {
                await cloud.linkDevice(codeCtl.text.trim().toUpperCase());
                codeCtl.clear();
                devices = await cloud.devices();
              }, done: 'Linked. Morpheus should say so on its screen.'),
              child: const Text('Link'),
            ),
          ]),
        ),
        const ListTile(
          dense: true,
          subtitle: Text('Set its Wi-Fi from the desktop app (Round device page) first. Setting it from the phone over Bluetooth comes later.'),
        ),
      ]),
      _section('Signed-in devices', [
        for (final d in devices)
          ListTile(
            leading: Icon(d['kind'] == 'device' ? Icons.radio_button_checked : Icons.devices),
            title: Text('${d['name']}'),
            subtitle: Text('Last seen ${DateTime.fromMillisecondsSinceEpoch((d['seen'] as num).toInt()).toLocal().toString().substring(0, 16)}'),
            trailing: IconButton(
              tooltip: 'Sign out',
              icon: const Icon(Icons.logout),
              onPressed: () async {
                if (!await _confirm('Sign out ${d['name']}?', 'Sign out')) return;
                await _run(() async {
                  await cloud.removeDevice('${d['id']}');
                  devices = await cloud.devices();
                });
              },
            ),
          ),
      ]),
    ];
  }

  String _driveLine() {
    final d = Map<String, dynamic>.from((memory?['drive'] as Map?) ?? {});
    if ('${d['error'] ?? ''}'.isNotEmpty) return 'Google Drive: ${d['error']}';
    if (d['last_sync'] != null) {
      final when = DateTime.fromMillisecondsSinceEpoch((d['last_sync'] as num).toInt()).toLocal().toString().substring(0, 16);
      return 'Mirrored to "Odie Memory" in your Drive, last synced $when. Edit or delete lines there.';
    }
    return 'Mirrored to the "Odie Memory" folder in your Google Drive after the first sync.';
  }

  Widget _section(String title, List<Widget> children) => Padding(
        padding: const EdgeInsets.only(bottom: 14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(4, 8, 4, 6),
            child: Text(title.toUpperCase(),
                style: const TextStyle(fontSize: 11, letterSpacing: 1, color: muted, fontWeight: FontWeight.w600)),
          ),
          Card(child: Column(children: children)),
        ]),
      );
}
