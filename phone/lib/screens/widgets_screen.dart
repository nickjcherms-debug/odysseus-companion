import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../main.dart';
import '../widgets/odie_shape.dart';

/// Panels Morpheus built when asked ("make me a water tracker"), drawn as round faces like the
/// round screen: swipe between them, details and the rest of the widget underneath.
/// Each is a description from the Worker; remove one like uninstalling an app.
class WidgetsScreen extends StatefulWidget {
  const WidgetsScreen({super.key});
  @override
  State<WidgetsScreen> createState() => _WidgetsScreenState();
}

const widgetColors = {
  'pink': Color(0xFFFF4FA3),
  'violet': Color(0xFFA77BFF),
  'teal': Color(0xFF3DD6C6),
  'amber': Color(0xFFFFB547),
  'green': Color(0xFF5FD39A),
  'sky': Color(0xFF5AB8FF),
};
const _track = Color(0xFF2B2630);
const _bezel = Color(0xFF1B171F);

/// The part drawn big on the face: the first counter, checklist or live answer.
/// Mirrors hero() in firmware/main/main.c so both screens agree.
int heroIndex(List blocks) => blocks.indexWhere((b) => const {'counter', 'check', 'live'}.contains(b['type']));

class _WidgetsScreenState extends State<WidgetsScreen> {
  final pages = PageController(viewportFraction: .86);
  int page = 0;

  @override
  void initState() {
    super.initState();
    appState.addListener(_jump);
  }

  @override
  void dispose() {
    appState.removeListener(_jump);
    pages.dispose();
    super.dispose();
  }

  // "Show my water tracker": Morpheus asks to show a widget; slide to it.
  void _jump() {
    final id = appState.showWidget;
    if (id == null) return;
    final i = appState.widgets.indexWhere((w) => w['id'] == id);
    if (i < 0 || !pages.hasClients) return;
    appState.showWidget = null;
    pages.animateToPage(i, duration: const Duration(milliseconds: 350), curve: Curves.easeOutCubic);
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: appState,
      builder: (context, _) {
        if (!appState.cloud.signedIn) return const _Note('Sign in with Google in Settings, then ask Morpheus for a widget.');
        final list = appState.widgets.map((w) => Map<String, dynamic>.from(w)).toList();
        final shown = list.isEmpty ? null : list[page.clamp(0, list.length - 1)];
        return RefreshIndicator(
          onRefresh: appState.refreshWidgets,
          child: ListView(
            padding: const EdgeInsets.symmetric(vertical: 16),
            children: [
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 16),
                child: Text('Widgets', style: Theme.of(context).textTheme.headlineSmall),
              ),
              if (list.isEmpty)
                const _Note('No widgets yet. Ask Morpheus, for example "make me a water tracker" or "a checklist for school mornings".')
              else ...[
                LayoutBuilder(builder: (context, box) {
                  final face = math.min(box.maxWidth * .86 - 24, 380.0);
                  return SizedBox(
                    height: face + 24,
                    child: PageView.builder(
                      controller: pages,
                      itemCount: list.length,
                      onPageChanged: (i) => setState(() => page = i),
                      itemBuilder: (_, i) => Center(child: RoundFace(list[i], size: face)),
                    ),
                  );
                }),
                if (list.length > 1) _Dots(count: list.length, at: page.clamp(0, list.length - 1)),
                _Details(shown!),
              ],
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
      Padding(padding: const EdgeInsets.all(28), child: Text(text, textAlign: TextAlign.center, style: const TextStyle(color: muted)));
}

class _Dots extends StatelessWidget {
  const _Dots({required this.count, required this.at});
  final int count, at;
  @override
  Widget build(BuildContext context) => Semantics(
        label: 'Widget ${at + 1} of $count. Swipe for more.',
        child: Row(mainAxisAlignment: MainAxisAlignment.center, children: [
          for (var i = 0; i < count; i++)
            AnimatedContainer(
              duration: const Duration(milliseconds: 200),
              margin: const EdgeInsets.all(3),
              width: i == at ? 18 : 6,
              height: 6,
              decoration: BoxDecoration(color: i == at ? accent : _track, borderRadius: BorderRadius.circular(3)),
            ),
        ]),
      );
}

Future<void> _act(BuildContext context, Map<String, dynamic> w, int block, String op) async {
  final msg = await appState.widgetAct('${w['id']}', block, op);
  if (msg != null && msg.isNotEmpty && context.mounted) {
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }
}

/// One widget as the round screen shows it: true black, a thin progress ring, Morpheus folded
/// into the widget's shape, and the main number big. Sizes follow the 466 px mockups.
class RoundFace extends StatelessWidget {
  const RoundFace(this.w, {super.key, required this.size});
  final Map<String, dynamic> w;
  final double size;

  @override
  Widget build(BuildContext context) {
    final u = size / 466;  // one mockup pixel
    final color = widgetColors[w['color']] ?? accent;
    final blocks = List<dynamic>.from(w['blocks'] ?? []);
    final values = Map<String, dynamic>.from(w['values'] ?? {});
    final hi = heroIndex(blocks);
    final hero = hi < 0 ? null : Map<String, dynamic>.from(blocks[hi]);
    final title = '${w['title']}';
    double? progress;
    String spoken = title;
    final children = <Widget>[];

    TextStyle big(double px) => TextStyle(fontSize: px * u, fontWeight: FontWeight.w700, color: textColor, height: 1, letterSpacing: -1);
    TextStyle small(double px) => TextStyle(fontSize: px * u, color: muted);
    // The face's words are read out once, from its label, not piece by piece.
    Widget at(double y, Widget child) =>
        Positioned(left: 60 * u, right: 60 * u, top: y * u, child: ExcludeSemantics(child: Center(child: child)));
    Widget shape(double y, double px) => Positioned(left: (466 - px) / 2 * u, top: y * u, child: OdieShape('${w['icon']}', size: px * u));

    switch (hero?['type']) {
      case 'counter':
        final label = '${hero!['label']}';
        final n = (values[label] as num?)?.toInt() ?? 0;
        final goal = (hero['goal'] as num?)?.toInt();
        final unit = hero['unit'] == null ? '' : ' ${hero['unit']}';
        if (goal != null) progress = n / goal;
        spoken = '$title: $n${goal == null ? '' : ' of $goal'}$unit';
        children.addAll([
          shape(40, 110),
          at(n > 99 ? 196 : 168, Text('$n', style: big(n > 999 ? 64 : n > 99 ? 92 : 130))),
          at(306, Text(goal == null ? '$label$unit' : 'of $goal$unit', style: small(22))),
          at(372, Text(title, style: small(17), overflow: TextOverflow.ellipsis)),
          _side(u, 96, Icons.remove, 'Less $label', color, () => _act(context, w, hi, 'dec')),
          _side(u, 370, Icons.add, 'More $label', color, () => _act(context, w, hi, 'inc')),
        ]);
      case 'check':
        final checks = blocks.where((b) => b['type'] == 'check').toList();
        final done = checks.where((b) => values['${b['label']}'] == true).length;
        progress = done / checks.length;
        spoken = '$title: $done of ${checks.length} done';
        children.addAll([
          shape(44, 120),
          at(182, Text('$done/${checks.length}', style: big(110))),
          at(306, Text(done == checks.length ? 'All done' : 'done', style: small(22))),
          at(356, Text(title, style: small(18), overflow: TextOverflow.ellipsis)),
        ]);
      case 'live':
        final live = Map<String, dynamic>.from(w['live'] ?? {});
        final answer = live['$hi'] is Map ? '${live['$hi']['text']}' : 'Checking…';
        spoken = '$title: $answer';
        children.addAll([
          shape(34, 140),
          Positioned(
            left: 70 * u,
            right: 70 * u,
            top: 190 * u,
            child: ExcludeSemantics(
              child: Text(answer, textAlign: TextAlign.center, maxLines: 4, overflow: TextOverflow.ellipsis,
                  style: TextStyle(fontSize: 26 * u, color: textColor, height: 1.25)),
            ),
          ),
          at(338, _Pill(u, '${hero!['label']}', color)),
        ]);
      default:
        final text = blocks.where((b) => b['type'] == 'text').map((b) => '${b['text']}').join(' ');
        spoken = '$title. $text';
        children.addAll([
          shape(60, 170),
          at(250, Text(title, style: big(40), textAlign: TextAlign.center)),
          Positioned(left: 80 * u, right: 80 * u, top: 300 * u,
              child: ExcludeSemantics(
                  child: Text(text, textAlign: TextAlign.center, maxLines: 3, overflow: TextOverflow.ellipsis, style: small(20)))),
        ]);
    }

    return Semantics(
      container: true,
      label: spoken,
      child: Container(
        width: size,
        height: size,
        decoration: const BoxDecoration(
          color: Colors.black,
          shape: BoxShape.circle,
          boxShadow: [BoxShadow(color: Color(0xFF2B2630), spreadRadius: 11), BoxShadow(color: _bezel, spreadRadius: 10)],
        ),
        child: ClipOval(
          child: Stack(children: [
            Positioned.fill(child: CustomPaint(painter: _Ring(progress, color))),
            ...children,
          ]),
        ),
      ),
    );
  }

  Widget _side(double u, double cx, IconData icon, String tip, Color color, VoidCallback onTap) => Positioned(
        left: (cx - 36) * u,
        top: (228 - 36) * u,
        child: SizedBox.square(
          dimension: 72 * u,
          child: IconButton(
            tooltip: tip,
            onPressed: onTap,
            padding: EdgeInsets.zero,
            style: IconButton.styleFrom(
              shape: CircleBorder(side: BorderSide(color: color.withValues(alpha: .5), width: 2)),
              backgroundColor: color.withValues(alpha: .12),
            ),
            icon: Icon(icon, size: 34 * u, color: textColor),
          ),
        ),
      );
}

class _Pill extends StatelessWidget {
  const _Pill(this.u, this.text, this.color);
  final double u;
  final String text;
  final Color color;
  @override
  Widget build(BuildContext context) => Container(
        padding: EdgeInsets.symmetric(horizontal: 18 * u, vertical: 8 * u),
        decoration: BoxDecoration(color: const Color(0xFF17131C), borderRadius: BorderRadius.circular(18 * u), border: Border.all(color: _track)),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          Container(width: 10 * u, height: 10 * u, decoration: BoxDecoration(color: color, shape: BoxShape.circle)),
          SizedBox(width: 8 * u),
          Text(text, style: TextStyle(fontSize: 15 * u, color: muted)),
        ]),
      );
}

/// The thin ring at the screen's edge; it fills clockwise from the top as the goal gets closer.
class _Ring extends CustomPainter {
  _Ring(this.progress, this.color);
  final double? progress;
  final Color color;

  @override
  void paint(Canvas c, Size size) {
    final u = size.width / 466;
    final rect = Rect.fromCircle(center: size.center(Offset.zero), radius: 221 * u);
    final stroke = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 6 * u
      ..strokeCap = StrokeCap.round;
    c.drawCircle(rect.center, 221 * u, stroke..color = _track);
    final p = progress?.clamp(0.0, 1.0) ?? 0;
    if (p > 0) c.drawArc(rect, -math.pi / 2, 2 * math.pi * p, false, stroke..color = color);
  }

  @override
  bool shouldRepaint(_Ring old) => old.progress != progress || old.color != color;
}

/// Under the face: the widget's other parts, the full checklist, buttons and Remove.
class _Details extends StatelessWidget {
  const _Details(this.w);
  final Map<String, dynamic> w;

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
    if (yes == true) await appState.removeWidget('${w['id']}');
  }

  @override
  Widget build(BuildContext context) {
    final blocks = List<dynamic>.from(w['blocks'] ?? []);
    final values = Map<String, dynamic>.from(w['values'] ?? {});
    final live = Map<String, dynamic>.from(w['live'] ?? {});
    final hi = heroIndex(blocks);
    final heroIsCheck = hi >= 0 && blocks[hi]['type'] == 'check';
    final color = widgetColors[w['color']] ?? accent;
    final rows = <Widget>[];
    for (var i = 0; i < blocks.length; i++) {
      final b = Map<String, dynamic>.from(blocks[i]);
      if (i == hi && !heroIsCheck) continue;  // already big on the face
      final label = '${b['label'] ?? ''}';
      switch (b['type']) {
        case 'text':
          if (hi >= 0) rows.add(Padding(padding: const EdgeInsets.symmetric(vertical: 6), child: Text('${b['text']}')));
        case 'live':
          rows.add(ListTile(
            contentPadding: EdgeInsets.zero,
            title: Text(label, style: const TextStyle(color: muted, fontSize: 13)),
            subtitle: Text(live['$i'] is Map ? '${live['$i']['text']}' : 'Checking…', style: const TextStyle(fontSize: 16, color: textColor)),
          ));
        case 'counter':
          final n = (values[label] as num?)?.toInt() ?? 0;
          final goal = (b['goal'] as num?)?.toInt();
          rows.add(Row(children: [
            Expanded(child: Text(label)),
            IconButton(tooltip: 'Less $label', icon: const Icon(Icons.remove_circle_outline), onPressed: () => _act(context, w, i, 'dec')),
            Text(goal == null ? '$n' : '$n / $goal', style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w600)),
            IconButton(tooltip: 'More $label', icon: Icon(Icons.add_circle, color: color), onPressed: () => _act(context, w, i, 'inc')),
          ]));
        case 'check':
          rows.add(CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            activeColor: color,
            value: values[label] == true,
            title: Text(label),
            onChanged: (_) => _act(context, w, i, 'toggle'),
          ));
        case 'button':
          rows.add(Padding(
            padding: const EdgeInsets.symmetric(vertical: 4),
            child: FilledButton(
              style: FilledButton.styleFrom(backgroundColor: color, foregroundColor: onAccent),
              onPressed: () => _act(context, w, i, 'ask'),
              child: Text(label),
            ),
          ));
      }
    }
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 0),
      child: Card(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 8, 12),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Row(children: [
              Expanded(
                child: Semantics(
                  header: true,
                  child: Text('${w['title']}', style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w600)),
                ),
              ),
              IconButton(tooltip: 'Remove ${w['title']}', icon: const Icon(Icons.delete_outline), onPressed: () => _remove(context)),
            ]),
            Wrap(spacing: 8, children: [
              if (w['reset'] == 'daily') const Chip(label: Text('Resets each morning'), visualDensity: VisualDensity.compact),
              if (w['pin'] == true) const Chip(label: Text("Around Morpheus's face"), visualDensity: VisualDensity.compact),
            ]),
            ...rows,
            const SizedBox(height: 4),
            const Text('Ask Morpheus to change it, e.g. "make the goal 10".', style: TextStyle(color: muted, fontSize: 12)),
          ]),
        ),
      ),
    );
  }
}
