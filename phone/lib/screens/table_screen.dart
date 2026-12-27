import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../main.dart';
import '../odie_cloud.dart';

const swatches = ['#ff4fa3', '#55aaff', '#ffcc33', '#66dd88', '#bb77ff', '#ff8844'];
Color hexColor(String? c) =>
    Color(int.tryParse('FF${(c ?? '#ff4fa3').replaceFirst('#', '')}', radix: 16) ?? 0xFFFF4FA3);

/// The Table life counter, live from the round device: the game, your playgroup, and past games.
class TableScreen extends StatefulWidget {
  const TableScreen({super.key, this.cloud, this.refreshEvery = const Duration(seconds: 2)});

  final OdieCloud? cloud;
  final Duration? refreshEvery;

  @override
  State<TableScreen> createState() => _TableScreenState();
}

class _TableScreenState extends State<TableScreen> {
  OdieCloud get cloud => widget.cloud ?? appState.cloud;
  Map<String, dynamic>? table;
  List<Map<String, dynamic>> group = [];
  List<Map<String, dynamic>> games = [];
  String? error;
  Timer? timer;

  Map<String, dynamic>? get game => table?['state'] as Map<String, dynamic>?;
  List<Map<String, dynamic>> get players =>
      [for (final p in (game?['players'] as List? ?? [])) Map<String, dynamic>.from(p as Map)];
  bool get dnd => game?['mode'] == 'dnd';

  @override
  void initState() {
    super.initState();
    _load(all: true);
    if (widget.refreshEvery != null) timer = Timer.periodic(widget.refreshEvery!, (_) => _load());
  }

  @override
  void dispose() {
    timer?.cancel();
    super.dispose();
  }

  Future<void> _load({bool all = false}) async {
    try {
      final t = await cloud.table();
      final g = all ? await cloud.playgroup() : group;
      final h = all ? await cloud.games() : games;
      if (!mounted) return;
      setState(() {
        table = t;
        group = g;
        games = h;
        error = null;
      });
    } on OdieCloudException catch (e) {
      if (mounted) setState(() => error = e.message);
    }
  }

  Future<void> _do(Map<String, dynamic> action) async {
    try {
      await cloud.tableDo(action);
      _say('Sent. The round device updates in a moment.');
    } on OdieCloudException catch (e) {
      _say(e.message);
    }
  }

  void _say(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(text), duration: const Duration(seconds: 2)));
  }

  String? _link(String? code) => code == null ? null : '${table?['base'] ?? cloud.url}/t/$code';

  Future<void> _copy(String? link, String what) async {
    if (link == null) return _say('The round device needs Wi-Fi to share this game.');
    await Clipboard.setData(ClipboardData(text: link));
    _say('$what copied. Send it in a text.');
  }

  @override
  Widget build(BuildContext context) {
    return DefaultTabController(
      length: 3,
      child: Scaffold(
        backgroundColor: ground,
        appBar: AppBar(
          title: const Text('Table'),
          actions: [
            IconButton(
                tooltip: 'Copy the watch link',
                icon: const Icon(Icons.ios_share),
                onPressed: () => _copy(_link(table?['code'] as String?), 'Watch link')),
          ],
          bottom: const TabBar(tabs: [Tab(text: 'Game'), Tab(text: 'Playgroup'), Tab(text: 'History')]),
        ),
        body: TabBarView(children: [_gameTab(), _groupTab(), _historyTab()]),
      ),
    );
  }

  // ---- the game -----------------------------------------------------------------------------------
  Widget _gameTab() {
    if (game == null) {
      return Center(child: Text(error ?? 'No game yet. Start one here or on the round device.', style: const TextStyle(color: muted)));
    }
    final g = game!;
    final over = g['over'] == true;
    final log = [for (final l in (g['log'] as List? ?? [])) '$l'];
    return ListView(padding: const EdgeInsets.all(12), children: [
      Text(over ? 'Game over' : dnd ? 'D&D party' : 'Round ${g['round']}',
          style: const TextStyle(color: muted)),
      if ((g['last'] ?? '') != '') Text('${g['last']}', style: const TextStyle(color: accent, fontSize: 18)),
      for (var i = 0; i < players.length; i++) _playerCard(i, players[i]),
      const SizedBox(height: 8),
      Wrap(spacing: 8, runSpacing: 8, children: [
        if (!over) FilledButton(onPressed: () => _do({'a': 'turn'}), child: const Text('Next turn')),
        OutlinedButton(onPressed: () => _do({'a': 'undo'}), child: const Text('Undo')),
        if (!over) OutlinedButton(onPressed: () => _do({'a': 'roll', 'd': 20}), child: const Text('Roll d20')),
        if (!over) OutlinedButton(onPressed: () => _do({'a': 'coin'}), child: const Text('Coin')),
        if (!over) OutlinedButton(onPressed: _endGame, child: const Text('End game')),
        OutlinedButton(onPressed: _newGame, child: const Text('New game')),
      ]),
      if (log.isNotEmpty) ...[
        const SizedBox(height: 16),
        const Text('Log', style: TextStyle(color: muted)),
        for (final l in log.reversed) Text(l, style: const TextStyle(color: textColor)),
      ],
    ]);
  }

  Widget _playerCard(int i, Map<String, dynamic> p) {
    final g = game!;
    final marks = [
      if ((p['poison'] ?? 0) != 0) '${p['poison']} poison',
      if (g['monarch'] == i) 'Monarch',
      if (g['initiative'] == i) 'Initiative',
      if (dnd && (p['temp'] ?? 0) != 0) '${p['temp']} temp',
      if (g['turn'] == i && g['over'] != true) 'Their turn',
    ];
    return Opacity(
      opacity: p['out'] == true ? 0.45 : 1,
      child: Card(
        color: panel,
        shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(14), side: BorderSide(color: hexColor(p['color'] as String?), width: 2)),
        child: ListTile(
          onTap: g['over'] == true ? null : () => _playerSheet(i),
          title: Text('${p['name']}', style: const TextStyle(color: textColor, fontSize: 18)),
          subtitle: Text(marks.join(' · '), style: const TextStyle(color: muted)),
          trailing: Text(dnd ? '${p['hp']}/${p['max']}' : '${p['life']}',
              style: const TextStyle(color: textColor, fontSize: 32, fontWeight: FontWeight.bold)),
        ),
      ),
    );
  }

  Future<void> _playerSheet(int i) => showModalBottomSheet<void>(
        context: context,
        backgroundColor: panel,
        isScrollControlled: true,
        builder: (context) {
          final p = players[i];
          Widget row(String label, Map<String, dynamic> Function(int n) action, [List<int> steps = const [-5, -1, 1, 5]]) =>
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 4),
                child: Row(children: [
                  Expanded(child: Text(label, style: const TextStyle(color: textColor))),
                  for (final n in steps)
                    Padding(
                      padding: const EdgeInsets.only(left: 6),
                      child: OutlinedButton(
                          onPressed: () => _do(action(n)), child: Text(n > 0 ? '+$n' : '−${-n}')),
                    ),
                ]),
              );
          return SafeArea(
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(16),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('${p['name']}', style: TextStyle(color: hexColor(p['color'] as String?), fontSize: 22)),
                row(dnd ? 'Hit points' : 'Life', (n) => {'a': 'life', 'p': i, 'n': n}),
                if (dnd) row('Temp HP', (n) => {'a': 'temp', 'p': i, 'n': ((p['temp'] as num?) ?? 0).toInt() + n}, [-1, 1, 5]),
                if (!dnd) ...[
                  row('Poison', (n) => {'a': 'poison', 'p': i, 'n': n}, [-1, 1]),
                  for (var s = 0; s < players.length; s++)
                    if (s != i) row("From ${players[s]['name']}'s commander", (n) => {'a': 'cmd', 'p': i, 'from': s, 'partner': 0, 'n': n}, [-1, 1, 5]),
                  Wrap(spacing: 8, children: [
                    OutlinedButton(onPressed: () => _do({'a': 'token', 't': 'monarch', 'p': i}), child: const Text('Monarch')),
                    OutlinedButton(onPressed: () => _do({'a': 'token', 't': 'initiative', 'p': i}), child: const Text('Initiative')),
                  ]),
                ],
                const SizedBox(height: 8),
                TextButton.icon(
                  icon: const Icon(Icons.link),
                  label: Text("Copy ${p['name']}'s link (changes only their own life)"),
                  onPressed: () {
                    final seats = table?['seats'] as List? ?? [];
                    _copy(i < seats.length ? _link(seats[i] as String?) : null, "${p['name']}'s link");
                  },
                ),
              ]),
            ),
          );
        },
      );

  Future<void> _endGame() async {
    final winner = await showDialog<int>(
      context: context,
      builder: (context) => SimpleDialog(title: const Text('Who won?'), children: [
        for (var i = 0; i < players.length; i++)
          SimpleDialogOption(onPressed: () => Navigator.pop(context, i), child: Text('${players[i]['name']}')),
        SimpleDialogOption(onPressed: () => Navigator.pop(context, -1), child: const Text('No winner')),
      ]),
    );
    if (winner == null) return;
    await _do({'a': 'end', if (winner >= 0) 'winner': winner});
  }

  Future<void> _newGame() async {
    var mode = 'commander';
    final picked = <String>{for (final p in group) if (p['me'] == true) p['name'] as String};
    final ok = await showModalBottomSheet<bool>(
      context: context,
      backgroundColor: panel,
      builder: (context) => StatefulBuilder(
        builder: (context, set) => SafeArea(
          child: ListView(shrinkWrap: true, padding: const EdgeInsets.all(16), children: [
            SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'commander', label: Text('Commander 40')),
                ButtonSegment(value: 'standard', label: Text('Standard 20')),
                ButtonSegment(value: 'dnd', label: Text('D&D')),
              ],
              selected: {mode},
              onSelectionChanged: (s) => set(() => mode = s.first),
            ),
            if (group.isEmpty) const Padding(padding: EdgeInsets.all(8), child: Text('Add your playgroup first, or start with 4 unnamed players.', style: TextStyle(color: muted))),
            for (final p in group)
              CheckboxListTile(
                value: picked.contains(p['name']),
                title: Text('${p['name']}${p['me'] == true ? ' (you)' : ''}', style: const TextStyle(color: textColor)),
                secondary: CircleAvatar(radius: 8, backgroundColor: hexColor(p['color'] as String?)),
                onChanged: (on) => set(() => on == true && picked.length < 6 ? picked.add(p['name'] as String) : picked.remove(p['name'])),
              ),
            FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Start')),
          ]),
        ),
      ),
    );
    if (ok != true) return;
    final seated = [for (final p in group) if (picked.contains(p['name'])) {'name': p['name'], 'color': p['color'], if (p['me'] == true) 'me': true}];
    await _do({'a': 'new', 'mode': mode, 'players': seated.isEmpty ? [{}, {}, {}, {}] : seated});
  }

  // ---- the playgroup ------------------------------------------------------------------------------
  Widget _groupTab() => ListView(padding: const EdgeInsets.all(12), children: [
        for (var i = 0; i < group.length; i++)
          ListTile(
            leading: CircleAvatar(backgroundColor: hexColor(group[i]['color'] as String?)),
            title: Text('${group[i]['name']}${group[i]['me'] == true ? ' (you)' : ''}', style: const TextStyle(color: textColor)),
            onTap: () => _editPlayer(i),
            trailing: IconButton(
                tooltip: 'Remove',
                icon: const Icon(Icons.delete_outline),
                onPressed: () => _saveGroup([...group]..removeAt(i))),
          ),
        if (group.length < 12)
          TextButton.icon(icon: const Icon(Icons.person_add), label: const Text('Add a player'), onPressed: () => _editPlayer(null)),
      ]);

  Future<void> _editPlayer(int? i) async {
    final old = i == null ? null : group[i];
    final name = TextEditingController(text: old?['name'] as String? ?? '');
    var color = old?['color'] as String? ?? swatches[group.length % swatches.length];
    var me = old?['me'] == true;
    final ok = await showDialog<bool>(
      context: context,
      builder: (context) => StatefulBuilder(
        builder: (context, set) => AlertDialog(
          title: Text(old == null ? 'Add a player' : 'Edit player'),
          content: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(controller: name, maxLength: 24, decoration: const InputDecoration(labelText: 'Name')),
            Wrap(spacing: 8, children: [
              for (final c in swatches)
                GestureDetector(
                  onTap: () => set(() => color = c),
                  child: CircleAvatar(
                      radius: 16, backgroundColor: hexColor(c), child: c == color ? const Icon(Icons.check, size: 16) : null),
                ),
            ]),
            SwitchListTile(value: me, onChanged: (v) => set(() => me = v), title: const Text('This is me')),
          ]),
          actions: [
            TextButton(onPressed: () => Navigator.pop(context, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text('Save')),
          ],
        ),
      ),
    );
    if (ok != true || name.text.trim().isEmpty) return;
    final next = [for (final p in group) {...p, if (me) 'me': false}];
    final entry = {'name': name.text.trim(), 'color': color, 'me': me};
    if (i == null) {
      next.add(entry);
    } else {
      next[i] = entry;
    }
    await _saveGroup(next);
  }

  Future<void> _saveGroup(List<Map<String, dynamic>> next) async {
    try {
      await cloud.setPlaygroup(next);
      setState(() => group = next);
    } on OdieCloudException catch (e) {
      _say(e.message);
    }
  }

  // ---- past games ---------------------------------------------------------------------------------
  Widget _historyTab() {
    if (games.isEmpty) return const Center(child: Text('Finished games show up here.', style: TextStyle(color: muted)));
    return ListView(padding: const EdgeInsets.all(12), children: [
      for (final g in games.reversed)
        ListTile(
          title: Text(g['winner'] != null ? '${g['winner']} won' : 'No winner', style: const TextStyle(color: textColor)),
          subtitle: Text([
            [for (final p in (g['players'] as List? ?? [])) (p as Map)['name']].join(', '),
            if (g['minutes'] != null) '${g['minutes']} min',
            if (g['ended'] is num) MaterialLocalizations.of(context).formatShortDate(DateTime.fromMillisecondsSinceEpoch((g['ended'] as num).toInt())),
          ].join(' · '), style: const TextStyle(color: muted)),
        ),
    ]);
  }
}
