import 'package:flutter/material.dart';

import '../main.dart';

/// Panels Odie built when asked ("make me a water tracker"). Each is a description from the
/// Worker drawn here with built-in parts; remove one like uninstalling an app.
class WidgetsScreen extends StatelessWidget {
  const WidgetsScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: appState,
      builder: (context, _) {
        if (!appState.cloud.signedIn) {
          return const _Note('Sign in with Google in Settings, then ask Odie for a widget.');
        }
        return RefreshIndicator(
          onRefresh: appState.refreshWidgets,
          child: ListView(
            padding: const EdgeInsets.all(16),
            children: [
              Text('Widgets', style: Theme.of(context).textTheme.headlineSmall),
              const SizedBox(height: 4),
              const Text('Ask Odie to make, change or remove one, for example "make me a water tracker".',
                  style: TextStyle(color: muted)),
              const SizedBox(height: 12),
              if (appState.widgets.isEmpty) const _Note('No widgets yet.'),
              for (final w in appState.widgets) _WidgetCard(Map<String, dynamic>.from(w)),
            ],
          ),
        );
      },
    );
  }
}

class _Note extends StatelessWidget {
  const _Note(this.text);
  final String text;
  @override
  Widget build(BuildContext context) =>
      Padding(padding: const EdgeInsets.all(24), child: Text(text, textAlign: TextAlign.center, style: const TextStyle(color: muted)));
}

class _WidgetCard extends StatelessWidget {
  const _WidgetCard(this.w);
  final Map<String, dynamic> w;

  String get id => '${w['id']}';

  Future<void> _act(BuildContext context, int block, String op) async {
    final msg = await appState.widgetAct(id, block, op);
    if (msg != null && msg.isNotEmpty && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
    }
  }

  Future<void> _remove(BuildContext context) async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Remove "${w['title']}"?'),
        content: const Text('Its saved counts and ticks go with it.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Keep')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Remove')),
        ],
      ),
    );
    if (yes == true) await appState.removeWidget(id);
  }

  @override
  Widget build(BuildContext context) {
    final blocks = List<dynamic>.from(w['blocks'] ?? []);
    final values = Map<String, dynamic>.from(w['values'] ?? {});
    final live = Map<String, dynamic>.from(w['live'] ?? {});
    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 8, 8, 12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(
              child: Semantics(
                header: true,
                child: Text('${w['title']}', style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w600)),
              ),
            ),
            if (w['reset'] == 'daily') const Text('resets daily', style: TextStyle(color: muted, fontSize: 12)),
            IconButton(
              tooltip: 'Remove ${w['title']}',
              icon: const Icon(Icons.delete_outline),
              onPressed: () => _remove(context),
            ),
          ]),
          for (var i = 0; i < blocks.length; i++) _block(context, i, Map<String, dynamic>.from(blocks[i]), values, live),
        ]),
      ),
    );
  }

  Widget _block(BuildContext context, int i, Map<String, dynamic> b, Map<String, dynamic> values, Map<String, dynamic> live) {
    final label = '${b['label'] ?? ''}';
    switch (b['type']) {
      case 'text':
        return Padding(padding: const EdgeInsets.symmetric(vertical: 4), child: Text('${b['text']}'));
      case 'live':
        final answer = live['$i'] is Map ? '${live['$i']['text']}' : 'Checking…';
        return ListTile(
          contentPadding: EdgeInsets.zero,
          title: Text(label, style: const TextStyle(color: muted, fontSize: 13)),
          subtitle: Text(answer, style: const TextStyle(fontSize: 16, color: textColor)),
        );
      case 'counter':
        final n = (values[label] as num?)?.toInt() ?? 0;
        final goal = (b['goal'] as num?)?.toInt();
        final unit = b['unit'] == null ? '' : ' ${b['unit']}';
        return Padding(
          padding: const EdgeInsets.symmetric(vertical: 4),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              Expanded(child: Text(label)),
              IconButton(tooltip: 'Less $label', icon: const Icon(Icons.remove_circle_outline), onPressed: () => _act(context, i, 'dec')),
              Semantics(
                liveRegion: true,
                child: Text(goal == null ? '$n$unit' : '$n / $goal$unit', style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w600)),
              ),
              IconButton(tooltip: 'More $label', icon: const Icon(Icons.add_circle, color: accent), onPressed: () => _act(context, i, 'inc')),
            ]),
            if (goal != null)
              Padding(
                padding: const EdgeInsets.only(right: 8),
                child: LinearProgressIndicator(value: (n / goal).clamp(0, 1).toDouble(), minHeight: 6, borderRadius: BorderRadius.circular(3)),
              ),
          ]),
        );
      case 'check':
        return CheckboxListTile(
          contentPadding: EdgeInsets.zero,
          value: values[label] == true,
          title: Text(label),
          onChanged: (_) => _act(context, i, 'toggle'),
        );
      case 'button':
        return Padding(
          padding: const EdgeInsets.symmetric(vertical: 4),
          child: FilledButton.tonal(onPressed: () => _act(context, i, 'ask'), child: Text(label)),
        );
      default:
        return const SizedBox.shrink();  // a part a newer Odie made; update the app to see it
    }
  }
}
