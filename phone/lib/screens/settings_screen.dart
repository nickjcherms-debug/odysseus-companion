import 'package:flutter/material.dart';

import '../app_state.dart';
import '../main.dart';
import '../odie_cloud.dart';
import '../odysseus_api.dart';
import '../updates.dart';
import 'cloud_screen.dart';
import 'gadget_screen.dart';
import 'table_screen.dart';
import 'wifi_setup_screen.dart';

class SettingsScreen extends StatelessWidget {
  const SettingsScreen({super.key});

  static const faces = {'morpheus': 'Morpheus (home screen)', 'robot': 'Robot eyes (animated)', 'digital': 'Digital clock', 'analog': 'Analog clock'};
  static const aods = {'charging': 'While charging', 'always': 'Always (uses more battery)', 'never': 'Never'};

  Future<void> _choose(BuildContext context, String key, Map<String, String> options) async {
    final picked = await showModalBottomSheet<String>(
      context: context,
      backgroundColor: panel,
      builder: (context) => SafeArea(child: Column(mainAxisSize: MainAxisSize.min, children: [
        for (final o in options.entries) ListTile(title: Text(o.value), onTap: () => Navigator.pop(context, o.key)),
      ])),
    );
    if (picked == null || !context.mounted) return;
    try {
      await appState.cloud.deviceCmd({key: picked});
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('The round device changes within a minute.')));
      }
    } on OdieCloudException catch (e) {
      if (context.mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  Future<void> _pickModel(BuildContext context) async {
    List<ModelChoice> models;
    try {
      models = await appState.models();
    } on OdysseusException catch (e) {
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
      return;
    }
    if (!context.mounted) return;
    final picked = await showModalBottomSheet<ModelChoice>(
      context: context,
      backgroundColor: panel,
      builder: (context) => SafeArea(
        child: models.isEmpty
            ? const Padding(
                padding: EdgeInsets.all(24),
                child: Text('No chat models are set up in Odysseus for your account.'))
            : ListView(shrinkWrap: true, children: [
                for (final m in models)
                  ListTile(title: Text(m.model), subtitle: Text(m.endpointName),
                      onTap: () => Navigator.pop(context, m)),
              ]),
      ),
    );
    if (picked != null) await appState.chooseModel(picked);
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: appState,
      builder: (context, _) {
        final p = appState.api?.pairing;
        final connected = appState.link == Link.online;
        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 14, 16, 24),
          children: [
            const Text('Settings', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w600)),
            const SizedBox(height: 12),
            _section('Morpheus account', [
              ListTile(
                leading: Icon(appState.cloud.signedIn ? Icons.verified_user_outlined : Icons.login),
                title: Text(appState.cloud.signedIn ? 'Signed in as ${appState.cloud.email}' : 'Sign in with Google'),
                subtitle: const Text('Brain, personality, tools, usage, the round device and signed-in devices'),
                trailing: const Icon(Icons.chevron_right),
                onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const CloudScreen())),
              ),
            ]),
            _section('Round device', [
              ListTile(
                leading: const Icon(Icons.link),
                title: const Text('Link the round device'),
                subtitle: const Text('Type the 6-letter code it shows'),
                onTap: () => _linkDevice(context),
              ),
              ListTile(
                leading: const Icon(Icons.bluetooth),
                title: const Text('Round device link'),
                subtitle: const Text("Morpheus 2 firmware: talk through this phone, no Wi-Fi on the device"),
                onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const GadgetScreen())),
              ),
              ListTile(
                leading: const Icon(Icons.casino_outlined),
                title: const Text('Table (life counter)'),
                subtitle: const Text('The game on the round device, your playgroup, past games, links for other players'),
                onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const TableScreen())),
              ),
              ListTile(
                leading: const Icon(Icons.wifi),
                title: const Text('Round device Wi-Fi'),
                subtitle: const Text('Set or change its Wi-Fi over Bluetooth, no cable needed'),
                onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => const WifiSetupScreen())),
              ),
              ListTile(
                leading: const Icon(Icons.watch_outlined),
                title: const Text('Home screen'),
                subtitle: Text(faces[appState.deviceUpdate['status']?['face']] ?? faces['morpheus']!),
                onTap: () => _choose(context, 'face', faces),
              ),
              ListTile(
                leading: const Icon(Icons.nightlight_outlined),
                title: const Text('Always-on dim clock'),
                subtitle: Text(aods[appState.deviceUpdate['status']?['aod']] ?? aods['charging']!),
                onTap: () => _choose(context, 'aod', aods),
              ),
            ]),
            if (p != null) _section('Odysseus on your PC', [
              ListTile(
                leading: Icon(connected ? Icons.check_circle : Icons.error_outline,
                    color: connected ? const Color(0xFF5FD39A) : const Color(0xFFE07070)),
                title: Text(connected ? 'Connected to Odysseus' : 'Not connected'),
                subtitle: Text([
                  'via ${Uri.parse(p.relay).host}',
                  if (appState.serverVersion?.isNotEmpty == true) 'version ${appState.serverVersion}',
                  if (!connected && appState.linkDetail.isNotEmpty) appState.linkDetail,
                ].join(' · ')),
                trailing: IconButton(
                    tooltip: 'Check again', onPressed: appState.refreshLink, icon: const Icon(Icons.refresh)),
              ),
              ListTile(
                title: const Text('Chat model'),
                subtitle: Text(appState.modelLabel ?? 'First available model'),
                trailing: const Icon(Icons.chevron_right),
                onTap: () => _pickModel(context),
              ),
            ]),
            _section('Accessibility', [
              SwitchListTile(
                title: const Text('Simple mode'),
                subtitle: const Text('Bigger text and fewer buttons: just Morpheus and Settings.'),
                value: appState.simpleMode,
                onChanged: appState.setSimpleMode,
              ),
              SwitchListTile(
                title: const Text('Hands-free conversation'),
                subtitle: const Text('After you ask by voice and Morpheus answers out loud, it listens again. Stay quiet to stop.'),
                value: appState.handsFree,
                onChanged: appState.setHandsFree,
              ),
            ]),
            _section('Voice', [
              SwitchListTile(
                title: const Text('Read replies aloud'),
                value: appState.speakReplies,
                onChanged: appState.setSpeakReplies,
              ),
              ListTile(
                title: const Text('Speaking speed'),
                subtitle: Slider(
                  value: appState.speechRate,
                  min: 0.2,
                  max: 0.9,
                  divisions: 7,
                  label: appState.speechRate.toStringAsFixed(1),
                  onChanged: appState.setSpeechRate,
                ),
              ),
            ]),
            _section('Personality', [
              ListTile(
                title: const Text('Chattiness'),
                subtitle: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Slider(value: appState.pet.chattiness, onChanged: appState.setChattiness),
                  const Text('Low keeps spoken answers to a sentence or two.',
                      style: TextStyle(fontSize: 12, color: muted)),
                ]),
              ),
            ]),
            _section('App updates', [
              ListTile(
                leading: Icon(appState.update?.available == true ? Icons.system_update : Icons.check_circle_outline,
                    color: appState.update?.available == true ? accent : null),
                title: Text(appState.update?.available == true
                    ? 'Update available: build ${appState.update!.latest}'
                    : 'Morpheus ${appState.appVersion}'),
                subtitle: Text(appState.update?.available == true
                    ? 'Tap to download it. Android will offer to install it as an update; your pairing and chats stay.'
                    : 'Tap to check for a newer build.'),
                onTap: () async {
                  final u = appState.update;
                  if (u != null && u.available) {
                    if (!await openUpdate(u) && context.mounted) {
                      ScaffoldMessenger.of(context)
                          .showSnackBar(const SnackBar(content: Text("Couldn't open the download.")));
                    }
                    return;
                  }
                  final msg = await appState.checkUpdates();
                  if (context.mounted) {
                    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
                  }
                },
              ),
            ]),
            if (p != null) _section('This phone', [
              ListTile(
                leading: const Icon(Icons.link_off, color: Color(0xFFF2A3A3)),
                title: const Text('Unpair this phone'),
                subtitle: const Text('Also revoke its token in Odysseus under Settings → API tokens.'),
                onTap: () async {
                  final ok = await showDialog<bool>(
                    context: context,
                    builder: (c) => AlertDialog(
                      title: const Text('Unpair this phone?'),
                      content: const Text('You will need a new pairing code to connect again.'),
                      actions: [
                        TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
                        TextButton(onPressed: () => Navigator.pop(c, true), child: const Text('Unpair')),
                      ],
                    ),
                  );
                  if (ok == true) await appState.unpair();
                },
              ),
            ]),
          ],
        );
      },
    );
  }

  Future<void> _linkDevice(BuildContext context) async {
    final messenger = ScaffoldMessenger.of(context);
    if (!appState.cloud.signedIn) {
      messenger.showSnackBar(const SnackBar(content: Text('Sign in with Google first (Morpheus account, above).')));
      return;
    }
    final ctl = TextEditingController();
    final code = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Link the round device'),
        content: TextField(
          controller: ctl,
          autofocus: true,
          maxLength: 6,
          textCapitalization: TextCapitalization.characters,
          decoration: const InputDecoration(labelText: 'Code on its screen'),
          onSubmitted: (v) => Navigator.pop(ctx, v),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctl.text), child: const Text('Link')),
        ],
      ),
    );
    final c = code?.trim().toUpperCase() ?? '';
    if (c.isEmpty) return;
    try {
      await appState.cloud.linkDevice(c);
      messenger.showSnackBar(const SnackBar(content: Text('Linked. Morpheus should say so on its screen.')));
    } catch (e) {
      messenger.showSnackBar(SnackBar(content: Text('Couldn\'t link: $e')));
    }
  }

  Widget _section(String title, List<Widget> children) => Padding(
        padding: const EdgeInsets.only(bottom: 14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(4, 0, 4, 6),
            child: Text(title.toUpperCase(),
                style: const TextStyle(fontSize: 11, letterSpacing: 1, color: muted, fontWeight: FontWeight.w600)),
          ),
          Card(child: Column(children: children)),
        ]),
      );
}
